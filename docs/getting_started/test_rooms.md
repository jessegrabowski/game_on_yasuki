# Test rooms

Checking a change to the play page by hand usually needs a room in a particular state: a second
player sending chat, an opponent who has loaded a deck and readied so the table deals, piles with
cards in them, or a seat for you to watch from. This page shows how to set that up against a local
server from a script, playing as many accounts as the test needs.

Everything here goes through the same HTTP and WebSocket surface the browser uses, described in
{doc}`../design/web-app`. Nothing reaches into the server's memory, so a room built this way behaves
exactly like one built by clicking.

## The test-room command

`pixi run test-room` covers the common cases against a server on `http://127.0.0.1:8000` (pass
`--server` for another):

```bash
pixi run test-room create --discards 4          # a dealt crab-against-crane room to watch
pixi run test-room opponent <room_id>           # take the free seat, load a deck, ready
pixi run test-room chat <room_id> "hi" "gg"     # say lines as an observer
pixi run test-room delete <room_id>             # delete a room `create` made
```

`create` signs in `test_p1` and `test_p2`, deals them two sample decks, optionally moves cards from
the top of each deck into its discard pile, and leaves both seats held, so any other account that
opens the room watches it. `opponent` takes the open seat in a room you have already joined in the
browser, loads a sample deck and readies, then waits until you ready and the table deals. `chat`
joins with `observe`, so it never takes a seat. `opponent` and `chat` take `--as <name>` to pick
the dev account, and `delete` takes it to name a host other than `test_p1`.

The sample decks are `SAMPLE_DECKS` in `src/yasuki_web/dev_room.py`: decks of 31 cards, far below
a legal size, whose every entry resolves to a card, which a database test checks. The rest of this
page is what the command does underneath, for a setup it does not cover. Its functions (`sign_in`,
`join`, the `Player` methods) are the building blocks for a script of your own.

## Signing in as several people

Play requires an account. On a local server the dev login mints one without Google:

```
GET /auth/dev-login?as=kenji
```

It answers with a redirect to `/play` and sets the `yasuki_session` cookie. Each distinct `as`
value is a distinct account, already approved, whose display name is the value title-cased
(`kenji` plays as "Kenji"). Leaving `as` out signs in "Dev Player", which is the account a browser
gets from the same link, so give a scripted player its own name or it will share your seat.

The route answers 404 unless the server was started with `YASUKI_DEV_LOGIN` set, and it is never
available when `ENVIRONMENT` is `production`. It writes to the accounts database, so that database
has to be running.

## Two ways to act as a player

A script can drive a real browser or speak the protocol directly.

**A headless browser** (Playwright, already a dev dependency) loads `/auth/dev-login?as=...`, then
`/play`, and clicks and types as a person would. Use it when the thing under test is what the page
does with its own input, such as typing into `#chatInput`. Clicking a room in the lobby list joins
it the way the page does, which takes a free seat if there is one.

**A raw WebSocket** connects to `/ws/{room_id}` with the session cookie in a `Cookie` header and
sends the JSON frames below. Use it to set up state: create rooms, load decks, ready, and move
cards, without a page in between. A connection that sends no `Origin` header is accepted, so a
script needs no browser headers.

The end-to-end suite combines the two: its browsers wrap the page's socket so a test can send frames
on it directly (`tests/e2e/conftest.py`).

## Building a room

Create the room over HTTP as the account that should host it:

```
POST /api/rooms        {"room_name": "Observer test"}
```

The reply carries `room_id`. Then each scripted player connects and joins:

```json
{"type": "JOIN", "room": "<room_id>", "join": {"name": "ignored", "observe": false}}
```

The name in the frame is ignored, because the server takes it from the account. A join without
`observe` takes a free seat, so two scripted players become P1 and P2 in the order they join. With
`observe` set, the account watches instead: it gets the public view, may chat, and has every change
to the table refused.

The server answers with `HELLO`, `MEMBERS` and `SNAPSHOT` frames, among others. A snapshot frame
nests the view under a `snapshot` key, and that inner object carries `seq`, `your_seat`, `dealt`,
`seats` and `zones`.

### Dealing

Each seated player loads a deck and readies:

```json
{"type": "LOAD_DECK", "room": "<room_id>", "load_deck": {"yaml": "<deck YAML>"}}
{"type": "READY", "room": "<room_id>", "ready": {"ready": true, "seq": 12}}
```

The deck YAML is the deck builder's export: a `name` and lists under `Pre-Game`, `Dynasty` and
`Fate`, each entry a card name with an optional count (`3x Hida Kisada`). A name that matches no
card is left out of the deal and reported to that player.

The table deals once every connected seated player is ready. Three rules decide whether it does:

- `seq` is the snapshot the player acted from. A ready sent from a snapshot older than the last
  change in who is seated is recorded but deals nothing. Any snapshot received after the last
  player joined is recent enough.
- Before the deal, a player whose last connection closes loses their seat. A scripted opponent has
  to stay connected until the table is dealt, or the remaining player's ready deals a one-seat
  table for themselves alone.
- After the deal, a disconnected player's seat is held for that account, and the table stands.
  The script can exit, and the opponent shows as away.

### Changing the table

Card moves and the other board changes are `INTENT` frames whose `intent` names an `op` from
`IntentOp` in `src/yasuki_core/engine/intents.py`, with that intent's fields. Moving the top card of
a deck into its owner's discard pile, for example:

```json
{
  "type": "INTENT",
  "room": "<room_id>",
  "intent": {
    "op": "MOVE_DECK_TOP",
    "deck": {"owner": "P1", "side": "FATE"},
    "to": {"kind": "zone", "zone": {"owner": "P1", "role": "fate_discard", "idx": null}}
  }
}
```

The intent builders at the top of `src/yasuki_web/static/site/board.js` produce exactly these
shapes, and are the quickest place to read one off. A frame that fails the message schema, such as
one naming an unknown `op`, closes the connection with code 1003. An intent that parses but that
the server refuses, for a malformed target or a card the player does not control, comes back to its
sender as an `ERROR` frame with the table unchanged, so a script that raises on `ERROR` finds a
wrong shape at once.

A chat line is `{"type": "CHAT", "room": "<room_id>", "chat": {"text": "..."}}`. Observers may send
it too.

## Recipes by hand

**A room to watch** is what `create` does: create a room as one scripted account, join two scripted
players, load a deck for each, ready both, and send the intents that put the table in the state you
want. Close the sockets once it is dealt, since the seats are held.

**An opponent for you** is what `opponent` does: sign in as a second account, join (taking P2), load
a deck and ready, then wait on the socket until a snapshot reports `dealt`. The opponent can only
move its own cards, so cards it never moves stay as dealt unless the script keeps the connection and
sends intents for it.

**Chat from someone else** is what `chat` does, through `CHAT` frames. To test what the page does
with the chat it types itself, type into `#chatInput` through a headless browser instead.

A script waits on frames the server sends, so waiting for a snapshot after a step that changed
nothing waits forever. Joining a dealt table as an observer is such a step: its one snapshot
arrives with the join, which `join` reads and keeps as `Player.view`.

## Limits worth knowing

- Each connection may send a burst of 60 messages, refilled at 30 a second
  (`WS_MSG_BURST`, `WS_MSG_REFILL_PER_SEC`). Going over closes the connection with code 1008.
- A room with no open connection for `ROOM_TTL` (two hours) is deleted, held seats included.
- Only the room's current host may delete it, with `DELETE /api/rooms/{room_id}` and the host's
  cookie. Clean up rooms a script made by deleting them as the account that created them.
- One account holds at most one seat, and every tab or socket it opens takes the role it already
  has. Playing both sides takes two accounts.
