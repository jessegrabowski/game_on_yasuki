---
name: test-rooms
description: >
  Use this to put a local play room into a state someone wants to look at: a second player sending
  chat, an opponent who has loaded a deck and readied so the table deals, cards in the piles, or a
  dealt table to watch as an observer. Fires on "make a room with two players", "send some chat into
  my room", "be my opponent", "load a deck for the other seat", "put cards in the discard", "I want
  to observe a game", and on any scripted setup against a running server's /auth/dev-login,
  /api/rooms or /ws/{room_id}. Read it before scripting one, because a seat is freed when its last
  connection closes before the deal, so an opponent script that exits early leaves a one-seat table,
  and because the dev login's default identity is the one a browser gets, so an unnamed script takes
  the user's own seat. The protocol itself is the play-server skill.
---

# Test rooms

## Where it lives

- `src/yasuki_web/dev_room.py`: `pixi run test-room`, its sample decks, and the client functions
  it is built from
- `src/yasuki_web/auth.py`: `/auth/dev-login`, which mints a session per `?as=` name
- `src/yasuki_web/rooms.py`: `POST /api/rooms` and `DELETE /api/rooms/{room_id}`
- `src/yasuki_web/websocket.py`: the frames a scripted player sends, the seat lifecycle, the rate
  limit and `ROOM_TTL`
- `src/yasuki_core/engine/intents.py`: `IntentOp` and the fields of each intent
- `src/yasuki_web/static/site/board.js`: the intent builders the page uses, the quickest place to
  read an intent's wire shape
- `tests/e2e/conftest.py`: the end-to-end suite's version of the same setup, through Playwright

## What it does

Reach for `pixi run test-room` first: `create` builds a dealt room to watch, `opponent` takes the
free seat in the user's room and readies, `chat` talks as an observer, and `delete` cleans up. For
anything else, script against the functions in `dev_room.py`.

A scripted player is a dev-login account speaking the same HTTP and WebSocket surface the browser
does, so a room built from a script is indistinguishable from one built by clicking. A raw socket is
the tool for setting up state. A headless browser is the tool when the thing under test is what the
page does with its own input.

Ask which room the user is in before joining one, and give every scripted account a name of its own.
Joining through the lobby list or with a plain `JOIN` takes an open seat, which in the user's room is
the seat their opponent would have had. Join with `observe` when the account only needs to chat.

Delete the rooms a script created, as the account that created them, once the user is done with
them.

## How it fits

`docs/getting_started/test_rooms.md` is the procedure: signing in, the frames in order, what decides
whether the table deals, and the recipes. `docs/design/web-app.md` is the protocol reference. What
the server does with each frame is the `play-server` skill.
