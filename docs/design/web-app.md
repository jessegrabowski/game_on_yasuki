# Web app: HTTP and WebSocket API

The web app is a FastAPI server fronting the same `yasuki_core` engine the desktop client uses. The
server is authoritative: clients never mutate game state directly. They send intents over a WebSocket,
the server applies them through the engine, and broadcasts the resulting state. Card browsing, room
management, and configuration are plain REST. Live gameplay runs over the WebSocket protocol below.

## REST endpoints

### Cards

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/cards` | List/search cards (supports Scryfall-style syntax) |
| `GET` | `/api/cards/{card_id}` | Get card details with all print variations |
| `GET` | `/api/cards/random/{count}` | Get random cards |
| `POST` | `/api/cards/match-images` | Find the printing nearest each perceptual image hash, for importing a deck from a PDF sheet of card images |
| `POST` | `/api/cards/match-art` | Find the printing whose art window is nearest each art hash, for rebuilding an art swap found in an imported sheet |
| `GET` | `/api/sets` | List all card sets |
| `GET` | `/api/formats` | List game formats in chronological order |
| `GET` | `/api/decks` | List deck types (Dynasty, Fate) |
| `GET` | `/api/clans` | List all clans |
| `GET` | `/api/card-types` | List all card types |
| `GET` | `/api/search/parse` | Parse a search query into its predicate tree and problems |
| `GET` | `/api/search/records` | Search records of the given card ids, for evaluating a parsed query |

### Game rooms

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/rooms` | Create a new game room |
| `GET` | `/api/rooms` | List every room with its state and `open_seats`, each marked `you_host` for the rooms you host and `you_seated` where a seat is yours |
| `GET` | `/api/rooms/{room_id}` | Get room details |
| `DELETE` | `/api/rooms/{room_id}` | Delete a room and close its connections (current host only) |
| `GET` | `/api/rooms/{room_id}/players` | List players in a room |

### Other

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/` | API info and version |
| `GET` | `/health` | Liveness: the process is up |
| `GET` | `/ready` | Readiness: the card database answers, so a deploy can take traffic (503 until then) |
| `GET` | `/api/config` | Client configuration (image base URL) |
| `GET` | `/rules` | Redirects to the latest version of the current rulebook, `CURRENT_RULEBOOK` |
| `GET` | `/rules/all` | Index of the committed rulebooks, linked from the top of every rulebook page |
| `GET` | `/rules/{name}` | The latest version of a rulebook as one page, each section anchored by its source id (`#ii-2-1`) |
| `GET` | `/rules/{name}/{version}` | One committed version of a rulebook; a section another version numbers or words differently can be shown beside that version. The images the rulebook prints in its text, written `:favor:` in the committed YAML, are drawn from `/images/rulebook_icons/`. The YAML marks bold and italic with Markdown's `**` and `*`, and opens a list item with `- ` or its printed number, two spaces in per level of nesting |
| `GET` | `/rules/{name}/{version}/changes` | The sections that version added, removed, renumbered or reworded, with word diffs; 404 for the first version |
| `GET` | `/rules/{name}/{version}/edition-changes` | That version's chapter of changes from the previous edition, kept off the rulebook page; 404 for a book without one |

## WebSocket protocol

Connect to `WS /ws/{room_id}` for real-time game communication.

### Flow

1. Client creates a room via `POST /api/rooms` (receives `room_id`)
2. Client connects to `/ws/{room_id}`
3. Client sends a `JOIN` message with player name
4. Server responds with `HELLO` containing room info
5. Clients exchange `ACTION` messages
6. Server broadcasts `STATE` updates to all players

A player who disconnects or leaves their own seat after the deal keeps it, held for them alone until
a new game clears the table, and the table stands. A player watching while their seat is held takes
it back from the Players dialog. A joiner whose `JOIN` does not set `observe` takes the seat held
for them, or a free seat if the game is not yet dealt. Anyone else observes: their `HELLO` and
snapshots carry no `your_seat`, they receive the public view (no hand, no peek, every shown card),
they may chat, and every change they send to the table is refused. Seating belongs to the account,
so every tab an account opens takes the role it already has, and a socket joins once.

Every change in who is present broadcasts a `MEMBERS` roster, which names each member by an id
minted per room, and the page's Players dialog lists it for every member. A `MODERATE` names one of
those ids. Any member may `UNSEAT` themself and `SEAT` themself back into a seat held for them, and
the host and any admin may also `SEAT` and `UNSEAT` other members and `KICK` them, which releases
their seat, closes their connections with `4030` and bars them from returning. No one may kick an
admin, only an admin may unseat one, and the roster marks admins so that no page offers to mute one.
An admin who kicks the host becomes the host. Muting is the client's alone: each `CHAT` carries its
sender's member id, and a page hides the lines of the members its viewer has muted. Any other change
in who sits after the deal clears the table for a new game, and a new game releases every held seat,
so a lone player who starts one frees the seat held for their absent opponent. A page that drops and
reconnects rejoins in the role its member last had, so a player who left their seat comes back
watching. When the host's last connection closes, seated or observing, and the host has not returned
within `HOST_HANDOFF_S` seconds, the role passes to the seated player with the oldest open
connection. The server handles one message per room at a time, so a change that waits on the
database never interleaves with another. A connection that takes longer than `SEND_TIMEOUT_S` to
accept a message is dropped. When that message answered one the connection sent, the server also
closes it with `4408`. A room with no connection for `ROOM_TTL` is deleted, seats held in it
included. Each open connection re-checks its session every `SESSION_RECHECK_S` seconds, so a logout,
expiry, ban or account deletion ends its play with `4401` within that interval. A re-check the
accounts database cannot answer ends the connection the same way. The host alone may delete the
room, which closes every connection to it with `4410`.

### Client to server messages

**Join Room:**
```json
{
  "type": "JOIN",
  "room": "room-id",
  "join": {
    "name": "PlayerName",
    "observe": false
  }
}
```

**Send Action:**
```json
{
  "type": "ACTION",
  "room": "room-id",
  "action": {
    "kind": "PLAY_CARD",
    "card": "card-id"
  }
}
```

**Moderate (`SEAT` or `UNSEAT` of yourself, or any action by the host or an admin):**
```json
{
  "type": "MODERATE",
  "room": "room-id",
  "moderate": {
    "action": "KICK",
    "member": "m2"
  }
}
```

**Target (point cards on the battlefield or in a Province at another such card):**
```json
{
  "type": "TARGET",
  "room": "room-id",
  "target": {
    "sources": ["card-id-1", "card-id-2"],
    "target": "card-id-3"
  }
}
```

A target names at most 32 sources and changes nothing on the table. The server checks that every
card stands on the battlefield or in a Province, drops a source that is the target itself,
broadcasts the gesture and logs it.

**Count (a printed stat over selected battlefield cards):**
```json
{
  "type": "COUNT",
  "room": "room-id",
  "count": {
    "stat": "FORCE",
    "card_ids": ["card-id-1", "card-id-2"]
  }
}
```

`stat` is `FORCE` or `GOLD`. A count names at most 200 cards and changes nothing on the table. The
server ignores any id not on the battlefield, totals the printed stat per controlling seat and logs
the result.
Force counts each unit a selected card belongs to once, as it would contribute at battle resolution.
Gold counts the selected Holdings and Strongholds, a Stronghold with its seat's Sensei, each with
the Gold its counters add, such as a Wealth token's +1, and a bowed one adds nothing.
Face-down cards, whether selected or met in a counted unit, are left out and reported only as a
number.

The log entry is a `LOG` message whose `rows` the client draws as a tree under the headline: each
seat's total, then each unit or card that seat controls, then the cards a unit or a Stronghold is
made of, where the row for the unit's own Personality or the Stronghold's own Gold is labeled by
the stat. A row is `{"depth", "parts", "value", "counts"}`, and a row whose value does not count
toward the total, such as a bowed Personality's, keeps its printed value and is drawn struck through.
Other log lines carry no `rows`.

**Ping (keepalive):**
```json
{
  "type": "PING"
}
```

### Server to client messages

**Hello (on join):**
```json
{
  "type": "HELLO",
  "room": "room-id",
  "you": "PlayerName",
  "your_seat": "P1",
  "your_member": "m1",
  "players": ["Player1", "Player2"],
  "seq": 0
}
```

**Members (on every change in who is present):**
```json
{
  "type": "MEMBERS",
  "room": "room-id",
  "host": "m1",
  "open_seats": 0,
  "members": [
    {"id": "m1", "name": "Player1", "seated": true, "held": false, "admin": false},
    {"id": "m2", "name": "Player2", "seated": false, "held": true, "admin": false},
    {"id": "m3", "name": "Watcher", "seated": false, "held": false, "admin": true}
  ]
}
```

**Target (to every member, after a seated player's `TARGET`):**
```json
{
  "type": "TARGET",
  "room": "room-id",
  "seat": "P1",
  "sources": ["card-id-1", "card-id-2"],
  "target": "card-id-3"
}
```

Each client draws an arrow from every source to the target and fades it out after five seconds. The
arrow is vermilion for the seat at the near edge of that client's board (its own seat, or P1 for an
observer) and indigo for the far one.

**State Update:**
```json
{
  "type": "STATE",
  "room": "room-id",
  "seq": 1,
  "state": {
    "turn": 0,
    "phase": "setup",
    "player_states": {}
  }
}
```

**Error:**
```json
{
  "type": "ERROR",
  "room": "room-id",
  "message": "Error description"
}
```

### Close codes

| Code | Meaning |
|------|---------|
| `1009` | Message too large (>4 KB) |
| `4003` | Room full: no seat for the joiner and no room for another observer |
| `4004` | Room not found |
| `4029` | Too many connections from this IP |
| `4030` | Removed by the host |
| `4401` | Not signed in, or the session the socket was opened with has ended |
| `4408` | The connection stopped reading and fell behind the room |
| `4410` | The host closed the room |

### Action kinds

| Kind | Fields | Description |
|------|--------|-------------|
| `PLAY_CARD` | `card` | Play a card by ID |
| `DRAW` | -- | Draw a card |
| `PASS` | -- | Pass (advances turn) |
| `SHUFFLE` | `deck_type` | Shuffle a deck (`dynasty` or `fate`) |

Message schemas are defined in `src/yasuki_web/schemas.py`.
