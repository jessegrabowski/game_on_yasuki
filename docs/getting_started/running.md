# Running the game

Complete [Setup](setup.md) first. These commands assume an installed Pixi environment
and a created, seeded database.

## Desktop client (Tkinter)

```bash
pixi run play
```

With debug logging:

```bash
pixi run python play.py --debug
```

Or as a Python module:

```bash
pixi run python -m yasuki_gui
```

A game is played under the Three Dynasties ruleset unless another is chosen. App > Preferences has a
Ruleset drop-down, and choosing another ruleset there deals a new game of the same decks under it.
The choice lasts until the client is closed.

## API server

```bash
pixi run api
```

This starts the FastAPI server on `http://localhost:8000` (override the port with the
`PORT` environment variable).

- Interactive docs: `http://localhost:8000/docs`
- Deck builder: `http://localhost:8000/deck_builder`
- Health check: `http://localhost:8000/health`

## Configuration

The desktop client reads optional settings from a `config.yaml` at the repository root. It
does not exist by default. Copy the template to create one:

```bash
cp config.yaml.example config.yaml
```

### Database connection

The application checks these sources in order:

1. `YASUKI_DATABASE_URL` environment variable
2. `database.dsn` in `config.yaml` (GUI only)
3. `DATABASE_URL` environment variable (PaaS convention)
4. Default: `postgresql://localhost/yasuki`

### Card images

Set images are loaded from `YASUKI_SETS_DIR` (default: `./sets/`). The game
falls back to generic card-type images when set images aren't available.

### GUI hotkeys

Hotkeys can be customized in `config.yaml`:

```yaml
gui:
  hotkeys:
    bow: b
    flip: f
    dishonor: d
    fill: l
    destroy: c
    draw: r
    shuffle: s
    inspect: i
    view: v
```

### Debug logging

Debug output includes database queries, GUI events, card loading, and full
exception tracebacks, and the client opens in debug mode: the window title says so, `Ctrl+T`
switches the seat being played, and a Debug menu puts Gold or any card from the database on the
table. `YASUKI_DEBUG=1` in the environment does the same for the client alone:

```bash
pixi run python play.py --debug
```
