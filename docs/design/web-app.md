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
| `GET` | `/api/sets` | List all card sets |
| `GET` | `/api/formats` | List game formats in chronological order |
| `GET` | `/api/decks` | List deck types (Dynasty, Fate) |
| `GET` | `/api/clans` | List all clans |
| `GET` | `/api/card-types` | List all card types |

### Game rooms

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/rooms` | Create a new game room |
| `GET` | `/api/rooms` | List available (waiting, not full) rooms |
| `GET` | `/api/rooms/{room_id}` | Get room details |
| `DELETE` | `/api/rooms/{room_id}?token=...` | Delete a room (requires delete token) |
| `GET` | `/api/rooms/{room_id}/players` | List players in a room |

### Other

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/` | API info and version |
| `GET` | `/health` | Health check |
| `GET` | `/api/config` | Client configuration (image base URL) |

## WebSocket protocol

Connect to `WS /ws/{room_id}` for real-time game communication.

### Flow

1. Client creates a room via `POST /api/rooms` (receives `room_id` and `delete_token`)
2. Client connects to `/ws/{room_id}`
3. Client sends a `JOIN` message with player name
4. Server responds with `HELLO` containing room info
5. Clients exchange `ACTION` messages
6. Server broadcasts `STATE` updates to all players

A joiner takes the seat held for them, or a free seat if the game is not yet dealt. Anyone else
observes: their `HELLO` and snapshots carry no `your_seat`, they receive the public view (no hand, no
peek, every shown card), they may chat, and every change they send to the table is refused.

### Client to server messages

**Join Room:**
```json
{
  "type": "JOIN",
  "room": "room-id",
  "join": {
    "name": "PlayerName"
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
  "players": ["Player1", "Player2"],
  "seq": 0
}
```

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

### Action kinds

| Kind | Fields | Description |
|------|--------|-------------|
| `PLAY_CARD` | `card` | Play a card by ID |
| `DRAW` | -- | Draw a card |
| `PASS` | -- | Pass (advances turn) |
| `SHUFFLE` | `deck_type` | Shuffle a deck (`dynasty` or `fate`) |

Message schemas are defined in `src/yasuki_web/schemas.py`.
