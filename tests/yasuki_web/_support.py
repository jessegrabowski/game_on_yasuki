from yasuki_core.engine.players import PlayerId
from yasuki_web.websocket import GameRoom, Member

# Header a test connection uses to name its player; conftest's fake authenticator turns it into a
# stable account. Connections sharing a name share an id (and thus a seat).
WS_USER_HEADER = "x-test-user"

_account_ids: dict[str, int] = {}


def _id_for(name: str) -> int:
    return _account_ids.setdefault(name, len(_account_ids) + 1)


def account(name: str) -> dict:
    """A synthetic authenticated account for unit tests that seat players directly.

    The same name always maps to the same id, so naming one player twice models that player's
    second tab, while distinct names are distinct players.
    """
    return {"id": _id_for(name), "display_name": name}


def as_user(name: str) -> dict[str, str]:
    """WebSocket handshake header that signs a test connection in as ``name``."""
    return {WS_USER_HEADER: name}


class FakeWS:
    """A connection that records the frames sent to it and the code it was closed with."""

    def __init__(self):
        self.sent = []
        self.closed_with = None

    async def send_json(self, payload):
        self.sent.append(payload)

    async def close(self, code, reason):
        self.closed_with = code


def attach(room: GameRoom, ws: FakeWS, name: str, seat: PlayerId | None = None):
    """Bind ``ws`` to ``name``'s account in ``room`` without the join handshake, seated at ``seat``
    or observing when it is None."""
    user_id = account(name)["id"]
    room.connections[ws] = user_id
    room.members[user_id] = Member(id=f"m{user_id}", name=name, avatar=None, admin=False)
    if seat is not None:
        room.seat_by_user[user_id] = seat
