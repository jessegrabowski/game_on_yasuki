from fastapi import APIRouter, WebSocket, WebSocketDisconnect
import asyncio
from dataclasses import dataclass
import logging
import math

import anthropic

from numpy.random import SeedSequence, default_rng
import psycopg
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse

from pydantic import ValidationError

from yasuki_web import auth
from yasuki_web.config import allowed_origins
from yasuki_web.judge import (
    FAILED_REPLY,
    JUDGE_MODEL_NAMES,
    JUDGE_NAME,
    JudgeAllowance,
    JudgeReply,
    ask_judge,
    asked_question,
    disabled_reply,
    judge_client,
    judge_context,
    judge_effort,
    judge_model,
)
from yasuki_web.schemas import (
    ChatPart,
    ClientMessage,
    CountedStat,
    IntentEnvelope,
    intent_from_envelope,
    RoomMember,
    ServerHello,
    ServerMembers,
    ServerSnapshot,
    ServerError,
    ServerChat,
    ServerJudging,
    ServerLog,
    ServerTarget,
    ServerDeckContents,
)
from yasuki_web.snapshot import RoomStatus, SeatStatus, serialize_snapshot, serialize_deck_cards
from yasuki_web.counting import count_printed
from yasuki_web.game_log import describe_count, describe_intent, describe_target
from yasuki_web.rooms import RoomState, rooms

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import SeatInfo, TableState, BoardPos, ZoneKey, ZoneRole
from yasuki_core.engine.intents import (
    Intent,
    IntentOp,
    Event,
    RemoveCard,
    SearchDeck,
    SpawnCard,
)
from yasuki_core.engine.replay.intent_log import (
    IntentLog,
    ChatEntry,
    SessionEntry,
    apply_and_log,
)
from yasuki_core.engine.replay.snapshot import InitialRecord
from yasuki_core.engine.redaction import redact
from yasuki_core.engine.setup import (
    BAMBOO_HARVESTERS_ID,
    flip_second_player_stronghold,
    settle_bamboo_harvesters,
    setup_seat,
)
from yasuki_core.game_pieces.factory import (
    resolve_decklist,
    build_token_templates,
    build_print,
)
from yasuki_core.card_identity import card_slug
from yasuki_core.decklist import parse_deck_yaml
from yasuki_core.game_pieces.constants import IMPERIAL_FAVOR_ID
from yasuki_core.accounts.db import get_accounts_connection
from yasuki_core.accounts.judge_log import record_judge_question
from yasuki_core.database import (
    back_face_ids,
    get_back_faces,
    get_cards_by_names,
    get_creates_for_cards,
    get_card_by_id,
    get_rulebook_proxies,
)

logger = logging.getLogger(__name__)
router = APIRouter()

ip_connections: dict[str, int] = {}
MAX_CONNECTIONS_PER_IP = 5
MAX_OBSERVERS = 10
ROOM_FULL = 4003
ROOM_NOT_FOUND = 4004
TOO_MANY_CONNECTIONS = 4029
REMOVED_BY_HOST = 4030
AUTH_REQUIRED = 4401
ORIGIN_NOT_ALLOWED = 4403
SLOW_CONSUMER = 4408
ROOM_CLOSED = 4410
# How often an open connection re-checks the session it was opened with, so a logout, ban, account
# deletion or expiry ends its play within this many seconds.
SESSION_RECHECK_S = 60
HISTORY_LIMIT = 200
# A send or close to one connection may take this long before the connection is dropped. Handlers
# send while holding the room lock, so a client that stops reading would otherwise stall the room.
SEND_TIMEOUT_S = 5
# How long a host who drops out keeps the room before it passes on, so a reconnect keeps it.
HOST_HANDOFF_S = 60
JUDGE_UNAVAILABLE = "The judge is not available on this server."
# The judge's member id. Minted member ids are m1, m2, ..., so it is never a player's.
JUDGE_MEMBER = "judge"
# Each question costs an API call, so an account may ask once per cooldown and at most its limit in
# any hour, across every room, and the server answers at most its own limit in any hour.
judge_allowance = JudgeAllowance(cooldown_seconds=30, hourly_limit=20, server_hourly_limit=100)

# parse_deck_yaml's placeholder when the export carries no `name:` line; treated as "unnamed" so the
# client-supplied filename can stand in.
_DEFAULT_DECK_NAME = "Imported Deck"
# Final fallback label when a deck has neither a name nor a client filename.
_UNNAMED_DECK_LABEL = "a deck"
_DECK_SECTIONS = ("pre_game", "dynasty", "fate")
# The Harvesters a deal adds for a seat whose decklist lists none.
_BAMBOO_HARVESTERS_ENTRY = {
    "name": "Bamboo Harvesters",
    "count": 1,
    "set_name": "Three Dynasties",
    "art": None,
}


def _record_judge_question(
    *, user_id: int, room_id: str, rulebook: str, rulebook_version: str, reply: JudgeReply
):
    with get_accounts_connection() as conn:
        record_judge_question(
            conn,
            user_id=user_id,
            room_id=room_id,
            rulebook=rulebook,
            rulebook_version=rulebook_version,
            **reply.recorded_columns(),
        )


def _deck_display_name(parsed: dict, filename: str | None) -> str:
    """Pick the label for a loaded deck: the parsed deck name, else the client filename, else a
    generic fallback."""
    name = (parsed.get("name") or "").strip()
    if name and name != _DEFAULT_DECK_NAME:
        return name
    return (filename or "").strip() or _UNNAMED_DECK_LABEL


@dataclass(frozen=True, slots=True)
class PendingDeck:
    parsed: dict
    name: str


def _entry_names(entry: dict):
    """The card names a decklist entry references: its own, plus its art-swap donor's when
    present."""
    yield entry["name"]
    if entry.get("art"):
        yield entry["art"]["name"]


def _with_bamboo_harvesters(parsed: dict) -> dict:
    """``parsed`` with its Bamboo Harvesters in the pre-game section: the entry the player listed,
    moved there from whichever section holds it, or a Three Dynasties copy when no section lists
    one. The Harvesters never starts the game in the deck (CR XV.4 Three Dynasties), so one listed
    under Dynasty is still dealt beside the stronghold."""
    listed = next(
        (entry for section in _DECK_SECTIONS for entry in parsed[section] if _is_harvesters(entry)),
        _BAMBOO_HARVESTERS_ENTRY,
    )
    rest = {
        section: [entry for entry in parsed[section] if not _is_harvesters(entry)]
        for section in _DECK_SECTIONS
    }
    return {**parsed, **rest, "pre_game": [*rest["pre_game"], listed]}


def _is_harvesters(entry: dict) -> bool:
    return card_slug(entry["name"]) == BAMBOO_HARVESTERS_ID


def _lists_bamboo_harvesters(parsed: dict) -> bool:
    return any(_is_harvesters(entry) for section in _DECK_SECTIONS for entry in parsed[section])


async def _send(ws: WebSocket, payload: dict):
    """Send ``payload`` to ``ws``, raising TimeoutError once it has waited SEND_TIMEOUT_S."""
    await asyncio.wait_for(ws.send_json(payload), SEND_TIMEOUT_S)


@dataclass(frozen=True)
class Member:
    """An account that has joined the room, under the id the room's roster names it by. The id is
    minted per room so the roster never exposes an account's database id. An admin holds the host's
    tools in every room and cannot be removed from one."""

    id: str
    name: str
    avatar: dict | None
    admin: bool


class GameRoom:
    """Authoritative game state and connections for one room.

    Owns a `TableState` (the truth) and an `IntentLog` (the durable tape of intents and chat). Each
    connection belongs to an account, and an account either holds a seat (P1/P2) or observes, so
    every connection it has open does the same. Every accepted intent is applied through the core,
    recorded on the tape, and broadcast as a **per-viewer redacted** `SNAPSHOT` so no connection
    receives a card it is not entitled to see. Observers receive the public view.
    """

    def __init__(self, room_id: str):
        self.room_id = room_id
        # The account behind each joined connection, and the seat each account holds. A seat binds
        # to an account, so whether a connection is seated or observing follows from its account,
        # and a second tab takes the role its account already has.
        self.connections: dict[WebSocket, int] = {}
        self.seat_by_user: dict[int, PlayerId] = {}
        # When the room's last connection closed, or when the room was made if none has opened.
        self.vacated_at = time.monotonic()
        # Seats kept mid-game for accounts not playing them, gone or watching, until a new game.
        self.held_seats: dict[int, PlayerId] = {}
        # Every account that has joined, kept for the room's lifetime so a member id never changes
        # meaning. The host may remove a member, which also bars their return.
        self.members: dict[int, Member] = {}
        self.removed: set[int] = set()
        # Held across each handler by the endpoint, so a handler that awaits the database mid-change
        # never interleaves with another that changes the room.
        self.lock = asyncio.Lock()
        self.host_handoff: asyncio.Task | None = None
        # Closes of connections that stopped reading, run outside the handler that dropped them.
        self._closing: set[asyncio.Task] = set()
        # Questions the judge is answering, each posting its ruling when the call returns.
        self._judging: set[asyncio.Task] = set()
        # Questions whose ruling has not been posted. A task goes on to record its question after
        # posting, so this, not the tasks still running, says whether the room is still waiting.
        self._rulings_due = 0
        self.state = TableState.empty_two_seat()
        self.intent_log = IntentLog(initial=InitialRecord.from_state(self.state))
        self._spawn_count = 0
        # Display name per creatable-token id, for the snapshot's "Create" menu; fixed after setup.
        self._token_names: dict[str, str] = {}
        # Parsed decklists awaiting setup, keyed by the account that loaded them, so a deck follows
        # its player and never passes to whoever sits in a seat next.
        self.pending_decks: dict[int, PendingDeck] = {}
        self.setup_done = False
        # The view version at the last change in who sits where. A READY sent from an older view
        # never deals, so a seat emptied since the click cannot turn it into a solo deal.
        self.roster_seq = self.state.seq
        # Seats that have voted for a new game; the table clears once every seated player has.
        self.reset_votes: set[PlayerId] = set()
        # Chat and log persist for the room's lifetime so a player who joins (or rejoins) sees what
        # came before. Capped to the most recent HISTORY_LIMIT of each.
        self.chat_history: list[dict] = []
        self.log_history: list[dict] = []
        self._new_game_rng()

    def _new_game_rng(self):
        """Mint the seed this game's randomness descends from and split it per purpose.

        The seed never reaches a client. A player holding it could derive every shuffle order and
        coin flip still to come, which is the same cheat as picking them outright.
        """
        root = SeedSequence()
        self.game_seed = root.entropy
        deal_seed, intent_seed = root.spawn(2)
        self._deal_rng = default_rng(deal_seed)
        self._intent_rng = dict(
            zip(PlayerId, default_rng(intent_seed).spawn(len(PlayerId)), strict=True)
        )
        logger.info("Room %s: new game seed %d", self.room_id, self.game_seed)

    def seat_of(self, ws: WebSocket) -> PlayerId | None:
        """The seat a joined connection plays, or None for an observer or an unjoined connection."""
        user_id = self.connections.get(ws)
        return self.seat_by_user.get(user_id) if user_id is not None else None

    def observes(self, ws: WebSocket) -> bool:
        return ws in self.connections and self.seat_of(ws) is None

    def _observer_count(self) -> int:
        return sum(user not in self.seat_by_user for user in self.connections.values())

    def _connected_seats(self) -> set[PlayerId]:
        present = set(self.connections.values())
        return {seat for user, seat in self.seat_by_user.items() if user in present}

    def _connections_of(self, user_id: int) -> list[WebSocket]:
        return [ws for ws, user in self.connections.items() if user == user_id]

    def _name_of(self, ws: WebSocket) -> str:
        return self.members[self.connections[ws]].name

    def _free_seat(self) -> PlayerId | None:
        taken = {*self.seat_by_user.values(), *self.held_seats.values()}
        return next((s for s in PlayerId if s not in taken), None)

    def _seat_on_joining(self, user_id: int, observe: bool = False) -> PlayerId | None:
        """The seat a joining user takes: the one they play already, else, unless they asked to
        observe, the one held for them or a free one before the deal. An account already in the room
        as an observer keeps observing on every tab it opens."""
        seat = self.seat_by_user.get(user_id)
        if seat is not None or observe or user_id in self.connections.values():
            return seat
        if user_id in self.held_seats:
            return self.held_seats[user_id]
        return None if self.setup_done else self._free_seat()

    def admits(self, user_id: int) -> bool:
        """Whether a user joining now could get a seat or a place among the observers."""
        return self._seat_on_joining(user_id) is not None or self._observer_count() < MAX_OBSERVERS

    def _roster(self) -> list[str]:
        seated = dict.fromkeys(u for u in self.connections.values() if u in self.seat_by_user)
        return [self.members[user].name for user in seated]

    async def add_player(self, ws: WebSocket, user: dict, observe: bool = False) -> bool:
        """Seat a joining player (P1/P2), replay the room's chat and log history, and announce them.

        Seating binds to ``user["id"]``: a player already holding a seat (a second tab) attaches the
        new connection to that seat and is brought up to date privately, rather than taking another
        seat or re-announcing a join. A player returning to the seat held for them mid-game is
        reconnected and announced. A player who finds no seat, because both are taken or the game is
        already dealt, observes instead, as does one who joins with ``observe``. An account holding a
        seat keeps it whatever it asks. A connection joins once, and a repeated `JOIN` is ignored.

        Returns
        -------
        bool
            False when the join was refused and the connection closed, else True.
        """
        if ws in self.connections:
            return True
        if self.room_id not in rooms:
            # The room was deleted or evicted while this socket was being accepted.
            await self._close_socket(ws, ROOM_CLOSED, "Room closed")
            return False
        user_id = user["id"]
        if user_id in self.removed:
            await self._close_socket(ws, REMOVED_BY_HOST, "Removed by the host")
            return False
        member = self._member_for(user)
        another_tab_open = user_id in self.connections.values()
        seat = self._seat_on_joining(user_id, observe=observe)
        if seat is None:
            return await self._add_observer(ws, user_id, member, another_tab_open)

        if user_id not in self.seat_by_user:
            self.held_seats.pop(user_id, None)
            self.seat_by_user[user_id] = seat
            info = self.state.seats[seat]
            info.name, info.avatar, info.ready = member.name, member.avatar, False
        self.connections[ws] = user_id
        await self._send_hello_and_history(ws, member, seat)
        logger.info(f"Player {member.name} took seat {seat.name} in room {self.room_id}")

        if another_tab_open:
            # The seat, roster, and tape are unchanged; only this new tab needs the current view.
            await _send(ws, self._members_payload())
            await self._send_snapshot(ws, seat)
            return True

        self.state.seats[seat].connected = True
        self._roster_changed()
        self.intent_log.append(
            SessionEntry(ts=time.time(), seat=seat, name=member.name, event="join")
        )
        await self._announce_members()
        await self.broadcast_snapshots()
        await self.log([{"text": f"{member.name} joined"}])
        return True

    async def refresh_role(self, user: dict):
        """Record a re-checked account's current role on its member, publishing the roster when the
        role changed."""
        known = self.members.get(user["id"])
        if known is None or known.admin == (user.get("role") == "admin"):
            return
        self._member_for(user)
        await self._announce_members()

    def _member_for(self, user: dict) -> Member:
        """Record the joining account under its member id, minting one on its first join, with the
        name, avatar and role it joins with now."""
        known = self.members.get(user["id"])
        member = Member(
            id=known.id if known is not None else f"m{len(self.members) + 1}",
            name=user["display_name"],
            avatar=user.get("avatar"),
            admin=user.get("role") == "admin",
        )
        self.members[user["id"]] = member
        return member

    async def _add_observer(
        self, ws: WebSocket, user_id: int, member: Member, another_tab_open: bool
    ) -> bool:
        """Admit a connection that holds no seat as an observer of the public view, unless the room
        already has as many observers as it allows, in which case the connection is closed and
        False returned."""
        if self._observer_count() >= MAX_OBSERVERS:
            await self._refuse(ws, "Room is full")
            await self._close_socket(ws, ROOM_FULL, "Room full")
            return False
        self.connections[ws] = user_id
        await self._send_hello_and_history(ws, member, None)
        await self._send_snapshot(ws, None)
        if another_tab_open:
            await _send(ws, self._members_payload())
            return True
        await self._announce_members()
        logger.info(f"{member.name} is observing room {self.room_id}")
        await self.log([{"text": f"{member.name} is watching"}])
        return True

    async def _send_hello_and_history(self, ws: WebSocket, member: Member, seat: PlayerId | None):
        hello = ServerHello(
            room=self.room_id,
            you=member.name,
            your_seat=seat.name if seat is not None else None,
            your_member=member.id,
            players=self._roster(),
            seq=self.state.seq,
        )
        await _send(ws, hello.model_dump())
        for entry in self.log_history:
            await _send(ws, entry)
        for entry in self.chat_history:
            await _send(ws, entry)

    async def remove_player(self, ws: WebSocket):
        """Drop one connection, announcing the departure only when it was the account's last tab,
        since another open tab keeps the account present for an uninterrupted game.

        Before the deal the departed player's seat frees for anyone. Once the game is dealt it is held
        for that player alone, so a stranger cannot sit down in the middle of someone else's game.
        The hold lapses when the table is cleared for a new game. A host whose last tab closes, seated
        or observing, passes the host role on unless they return within ``HOST_HANDOFF_S``.
        """
        user_id = self._detach(ws)
        if user_id is None or user_id in self.connections.values():
            return
        name = self.members[user_id].name
        seat = self.seat_by_user.get(user_id)
        if seat is not None:
            self._step_away(user_id)
            self.intent_log.append(
                SessionEntry(ts=time.time(), seat=seat, name=name, event="leave")
            )
        if user_id == self._host_user_id():
            self._schedule_host_handoff(user_id)

        if seat is None:
            await self._announce_members()
            await self.log([{"text": f"{name} stopped watching"}])
            return
        logger.info(f"Player {name} left room {self.room_id}")
        await self.broadcast_snapshots()
        await self._announce_members()
        await self.log([{"text": f"{name} left"}])

    def _schedule_host_handoff(self, user_id: int):
        if self.host_handoff is not None:
            self.host_handoff.cancel()
        self.host_handoff = asyncio.create_task(self._hand_off_host(user_id))

    async def _hand_off_host(self, user_id: int):
        """After ``HOST_HANDOFF_S``, make the seated player with the oldest open connection the host
        in place of ``user_id``, unless ``user_id`` has returned or no longer hosts. With nobody
        seated the host stays, so a host who returns later still holds the room."""
        await asyncio.sleep(HOST_HANDOFF_S)
        async with self.lock:
            room = rooms.get(self.room_id)
            if room is None or room["host_user_id"] != user_id:
                return
            if user_id in self.connections.values():
                return
            successor = next((u for u in self.connections.values() if u in self.seat_by_user), None)
            if successor is None:
                return
            room["host_user_id"] = successor
            await self._announce_members()

    async def _acting_seat(self, ws: WebSocket) -> PlayerId | None:
        """The seat ``ws`` acts for, or None. An observer is told it cannot change the table."""
        if ws not in self.connections:
            return None
        seat = self.seat_of(ws)
        if seat is None:
            await self._refuse(ws, "Observers cannot change the table")
        return seat

    async def _refuse(self, ws: WebSocket, message: str):
        await _send(ws, ServerError(room=self.room_id, message=message).model_dump())

    async def handle_moderate(self, ws: WebSocket, action: str, member_id: str):
        """Apply a seating action to one member of the room.

        Any member may ``UNSEAT`` themself, and ``SEAT`` themself back into a seat held for them.
        Every other action belongs to the host and to admins, on another member. No one may ``KICK``
        an admin, only an admin may ``UNSEAT`` one, and an admin who kicks the host becomes the
        host. ``SEAT`` moves an observer into a free seat and ``UNSEAT`` releases a member's seat,
        played or held. ``KICK`` releases the member's seat, closes every connection they hold, and
        bars them from rejoining. A member who leaves their own seat once the game is dealt has it
        held for them, and the table stands. Any other change in who sits after the deal clears the
        table for a new game.
        """
        actor = self.connections.get(ws)
        target = next((user for user, m in self.members.items() if m.id == member_id), None)
        own = actor is not None and target == actor
        if not (own and action in ("SEAT", "UNSEAT")):
            if not self._moderates(actor):
                await self._refuse(ws, "Only the host or an admin can moderate the room")
                return
            if own:
                await self._refuse(ws, "You cannot moderate yourself")
                return
            if target is not None and self.members[target].admin:
                if action == "KICK":
                    await self._refuse(ws, "An admin cannot be removed from the room")
                    return
                if action == "UNSEAT" and not self.members[actor].admin:
                    await self._refuse(ws, "Only an admin can unseat an admin")
                    return
        present = (
            target in self.seat_by_user
            or target in self.held_seats
            or target in self.connections.values()
        )
        if target is None or not present:
            await self._refuse(ws, "That member has left the room")
            return

        actor_name = self._name_of(ws)
        name = self.members[target].name
        if action == "SEAT" and own:
            if target not in self.held_seats:
                await self._refuse(ws, "No seat is held for you")
                return
            self._reclaim(target)
            line = f"{name} returned to their seat"
        elif action == "SEAT":
            seat = self._free_seat()
            if target in self.seat_by_user or target in self.held_seats or seat is None:
                await self._refuse(ws, f"There is no seat for {name}")
                return
            self._seat(target, seat)
            line = f"{actor_name} seated {name}"
        elif action == "UNSEAT" and own:
            if target not in self.seat_by_user:
                await self._refuse(ws, "You are not seated")
                return
            if self.setup_done:
                self._step_away(target)
                line = f"{name} stepped away, and their seat is held until a new game"
            else:
                self._unseat(target)
                line = f"{name} left their seat"
        elif action == "UNSEAT":
            if target not in self.seat_by_user and target not in self.held_seats:
                await self._refuse(ws, f"{name} is not seated")
                return
            self._unseat(target)
            line = f"{actor_name} unseated {name}"
        else:
            if target in self.seat_by_user or target in self.held_seats:
                self._unseat(target)
            self.removed.add(target)
            await self._disconnect(target)
            line = f"{actor_name} removed {name} from the room"
            if target == self._host_user_id():
                rooms[self.room_id]["host_user_id"] = actor
                line += f", and {actor_name} is now the host"

        await self.broadcast_snapshots()
        await self._announce_members()
        await self.log([{"text": line}])

    def _moderates(self, user_id: int | None) -> bool:
        """Whether an account holds the host's tools here: the room's host, or any admin."""
        if user_id is None:
            return False
        return user_id == self._host_user_id() or self.members[user_id].admin

    def _host_user_id(self) -> int | None:
        room = rooms.get(self.room_id)
        return room["host_user_id"] if room is not None else None

    def _seat(self, user_id: int, seat: PlayerId):
        member = self.members[user_id]
        self.seat_by_user[user_id] = seat
        if self.setup_done:
            self._clear_table()
        info = self.state.seats[seat]
        info.name, info.avatar = member.name, member.avatar
        info.ready, info.connected = False, True
        self._roster_changed()
        self.intent_log.append(
            SessionEntry(ts=time.time(), seat=seat, name=member.name, event="join")
        )

    def _step_away(self, user_id: int):
        """Take an account off the seat it plays: held for it once the game is dealt, else freed."""
        seat = self.seat_by_user.pop(user_id)
        self.state.seats[seat].connected = False
        self._roster_changed()
        self.reset_votes.discard(seat)
        if self.setup_done:
            self.held_seats[user_id] = seat

    def _reclaim(self, user_id: int):
        """Return an account to the seat held for it, with the table as it stands."""
        seat = self.held_seats.pop(user_id)
        self.seat_by_user[user_id] = seat
        self.state.seats[seat].connected = True
        self._roster_changed()
        name = self.members[user_id].name
        self.intent_log.append(SessionEntry(ts=time.time(), seat=seat, name=name, event="join"))

    def _unseat(self, user_id: int):
        if user_id in self.seat_by_user:
            seat = self.seat_by_user.pop(user_id)
        else:
            seat = self.held_seats.pop(user_id)
        self.reset_votes.discard(seat)
        if self.setup_done:
            self._clear_table()
        self.state.seats[seat] = SeatInfo(name=seat.name)
        self._roster_changed()
        name = self.members[user_id].name
        self.intent_log.append(SessionEntry(ts=time.time(), seat=seat, name=name, event="leave"))

    def _roster_changed(self):
        self.state.bump_version()
        self.roster_seq = self.state.seq

    def _detach(self, ws: WebSocket) -> int | None:
        """Drop ``ws`` from the room, returning the account it belonged to, if it had joined."""
        user_id = self.connections.pop(ws, None)
        if user_id is not None and not self.connections:
            self.vacated_at = time.monotonic()
        return user_id

    def vacant_for(self) -> float:
        """Seconds since the room's last connection closed, or 0 while any is open."""
        return 0.0 if self.connections else time.monotonic() - self.vacated_at

    async def _disconnect(self, user_id: int):
        """Detach and close every connection a removed member holds."""
        for ws in self._connections_of(user_id):
            self._detach(ws)
            await self._close_socket(ws, REMOVED_BY_HOST, "Removed by the host")

    async def close_room(self):
        """Detach and close every connection, for a room the host has deleted."""
        for ws in list(self.connections):
            self._detach(ws)
            await self._close_socket(ws, ROOM_CLOSED, "Room closed by the host")

    async def end_session(self, ws: WebSocket):
        """Drop a connection whose session no longer resolves, as a departure, and close it."""
        await self.remove_player(ws)
        await self._close_socket(ws, AUTH_REQUIRED, "Session ended")

    async def _close_socket(self, ws: WebSocket, code: int, reason: str):
        """Close ``ws``. A connection that has already closed or dropped cannot be closed again,
        and the detachment stands either way."""
        try:
            await asyncio.wait_for(ws.close(code=code, reason=reason), SEND_TIMEOUT_S)
        except (RuntimeError, WebSocketDisconnect, TimeoutError) as e:
            logger.warning(f"Could not close a connection in room {self.room_id}: {e}")

    def _members_payload(self) -> dict:
        host = self._host_user_id()
        seats = {**self.seat_by_user, **self.held_seats}
        holders = sorted(seats, key=lambda user: seats[user].value)
        watching = dict.fromkeys(u for u in self.connections.values() if u not in seats)
        members = [
            RoomMember(
                id=self.members[user].id,
                name=self.members[user].name,
                seated=user in self.seat_by_user,
                held=user in self.held_seats,
                admin=self.members[user].admin,
            )
            for user in [*holders, *watching]
        ]
        return ServerMembers(
            room=self.room_id,
            host=self.members[host].id if host in self.members else None,
            open_seats=len(PlayerId) - len(seats),
            members=members,
        ).model_dump()

    async def _announce_members(self):
        """Publish who is in the room: the seating to the lobby listing, and the `MEMBERS` roster to
        every connection."""
        self._sync_listing_seats()
        await self._broadcast(self._members_payload())

    def _sync_listing_seats(self):
        """Copy the seated names, the accounts holding seats and the count of seats no one holds
        onto the lobby listing."""
        if self.room_id in rooms:
            holders = frozenset({*self.seat_by_user, *self.held_seats})
            rooms[self.room_id]["players"] = self._roster()
            rooms[self.room_id]["seated_user_ids"] = holders
            rooms[self.room_id]["open_seats"] = len(PlayerId) - len(holders)

    async def handle_intent(self, ws: WebSocket, envelope: IntentEnvelope):
        """Apply one intent for the acting seat through the authoritative core, record it, and
        broadcast. A malformed or unauthorized intent is rejected with `ERROR`, state unchanged."""
        seat = await self._acting_seat(ws)
        if seat is None:
            return
        if envelope.op is IntentOp.SPAWN_CARD and not envelope.card_id:
            # The server mints spawn ids so a replay reproduces the same card; the client never
            # sends one.
            self._spawn_count += 1
            envelope = envelope.model_copy(update={"card_id": f"spawn-{self._spawn_count}"})
        if envelope.op is IntentOp.SPAWN_CARD and envelope.print_card_id:
            # A search-dialog spawn names a database card. The pure intent layer cannot touch the
            # database, so resolve it here and carry the built card, so replay stays database-free.
            record = await asyncio.to_thread(get_card_by_id, envelope.print_card_id)
            if record is None or not envelope.position:
                await _send(
                    ws,
                    ServerError(room=self.room_id, message="Unknown card", debug=True).model_dump(),
                )
                return
            creates_map, token_records = await asyncio.to_thread(
                get_creates_for_cards, [record["card_id"]]
            )
            intent = SpawnCard(
                card_id=envelope.card_id,
                position=BoardPos(*envelope.position),
                printed=build_print(record, creates=tuple(creates_map.get(record["card_id"], ()))),
                tokens=tuple(build_token_templates(token_records).items()),
            )
        else:
            try:
                intent = intent_from_envelope(envelope, self._intent_rng[seat])
            except (KeyError, ValueError, TypeError):
                await _send(
                    ws,
                    ServerError(
                        room=self.room_id, message="Invalid intent", debug=True
                    ).model_dump(),
                )
                return

        # Read before applying: once the card has moved there is no way to tell it came from a hand.
        discarding_favor = self._favor_leaving_hand(intent)
        events = apply_and_log(self.state, self.intent_log, seat, intent, ts=time.time())
        if not events:
            await _send(
                ws,
                ServerError(room=self.room_id, message="Intent rejected", debug=True).model_dump(),
            )
            # Re-send the authoritative view so any optimistic local change the client made for this
            # move (a hidden drag source, a card nudged to its drop point) snaps back.
            await self._send_snapshot(ws, seat)
            return
        if isinstance(intent, SpawnCard):
            self._token_names.update((tid, printed.name) for tid, printed in intent.tokens)
        await self.broadcast_snapshots()
        if discarding_favor:
            await self.log([{"text": f"{self._name_of(ws)} discards the Imperial Favor"}])
        else:
            await self._log_intent(seat, intent, events[0])
        if isinstance(intent, SearchDeck):
            await self._send_deck_contents(ws, intent)

    async def _send_deck_contents(self, ws: WebSocket, intent: SearchDeck):
        """Deliver the searched deck's ordered cards to the requesting owner alone.

        The intent is owner-gated upstream (``_search_deck`` rejects a non-owner before this runs),
        so the deck named by ``intent.deck`` belongs to the player on ``ws``. The cards go only to
        ``ws``, never broadcast, so deck order stays private to its owner.
        """
        deck = self.state.decks.get(intent.deck)
        if deck is None:
            return
        # A bounded search reveals only the top N cards (stored top-last), not the whole deck.
        cards = deck.cards
        if intent.limit is not None and intent.limit > 0:
            cards = cards[-intent.limit :]
        message = ServerDeckContents(
            room=self.room_id,
            deck={"owner": intent.deck.owner.name, "side": intent.deck.side.value},
            cards=serialize_deck_cards(cards),
        )
        await _send(ws, message.model_dump())

    async def handle_load_deck(self, ws: WebSocket, yaml_text: str, filename: str | None = None):
        """Parse a deck-builder export YAML for the acting player, stash its dynasty/fate/pre-game
        name lists for setup, and announce the load. A decklist that yields no recognizable cards
        is rejected with `ERROR` and nothing is stashed."""
        if await self._acting_seat(ws) is None:
            return
        user_id = self.connections[ws]
        parsed = parse_deck_yaml(yaml_text)
        if not (parsed["pre_game"] or parsed["dynasty"] or parsed["fate"]):
            await _send(
                ws,
                ServerError(
                    room=self.room_id, message="Deck has no recognizable cards"
                ).model_dump(),
            )
            return
        deck = PendingDeck(parsed=parsed, name=_deck_display_name(parsed, filename))
        self.pending_decks[user_id] = deck
        self.state.bump_version()
        await self.broadcast_snapshots()
        await self.log([{"text": f"{self._name_of(ws)} loaded "}, {"text": deck.name}])

    async def handle_ready(self, ws: WebSocket, ready: bool, seq: int):
        """Set the acting seat's ready flag and deal the opening table once every connected seat
        is ready.

        Readying requires a loaded deck. A lone seated player who readies is dealt a one-seat
        goldfish table. ``seq`` is the version of the snapshot the player acted from. A ready sent
        from a view older than the last change in who is seated is recorded but deals nothing, and
        the fresh snapshot lets the player confirm against the current table. Setup runs at most
        once, so use `RESET` to start a fresh game.
        """
        seat = await self._acting_seat(ws)
        if seat is None:
            return
        if ready and self.connections[ws] not in self.pending_decks:
            await _send(
                ws,
                ServerError(room=self.room_id, message="Load a deck before readying").model_dump(),
            )
            return
        self.state.seats[seat].ready = ready
        self.state.bump_version()
        self.intent_log.append(
            SessionEntry(
                ts=time.time(),
                seat=seat,
                name=self.state.seats[seat].name,
                event="ready" if ready else "unready",
            )
        )
        unresolved: dict[int, list[str]] = {}
        if ready and not self.setup_done and seq >= self.roster_seq and self._ready_to_deal():
            unresolved = await self._run_setup()
            self.setup_done = True
            self._set_listing_state(RoomState.PLAYING)
        await self.broadcast_snapshots()
        for user_id, names in unresolved.items():
            await self._tell(user_id, f"Not found, so left out of your deck: {', '.join(names)}")

    def _ready_to_deal(self) -> bool:
        seated = self._connected_seats()
        return bool(seated) and all(self.state.seats[seat].ready for seat in seated)

    async def handle_reset(self, ws: WebSocket):
        """Record the acting seat's vote for a new game. The table clears only once every seated
        player has agreed, though a lone goldfisher's vote is unanimous on its own. A player whose
        opponent left mid-game is likewise unanimous alone, and the reset releases the seat held for
        the absent player. Connected seats and loaded decks are kept so players can ready up again
        immediately."""
        seat = await self._acting_seat(ws)
        if seat is None:
            return
        self.reset_votes.add(seat)
        if self.reset_votes >= self._connected_seats():
            self._clear_table()
            await self.broadcast_snapshots()
            await self.log([{"text": "A new game begins"}])
        else:
            self.state.bump_version()
            await self.broadcast_snapshots()
            await self.log([{"text": f"{self._name_of(ws)} wants a new game"}])

    async def handle_take_favor(self, ws: WebSocket):
        """Give the acting seat the Imperial Favor: clear every favor proxy on the table, then spawn
        a fresh one face-up in their hand.

        No legality check of any kind. The online table is a manual sandbox with no rules engine, so
        lobbying is table etiquette rather than something the server adjudicates. The sweep runs
        server-side rather than on the client so two seats claiming it at once cannot both keep a
        copy.
        """
        seat = await self._acting_seat(ws)
        if seat is None:
            return
        if IMPERIAL_FAVOR_ID not in self.state.creatable_tokens:
            # Checked before the sweep, which is destructive: a table between a reset and its next
            # deal has no template to spawn from, and clearing the Favor without replacing it would
            # take it off the table entirely.
            await _send(
                ws, ServerError(room=self.room_id, message="Could not take the Favor").model_dump()
            )
            return
        held = [
            card for card in self.state.cards_by_id.values() if card.printed_id == IMPERIAL_FAVOR_ID
        ]
        # Read before the sweep removes them. Whoever loses it is named in the log, so the other
        # player is not left to notice a card vanish from their hand; re-taking your own names
        # nobody.
        taken_from = next((card.owner for card in held if card.owner is not seat), None)
        for card in held:
            apply_and_log(self.state, self.intent_log, seat, RemoveCard(card.id), ts=time.time())

        self._spawn_count += 1
        spawn = SpawnCard(
            card_id=f"spawn-{self._spawn_count}",
            token_id=IMPERIAL_FAVOR_ID,
            zone=ZoneKey(seat, ZoneRole.HAND),
            shown=True,
        )
        events = apply_and_log(self.state, self.intent_log, seat, spawn, ts=time.time())
        if not events:
            await _send(
                ws, ServerError(room=self.room_id, message="Could not take the Favor").model_dump()
            )
            return
        await self.broadcast_snapshots()
        line = f"{self._name_of(ws)} takes the Imperial Favor"
        if taken_from is not None:
            line += f" from {self.state.seats[taken_from].name}"
        await self.log([{"text": line}])

    async def handle_target(self, ws: WebSocket, sources: list[str], target: str):
        """Broadcast and log the acting seat pointing ``sources`` at ``target``, dropping a source
        that is the target itself. Refuse a card that is neither on the battlefield nor in a
        Province."""
        seat = await self._acting_seat(ws)
        if seat is None:
            return
        pointing = [card_id for card_id in dict.fromkeys(sources) if card_id != target]
        on_table = self._table_card_ids()
        if not pointing or target not in on_table or not on_table.issuperset(pointing):
            await _send(
                ws,
                ServerError(room=self.room_id, message="Invalid target", debug=True).model_dump(),
            )
            return
        payload = ServerTarget(
            room=self.room_id, seat=seat.name, sources=pointing, target=target
        ).model_dump()
        await self._broadcast(payload)
        await self.log(describe_target(self.state, self._name_of(ws), pointing, target))

    async def handle_count(self, ws: WebSocket, stat: CountedStat, card_ids: list[str]):
        """Log the acting seat's printed count of ``stat`` over the selected cards."""
        if await self._acting_seat(ws) is None:
            return
        count = count_printed(self.state, stat, card_ids)
        await self.log(*describe_count(self.state, self._name_of(ws), count))

    def _table_card_ids(self) -> set[str]:
        ids = {card.id for card in self.state.battlefield.cards}
        ids.update(
            card.id
            for key, zone in self.state.zones.items()
            if key.role is ZoneRole.PROVINCE
            for card in zone.cards
        )
        return ids

    def _clear_table(self):
        names = {seat: info.name for seat, info in self.state.seats.items()}
        prev_seq = self.state.seq
        self.state = TableState.empty_two_seat(names[PlayerId.P1], names[PlayerId.P2])
        # Carry the view version across the reset so seq stays strictly increasing for the room's
        # life; a client never sees it go backwards on a new game.
        self.state.seq = prev_seq + 1
        connected = self._connected_seats()
        for seat in connected:
            self.state.seats[seat].connected = True
        # A seat held for a player who left mid-game frees with the game it was held for.
        self.held_seats = {}
        self.intent_log = IntentLog(initial=InitialRecord.from_state(self.state))
        self._new_game_rng()
        self.reset_votes.clear()
        self.setup_done = False
        self._set_listing_state(RoomState.WAITING)
        self._sync_listing_seats()

    def _set_listing_state(self, state: RoomState):
        """Set the state the lobby shows for this room."""
        # A room deleted through the API can still have live connections finishing a game.
        if self.room_id in rooms:
            rooms[self.room_id]["state"] = state

    async def _run_setup(self) -> dict[int, list[str]]:
        """Resolve each seated player's deck and deal the opening table, then re-seed the intent log
        so the post-setup state is the replay head.

        Returns
        -------
        dict mapping int to list of str
            By account id, the decklist names that no card record matched, for each dealt deck
            with any. Those entries are left out of the deal.
        """
        owners = {
            seat: user for user, seat in self.seat_by_user.items() if user in self.pending_decks
        }
        listed_harvesters = {
            seat: _lists_bamboo_harvesters(self.pending_decks[user].parsed)
            for seat, user in owners.items()
        }
        decks = {
            seat: _with_bamboo_harvesters(self.pending_decks[user].parsed)
            for seat, user in owners.items()
        }
        # Fetch the recipients and any art-swap donors (a borrowed printing's card may not otherwise
        # be in either deck), so the resolver can recomposite custom art.
        names = sorted(
            {
                name
                for parsed in decks.values()
                for section in _DECK_SECTIONS
                for entry in parsed[section]
                for name in _entry_names(entry)
            }
        )
        records = await asyncio.to_thread(get_cards_by_names, names)
        backs = await asyncio.to_thread(get_back_faces, back_face_ids(records))
        # One relational pull of every token the loaded cards can create, so spawning a token needs
        # no live database call. The templates live on the table for the rest of the game.
        card_ids = [record["card_id"] for record in records]
        creates_map, token_records = await asyncio.to_thread(get_creates_for_cards, card_ids)
        self.state.creatable_tokens = build_token_templates(token_records)
        # Merged after the assignment above, which replaces the dict rather than updating it.
        proxies = await asyncio.to_thread(get_rulebook_proxies)
        self.state.creatable_tokens.update(build_token_templates(proxies))
        self._token_names = {tid: tpl.name for tid, tpl in self.state.creatable_tokens.items()}
        deals = self._deal_rng.spawn(len(decks))
        unresolved: dict[int, list[str]] = {}
        for (seat, parsed), deal in zip(decks.items(), deals, strict=True):
            resolved = resolve_decklist(parsed, records, seat, creates_map, backs=backs)
            setup_seat(self.state, seat, resolved, rng=deal)
            # The player is told only about names from their own list, not the Harvesters the deal
            # added.
            missing = [
                name
                for name in resolved.unresolved
                if card_slug(name) != BAMBOO_HARVESTERS_ID or listed_harvesters[seat]
            ]
            if missing:
                unresolved[owners[seat]] = missing
        # In a two-player game the lower-honor seat goes second, its stronghold flipped to its back
        # face (when it has one). An honor tie draws whose stronghold flips. A goldfish/solo table
        # (one seat) leaves its front.
        seats = tuple(decks)
        if len(seats) == 2:
            flip_second_player_stronghold(self.state, seats, rng=self._deal_rng)
        settle_bamboo_harvesters(self.state, seats)
        self.intent_log = IntentLog(initial=InitialRecord.from_state(self.state))
        return unresolved

    def _snapshot_payload(self, viewer: PlayerId | None) -> dict:
        room = RoomStatus(
            dealt=self.setup_done,
            seats={
                seat: SeatStatus(
                    deck=deck.name if (deck := self.pending_decks.get(user)) else None,
                    wants_new_game=seat in self.reset_votes,
                )
                for user, seat in self.seat_by_user.items()
            },
        )
        view = serialize_snapshot(
            redact(self.state, viewer), room=room, token_names=self._token_names
        )
        return ServerSnapshot(room=self.room_id, snapshot=view).model_dump()

    async def _send_snapshot(self, ws: WebSocket, viewer: PlayerId | None):
        """Send one connection its redacted `SNAPSHOT`: its seat's view, or the public view."""
        await _send(ws, self._snapshot_payload(viewer))

    async def broadcast_snapshots(self):
        """Send each seated player its own redacted `SNAPSHOT` and every observer the public one,
        building each view once however many connections share it. The opponent's hand and
        face-down cards are stubs in the bytes that reach a connection not entitled to them."""
        recipients = [(ws, self.seat_by_user.get(user)) for ws, user in self.connections.items()]
        viewers = {viewer for _, viewer in recipients}
        payloads = {viewer: self._snapshot_payload(viewer) for viewer in viewers}
        failed = []
        for ws, viewer in recipients:
            try:
                await _send(ws, payloads[viewer])
            except Exception as e:
                logger.error(f"Failed to send snapshot: {e!r}")
                failed.append((ws, e))
        await self._drop_failed(failed)

    async def _broadcast(self, payload: dict):
        """Send one shared JSON payload (chat/log) to every connected player, evicting any that
        fail."""
        failed = []
        for ws in list(self.connections):
            try:
                await _send(ws, payload)
            except Exception as e:
                logger.error(f"Failed to send to player: {e!r}")
                failed.append((ws, e))
        await self._drop_failed(failed)

    async def _drop_failed(self, failed: list[tuple[WebSocket, Exception]]):
        """Remove each connection a broadcast could not reach. One that timed out is still open, so
        it is also closed with ``SLOW_CONSUMER``, in the background since it is not reading."""
        for ws, error in failed:
            await self.remove_player(ws)
            if isinstance(error, TimeoutError):
                closing = asyncio.create_task(
                    self._close_socket(ws, SLOW_CONSUMER, "Too slow to keep up")
                )
                self._closing.add(closing)
                closing.add_done_callback(self._closing.discard)

    @staticmethod
    def _append_capped(history: list[dict], entry: dict):
        history.append(entry)
        if len(history) > HISTORY_LIMIT:
            del history[:-HISTORY_LIMIT]

    async def handle_chat(self, ws: WebSocket, text: str):
        """Record a chat line on the durable tape and broadcast it to the whole room, then refer a
        line that starts ``@judge`` to the judge."""
        user_id = self.connections.get(ws)
        if user_id is None:
            return
        member = self.members[user_id]
        await self._post_chat(member.name, member.id, text)
        question = asked_question(text)
        if question is not None:
            await self._refer_to_judge(user_id, question)

    async def _post_chat(
        self, sender: str, member_id: str, text: str, parts: list[ChatPart] | None = None
    ):
        self.intent_log.append(ChatEntry(ts=time.time(), sender=sender, text=text))
        payload = ServerChat(
            room=self.room_id, sender=sender, member=member_id, text=text, parts=parts
        ).model_dump(by_alias=True, exclude_none=True)
        self._append_capped(self.chat_history, payload)
        await self._broadcast(payload)

    async def _refer_to_judge(self, user_id: int, question: str):
        """Start the judge on ``question`` in the background, so the room carries on while it
        rules, or say why it will not: to the room while the judge is disabled, else privately. A
        server without an API key, or with an invalid model or effort, has no judge."""
        client = judge_client()
        if client is None:
            await self._tell(user_id, JUDGE_UNAVAILABLE)
            return
        try:
            model, effort = judge_model(), judge_effort()
        except ValueError:
            await self._tell(user_id, JUDGE_UNAVAILABLE)
            return
        if model is None:
            await self._post_judge_line(disabled_reply())
            return
        wait = judge_allowance.wait(user_id, time.monotonic())
        if wait:
            await self._tell(user_id, f"You can ask the judge again in {math.ceil(wait)} seconds.")
            return
        self._rulings_due += 1
        judging = asyncio.create_task(self._judge(user_id, question, client, model, effort))
        self._judging.add(judging)
        judging.add_done_callback(self._judging.discard)
        waiting = ServerJudging(room=self.room_id, working=True, model=JUDGE_MODEL_NAMES[model])
        await self._broadcast(waiting.model_dump(exclude_none=True))

    async def _post_judge_line(self, parts: list[tuple[str, str | None]]):
        """Post a line from the judge, given as runs of prose and links."""
        text = "".join(run for run, _ in parts)
        chat_parts = [ChatPart(text=run, url=url) for run, url in parts]
        await self._post_chat(JUDGE_NAME, JUDGE_MEMBER, text, chat_parts)

    async def _post_ruling(self, parts: list[tuple[str, str | None]]):
        """Post the judge's ruling, and tell the room whether the judge is still working on another
        question."""
        async with self.lock:
            await self._post_judge_line(parts)
            self._rulings_due -= 1
            working = self._rulings_due > 0
            done = ServerJudging(
                room=self.room_id,
                working=working,
                model=JUDGE_MODEL_NAMES[judge_model()] if working else None,
            )
            await self._broadcast(done.model_dump(exclude_none=True))

    async def _judge(
        self,
        user_id: int,
        question: str,
        client: anthropic.AsyncAnthropic,
        model: str,
        effort: str,
    ):
        """Rule on ``question``, post the ruling, and record both. Any failure before the ruling
        posts the failure line instead, so the room never waits on a ruling that will not come."""
        try:
            context = await asyncio.to_thread(judge_context)
            reply = await ask_judge(client, model, effort, context, question)
        except Exception:
            logger.exception("The judge failed in room %s", self.room_id)
            await self._post_ruling([(FAILED_REPLY, None)])
            return
        if reply.error is not None:
            logger.warning("The judge failed in room %s: %s", self.room_id, reply.error)
        await self._post_ruling(reply.chat_parts())
        try:
            await asyncio.to_thread(
                _record_judge_question,
                user_id=user_id,
                room_id=self.room_id,
                rulebook=context.rules.name,
                rulebook_version=context.rules.version,
                reply=reply,
            )
        except Exception:
            logger.exception("Could not record a judge question from room %s", self.room_id)

    async def log(self, parts: list[dict], rows: list[dict] | None = None):
        """Store and broadcast a game-log line (text and card-link segments), with the tree of
        ``rows`` drawn under it when given, to the whole room."""
        payload = ServerLog(room=self.room_id, parts=parts, rows=rows).model_dump(exclude_none=True)
        self._append_capped(self.log_history, payload)
        await self._broadcast(payload)

    async def _tell(self, user_id: int, text: str):
        """Send a game-log line to one account's connections only, kept out of the room's log
        history."""
        payload = ServerLog(room=self.room_id, parts=[{"text": text}]).model_dump()
        for ws in self._connections_of(user_id):
            await _send(ws, payload)

    def _favor_leaving_hand(self, intent: Intent) -> bool:
        """Whether this intent takes the Imperial Favor out of the hand holding it.

        Every route out of a hand is the holder discarding it, whether played to the battlefield,
        moved to a discard, or removed outright. A copy can only leave a hand once, so a played
        Favor later swept off the battlefield does not report a second discard.
        """
        if intent.op not in (IntentOp.MOVE_CARD, IntentOp.REMOVE_CARD):
            return False
        card = self.state.cards_by_id.get(getattr(intent, "card_id", None))
        if card is None or card.printed_id != IMPERIAL_FAVOR_ID:
            return False
        return any(
            key.role is ZoneRole.HAND and any(held is card for held in zone.cards)
            for key, zone in self.state.zones.items()
        )

    async def _log_intent(self, seat: PlayerId, intent: Intent, event: Event):
        """Append a human-readable game-log line for an accepted intent, unless it is one not shown
        (card repositioning)."""
        parts = describe_intent(self.state, self.state.seats[seat].name, intent, event)
        if parts:
            await self.log(parts)


active_game_rooms: dict[str, GameRoom] = {}

ROOM_TTL = timedelta(hours=2)
EVICTION_INTERVAL = 300


def _is_stale(room_id: str, now: datetime) -> bool:
    """Whether a room has had no connection for ``ROOM_TTL``: since it was made, if no one has
    opened its game, else since its last connection closed. A seat held mid-game lapses with it."""
    game_room = active_game_rooms.get(room_id)
    if game_room is None:
        return now - datetime.fromisoformat(rooms[room_id]["created_at"]) > ROOM_TTL
    return game_room.vacant_for() > ROOM_TTL.total_seconds()


def evict_stale_rooms_now():
    """Delete every stale room from the lobby and drop its game."""
    now = datetime.now(timezone.utc)
    for room_id in [room_id for room_id in rooms if _is_stale(room_id, now)]:
        del rooms[room_id]
        active_game_rooms.pop(room_id, None)
        logger.info(f"Evicted stale room {room_id}")


async def evict_stale_rooms():
    while True:
        await asyncio.sleep(EVICTION_INTERVAL)
        evict_stale_rooms_now()


# Sized for the largest legitimate frame, a LOAD_DECK carrying a full decklist YAML (~3-4 KiB of
# content, capped at 16 KiB by LoadDeckRequest). Realtime intents are tiny; the token-bucket
# throttle below, not this per-frame cap, is what bounds a flood.
MAX_WS_MESSAGE_SIZE = 32768

# Per-connection message throttle (token bucket). The refill must exceed the drag send rate
# (board.js DRAG_SEND_MS) or dragging a card drains the bucket and the server closes the socket; a
# genuine flood far above the refill still drains the burst and gets closed.
WS_MSG_BURST = 60
WS_MSG_REFILL_PER_SEC = 30

ALLOWED_WS_ORIGINS = frozenset(allowed_origins())


def _origin_allowed(websocket: WebSocket) -> bool:
    """Reject cross-origin browser handshakes from sites not on the allowlist (CSWSH defense).

    A missing Origin header (native clients) and same-origin requests (the page that opened the
    socket is served by this app) are allowed. Browsers always send Origin on cross-site connects.
    """
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    if origin in ALLOWED_WS_ORIGINS:
        return True
    host = websocket.headers.get("host")
    return bool(host) and urlparse(origin).netloc == host


def _refill(tokens: float, last: float) -> tuple[float, float]:
    now = time.monotonic()
    return min(WS_MSG_BURST, tokens + (now - last) * WS_MSG_REFILL_PER_SEC), now


async def _authenticate(websocket: WebSocket) -> dict | None:
    """The authenticated account behind the handshake, or None."""
    return await auth.user_for_websocket(websocket)


async def _end_when_session_lapses(websocket: WebSocket, game_room: GameRoom):
    """End ``websocket``'s part in the room once the session it was opened with stops resolving:
    logged out, expired, banned, deleted, or no longer approved. A session that cannot be checked,
    because the accounts database fails, ends the same way. Each check that passes brings the
    member's role up to date, so a granted or revoked admin role takes effect in the room."""
    while True:
        await asyncio.sleep(SESSION_RECHECK_S)
        try:
            user = await _authenticate(websocket)
        except psycopg.Error:
            logger.exception(f"Could not re-check a session in room {game_room.room_id}")
            break
        if user is None:
            break
        async with game_room.lock:
            await game_room.refresh_role(user)
    async with game_room.lock:
        await game_room.end_session(websocket)


@router.websocket("/{room_id}")
async def websocket_endpoint(websocket: WebSocket, room_id: str):
    if not _origin_allowed(websocket):
        await websocket.close(code=ORIGIN_NOT_ALLOWED, reason="Origin not allowed")
        return

    # Play is login-required: an anonymous handshake (no valid session cookie) is refused.
    user = await _authenticate(websocket)
    if user is None:
        await websocket.close(code=AUTH_REQUIRED, reason="Authentication required")
        return

    if room_id not in rooms:
        await websocket.close(code=ROOM_NOT_FOUND, reason="Room not found")
        return

    if room_id not in active_game_rooms:
        active_game_rooms[room_id] = GameRoom(room_id)
    game_room = active_game_rooms[room_id]
    if not game_room.admits(user["id"]):
        await websocket.close(code=ROOM_FULL, reason="Room full")
        return

    client_ip = websocket.client.host if websocket.client else "unknown"
    if ip_connections.get(client_ip, 0) >= MAX_CONNECTIONS_PER_IP:
        await websocket.close(code=TOO_MANY_CONNECTIONS, reason="Too many connections")
        return

    await websocket.accept()
    ip_connections[client_ip] = ip_connections.get(client_ip, 0) + 1
    session_watch = asyncio.create_task(_end_when_session_lapses(websocket, game_room))

    player_name = None

    tokens = float(WS_MSG_BURST)
    last_refill = time.monotonic()

    try:
        while True:
            data = await websocket.receive_text()
            if len(data) > MAX_WS_MESSAGE_SIZE:
                await websocket.close(code=1009, reason="Message too large")
                return

            tokens, last_refill = _refill(tokens, last_refill)
            if tokens < 1:
                await websocket.close(code=1008, reason="Rate limit exceeded")
                return
            tokens -= 1

            try:
                message = ClientMessage.model_validate_json(data)
            except ValidationError:
                await websocket.close(code=1003, reason="Invalid message")
                return

            async with game_room.lock:
                if session_watch.done():
                    # The session lapsed, so nothing more from this socket is acted on.
                    return
                if message.type == "JOIN":
                    if message.join is None:
                        await websocket.close(code=1003, reason="JOIN requires a name")
                        return
                    # Identity comes from the authenticated account, not the client frame; the JOIN
                    # name is vestigial and ignored.
                    player_name = user["display_name"]
                    if not await game_room.add_player(
                        websocket, user, observe=message.join.observe
                    ):
                        return

                elif message.type == "INTENT":
                    if message.intent is not None:
                        await game_room.handle_intent(websocket, message.intent)

                elif message.type == "CHAT":
                    if message.chat is not None:
                        await game_room.handle_chat(websocket, message.chat.text)

                elif message.type == "LOAD_DECK":
                    if message.load_deck is not None:
                        await game_room.handle_load_deck(
                            websocket, message.load_deck.yaml, message.load_deck.filename
                        )

                elif message.type == "READY":
                    if message.ready is not None:
                        await game_room.handle_ready(
                            websocket, message.ready.ready, message.ready.seq
                        )

                elif message.type == "RESET":
                    await game_room.handle_reset(websocket)

                elif message.type == "TAKE_FAVOR":
                    await game_room.handle_take_favor(websocket)

                elif message.type == "MODERATE":
                    if message.moderate is not None:
                        await game_room.handle_moderate(
                            websocket, message.moderate.action, message.moderate.member
                        )

                elif message.type == "TARGET":
                    if message.target is not None:
                        await game_room.handle_target(
                            websocket, message.target.sources, message.target.target
                        )

                elif message.type == "COUNT":
                    if message.count is not None:
                        await game_room.handle_count(
                            websocket, message.count.stat, message.count.card_ids
                        )

                elif message.type == "PING":
                    await _send(websocket, {"type": "PONG"})

    except WebSocketDisconnect:
        logger.info(f"WebSocket disconnected for player {player_name} in room {room_id}")
        if player_name:
            async with game_room.lock:
                await game_room.remove_player(websocket)

    except TimeoutError:
        logger.warning(f"Dropped a connection in room {room_id} that stopped reading")
        await game_room._close_socket(websocket, SLOW_CONSUMER, "Too slow to keep up")

    except Exception as e:
        logger.error(f"WebSocket error in room {room_id}: {e}", exc_info=True)
        error = ServerError(
            room=room_id,
            message="An internal error occurred",
        )
        try:
            await websocket.send_json(error.model_dump())
        except Exception:
            pass

    finally:
        session_watch.cancel()
        ip_connections[client_ip] = max(0, ip_connections.get(client_ip, 1) - 1)
        if websocket in game_room.connections:
            async with game_room.lock:
                await game_room.remove_player(websocket)
