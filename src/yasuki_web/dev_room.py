import argparse
import asyncio
import json

from collections.abc import Callable
from dataclasses import dataclass

import httpx
import websockets

from yasuki_web.auth import SESSION_COOKIE

DEFAULT_SERVER = "http://127.0.0.1:8000"
SEAT_ACCOUNTS = ("test_p1", "test_p2")
DISCARD_ROLES = {"FATE": "fate_discard", "DYNASTY": "dynasty_discard"}

SAMPLE_DECKS = {
    "crab": """\
name: Sample Crab
Pre-Game:
  - Kyuden Hida
Dynasty:
  - 3x Kuni Yori
  - 3x Hida O-Ushi
  - 3x Hida Amoro
  - 3x Gold Mine
  - 3x Hida Tsuru
Fate:
  - 3x Ambush
  - 3x Banzai!
  - 3x Iron Mountain
  - 3x Rallying Cry
  - 3x Superior Tactics
""",
    "crane": """\
name: Sample Crane
Pre-Game:
  - Kyuden Doji
Dynasty:
  - 3x Doji Hoturi
  - 3x Kakita Toshimoko
  - 3x Doji Kurohito
  - 3x Gold Mine
  - 3x Kaiu Suman
Fate:
  - 3x Feign Death
  - 3x Kharmic Strike
  - 3x Ring of Fire
  - 3x Block Supply Lines
  - 3x Way of Deception
""",
}


class DevLoginUnavailable(RuntimeError):
    pass


class RoomError(RuntimeError):
    pass


def sign_in(server: str, account: str) -> str:
    """Return a session cookie for the dev account ``account``, creating it on first use.

    Raises
    ------
    DevLoginUnavailable
        If the server was started without ``YASUKI_DEV_LOGIN``.
    httpx.HTTPStatusError
        If the server fails the sign-in any other way.
    """
    response = httpx.get(f"{server}/auth/dev-login", params={"as": account})
    if response.status_code == 404:
        raise DevLoginUnavailable(f"{server} has no dev login: start it with YASUKI_DEV_LOGIN=1")
    if response.is_error:
        response.raise_for_status()
    return response.cookies[SESSION_COOKIE]


def create_room(server: str, cookie: str, name: str) -> str:
    response = httpx.post(
        f"{server}/api/rooms", json={"room_name": name}, cookies={SESSION_COOKIE: cookie}
    )
    response.raise_for_status()
    return response.json()["room_id"]


def delete_room(server: str, cookie: str, room: str) -> None:
    response = httpx.delete(f"{server}/api/rooms/{room}", cookies={SESSION_COOKIE: cookie})
    response.raise_for_status()


@dataclass
class Player:
    room: str
    socket: websockets.ClientConnection
    seat: str | None = None
    view: dict | None = None

    async def send(self, message_type: str, **payload) -> None:
        await self.socket.send(json.dumps({"type": message_type, "room": self.room, **payload}))

    async def receive(
        self, message_type: str, until: Callable[[dict], bool] = lambda _: True
    ) -> dict:
        """Return the next ``message_type`` frame that satisfies ``until``, skipping the rest.

        Raises
        ------
        RoomError
            If the server answers with ``ERROR``.
        """
        while True:
            message = json.loads(await self.socket.recv())
            if message["type"] == "ERROR":
                raise RoomError(message["message"])
            if message["type"] == message_type and until(message):
                return message

    async def snapshot(self, until: Callable[[dict], bool] = lambda _: True) -> dict:
        message = await self.receive("SNAPSHOT", lambda frame: until(frame["snapshot"]))
        self.view = message["snapshot"]
        return self.view

    async def load_and_ready(self, deck_yaml: str) -> None:
        await self.send("LOAD_DECK", load_deck={"yaml": deck_yaml})
        current = await self.snapshot()
        await self.send("READY", ready={"ready": True, "seq": current["seq"]})

    async def discard_from_decks(self, count: int) -> None:
        """Move the top ``count`` cards of each of this seat's decks into its discard piles."""
        for side, role in DISCARD_ROLES.items():
            destination = {"kind": "zone", "zone": {"owner": self.seat, "role": role, "idx": None}}
            move = {
                "op": "MOVE_DECK_TOP",
                "deck": {"owner": self.seat, "side": side},
                "to": destination,
            }
            for _ in range(count):
                await self.send("INTENT", intent=move)
        await self.snapshot(
            until=lambda view: all(
                len(view["zones"].get(f"{self.seat}:{role}", [])) >= count
                for role in DISCARD_ROLES.values()
            )
        )

    async def close(self) -> None:
        await self.socket.close()


async def join(server: str, room: str, cookie: str, *, observe: bool = False) -> Player:
    socket = await websockets.connect(
        f"{server.replace('http', 'ws', 1)}/ws/{room}",
        additional_headers={"Cookie": f"{SESSION_COOKIE}={cookie}"},
    )
    player = Player(room=room, socket=socket)
    await player.send("JOIN", join={"name": "dev", "observe": observe})
    player.seat = (await player.snapshot())["your_seat"]
    return player


def is_dealt(view: dict) -> bool:
    return view["dealt"]


async def build_dealt_room(server: str, *, decks: tuple[str, str], discards: int) -> str:
    """Create a room, seat two dev accounts, deal ``decks`` to them, and leave their seats held.

    Parameters
    ----------
    server : str
        Base URL of a server running with the dev login.
    decks : tuple of str
        Keys of ``SAMPLE_DECKS``, for P1 and P2.
    discards : int
        Cards moved from the top of every deck into its owner's discard pile after the deal.

    Returns
    -------
    room : str
        The new room's id. The first seat's account, ``test_p1``, hosts it.
    """
    cookies = [sign_in(server, account) for account in SEAT_ACCOUNTS]
    room = create_room(server, cookies[0], name="Test room")
    players = [await join(server, room, cookie) for cookie in cookies]

    for player, deck in zip(players, decks, strict=True):
        await player.load_and_ready(SAMPLE_DECKS[deck])
    for player in players:
        await player.snapshot(until=is_dealt)
    if discards:
        for player in players:
            await player.discard_from_decks(discards)

    for player in players:
        await player.close()
    return room


async def seat_opponent(server: str, room: str, *, account: str, deck: str) -> str:
    """Take a free seat in ``room`` as ``account``, load ``deck``, ready, and wait for the deal.

    Staying connected until the deal is what keeps the seat: before it, a seat whose last connection
    closes is freed, and after it the seat is held for the account.

    Returns
    -------
    seat : str
        The seat taken.

    Raises
    ------
    RoomError
        If the room has no free seat for ``account``.
    """
    player = await join(server, room, sign_in(server, account))
    if player.seat is None:
        await player.close()
        raise RoomError(f"Room {room} has no free seat for {account}")
    await player.load_and_ready(SAMPLE_DECKS[deck])
    await player.snapshot(until=is_dealt)
    await player.close()
    return player.seat


async def send_chat(
    server: str, room: str, *, account: str, lines: list[str], interval: float
) -> None:
    """Join ``room`` as an observing ``account`` and say ``lines``, ``interval`` seconds apart."""
    player = await join(server, room, sign_in(server, account), observe=True)
    for index, line in enumerate(lines):
        if index:
            await asyncio.sleep(interval)
        await player.send("CHAT", chat={"text": line})
        await player.receive("CHAT", lambda frame: frame["text"] == line)
    await player.close()


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="test-room",
        description="Set up rooms on a local server for checking the play page by hand.",
    )
    parser.add_argument("--server", default=DEFAULT_SERVER)
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create", help="create a dealt two-player room to watch")
    create.add_argument("--decks", nargs=2, choices=SAMPLE_DECKS, default=["crab", "crane"])
    create.add_argument("--discards", type=int, default=0, help="cards per discard pile")

    opponent = commands.add_parser("opponent", help="take the free seat in a room and ready")
    opponent.add_argument("room")
    opponent.add_argument("--deck", choices=SAMPLE_DECKS, default="crane")
    opponent.add_argument("--as", dest="account", default="opponent")

    chat = commands.add_parser("chat", help="say lines in a room as an observer")
    chat.add_argument("room")
    chat.add_argument("lines", nargs="+")
    chat.add_argument("--as", dest="account", default="chatter")
    chat.add_argument("--interval", type=float, default=1.0, help="seconds between lines")

    delete = commands.add_parser("delete", help="delete a room as its host")
    delete.add_argument("room")
    delete.add_argument("--as", dest="account", default=SEAT_ACCOUNTS[0])

    return parser.parse_args(argv)


async def run(arguments: argparse.Namespace) -> None:
    server = arguments.server
    match arguments.command:
        case "create":
            room = await build_dealt_room(
                server, decks=tuple(arguments.decks), discards=arguments.discards
            )
            print(f"Room {room} is dealt. Open {server}/play and observe it by id.")
        case "opponent":
            print(f"Waiting in room {arguments.room} for the table to be dealt...")
            seat = await seat_opponent(
                server, arguments.room, account=arguments.account, deck=arguments.deck
            )
            print(f"Dealt, with {arguments.account} holding {seat}.")
        case "chat":
            await send_chat(
                server,
                arguments.room,
                account=arguments.account,
                lines=arguments.lines,
                interval=arguments.interval,
            )
        case "delete":
            delete_room(server, sign_in(server, arguments.account), arguments.room)
            print(f"Deleted room {arguments.room}.")


def main(argv: list[str] | None = None) -> None:
    try:
        asyncio.run(run(parse_arguments(argv)))
    except (DevLoginUnavailable, RoomError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
