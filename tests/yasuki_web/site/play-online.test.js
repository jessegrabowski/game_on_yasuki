import { describe, it, beforeEach, afterEach, mock } from 'node:test';
import assert from 'node:assert/strict';

import { resetDOM } from '../deck_builder/dom-shim.js';
import { makeRoom } from './fixtures.js';

class FakeWebSocket {
  static OPEN = 1;
  static instances = [];
  constructor(url) {
    this.url = url;
    this.readyState = 0;
    this.sent = [];
    this._listeners = {};
    FakeWebSocket.instances.push(this);
  }
  addEventListener(type, fn) {
    (this._listeners[type] ||= []).push(fn);
  }
  send(data) {
    this.sent.push(JSON.parse(data));
  }
  close() {
    this.readyState = 3;
  }
  _emit(type, event) {
    (this._listeners[type] || []).forEach((fn) => fn(event));
  }
  accept() {
    this.readyState = FakeWebSocket.OPEN;
    this._emit('open', {});
  }
  deliver(message) {
    this._emit('message', { data: JSON.stringify(message) });
  }
}

class FakeResizeObserver {
  static instances = [];
  constructor(callback) {
    this.callback = callback;
    FakeResizeObserver.instances.push(this);
  }
  observe(target) {
    this.target = target;
  }
}

globalThis.fetch = mock.fn();
globalThis.WebSocket = FakeWebSocket;
globalThis.ResizeObserver = FakeResizeObserver;
globalThis.location = { protocol: 'http:', host: 'testserver' };
globalThis.innerHeight = 1200;

import {
  listRooms,
  createRoom,
  deleteRoom,
} from '../../../src/yasuki_web/static/site/rooms-api.js';
import {
  renderRooms,
  renderPlayers,
  appendChatMessage,
  appendLogMessage,
  chatFrame,
  loadDeckFrame,
  readyFrame,
  resetFrame,
  seatControlState,
  initSeparator,
  pileSearchProps,
  init,
} from '../../../src/yasuki_web/static/site/play-online.js';
import { RECONNECT_DELAY_MS } from '../../../src/yasuki_web/static/site/ws-client.js';

function mockJSON(body) {
  fetch.mock.mockImplementation(() =>
    Promise.resolve({ ok: true, json: () => Promise.resolve(body) }),
  );
}

const ok = (body) => Promise.resolve({ ok: true, json: () => Promise.resolve(body) });

beforeEach(() => {
  resetDOM();
  fetch.mock.resetCalls();
  fetch.mock.restore();
  FakeWebSocket.instances = [];
  FakeResizeObserver.instances = [];
});

describe('rooms-api', () => {
  it('lists rooms with a plain GET', async () => {
    mockJSON({ rooms: [makeRoom()], count: 1, total_rooms: 1 });
    const result = await listRooms();
    assert.equal(result.count, 1);
    const [url, options] = fetch.mock.calls[0].arguments;
    assert.equal(url, '/api/rooms');
    assert.equal(options?.method ?? 'GET', 'GET');
  });

  it('rejects when the server responds non-ok', async () => {
    fetch.mock.mockImplementation(() =>
      Promise.resolve({ ok: false, status: 401, statusText: 'Unauthorized' }),
    );
    await assert.rejects(() => listRooms(), { message: '401 Unauthorized' });
  });

  it('creates a room with the documented POST body', async () => {
    mockJSON({ room_id: 'r1', room: makeRoom({ id: 'r1' }), websocket_url: '/ws/r1' });
    await createRoom({ name: 'Crab Table', maxPlayers: 2 });
    const [url, options] = fetch.mock.calls[0].arguments;
    assert.equal(url, '/api/rooms');
    assert.equal(options.method, 'POST');
    assert.deepEqual(JSON.parse(options.body), { max_players: 2, room_name: 'Crab Table' });
  });

  it('omits room_name when no name is given', async () => {
    mockJSON({ room_id: 'r1', room: makeRoom(), websocket_url: '/ws/r1' });
    await createRoom();
    const { body } = fetch.mock.calls[0].arguments[1];
    assert.deepEqual(JSON.parse(body), { max_players: 2 });
  });

  it('deletes a room with a plain DELETE, authorized by the session cookie', async () => {
    mockJSON({ message: 'gone', room_id: 'r1' });
    await deleteRoom('r1');
    const [url, options] = fetch.mock.calls[0].arguments;
    assert.equal(url, '/api/rooms/r1');
    assert.deepEqual(options, { method: 'DELETE' });
  });
});

describe('renderRooms', () => {
  it('renders a row from the real room shape with a join control', () => {
    const list = document.getElementById('roomList');
    renderRooms(list, [makeRoom({ id: 'abc', name: 'Crab Table', players: ['Ada'] })]);
    assert.match(list.innerHTML, /Crab Table/);
    assert.match(list.innerHTML, /1\/2/);
    assert.match(list.innerHTML, /data-room-id="abc"/);
  });

  it('offers Observe on every room and Join where a seat is open or held for you', () => {
    const list = document.getElementById('roomList');
    renderRooms(list, [
      makeRoom({ id: 'open' }),
      makeRoom({ id: 'dealt', state: 'playing' }),
      makeRoom({ id: 'full', players: ['Ada', 'Kenji'], open_seats: 0 }),
      makeRoom({ id: 'wide', max_players: 4, players: ['Ada', 'Kenji'], open_seats: 0 }),
      makeRoom({ id: 'mine', state: 'playing', you_seated: true }),
    ]);
    const joinable = [...list.innerHTML.matchAll(/data-room-id="(\w+)"( disabled)?/g)]
      .filter((match) => !match[2])
      .map((match) => match[1]);
    assert.deepEqual(joinable, ['open', 'mine']);
    assert.equal(list.innerHTML.match(/data-observe-id=/g).length, 5);
  });

  it('shows a Close control only for rooms you host', () => {
    const list = document.getElementById('roomList');
    renderRooms(list, [makeRoom({ id: 'mine', you_host: true })]);
    assert.match(list.innerHTML, /data-close-id="mine"/);
  });

  it('omits Close for rooms you do not host', () => {
    const list = document.getElementById('roomList');
    renderRooms(list, [makeRoom({ id: 'theirs' })]);
    assert.doesNotMatch(list.innerHTML, /close-id/);
  });

  it('escapes room-supplied text', () => {
    const list = document.getElementById('roomList');
    renderRooms(list, [makeRoom({ name: '<script>x</script>' })]);
    assert.doesNotMatch(list.innerHTML, /<script>/);
  });

  it('shows an empty state when there are no rooms', () => {
    const list = document.getElementById('roomList');
    renderRooms(list, []);
    assert.match(list.innerHTML, /No rooms yet/);
  });

  it('reports occupancy as players over capacity', () => {
    const list = document.getElementById('roomList');
    renderRooms(list, [makeRoom({ max_players: 4, players: ['Ada', 'Kenji'] })]);
    assert.match(list.innerHTML, /2\/4/);
  });
});

describe('renderPlayers', () => {
  it('lists each player with a leading avatar and marks the local one', () => {
    const list = document.getElementById('playerList');
    renderPlayers(list, ['Ada', 'Kenji'], 'Ada', '/images');
    assert.deepEqual(
      list.children.map((li) => li.children[1].textContent),
      ['Ada', 'Kenji'],
    );
    assert.equal(list.children[0].children[0].className, 'roster-avatar');
    // The local player gets a (you) marker as a trailing sibling; the other does not.
    assert.equal(list.children[0].children[2].textContent, '(you)');
    assert.equal(list.children[1].children.length, 2);
  });

  it('marks a ready player after their name', () => {
    const list = document.getElementById('playerList');
    renderPlayers(list, [{ name: 'Ada', ready: true }, { name: 'Kenji', ready: false }], null, '/images');
    assert.equal(list.children[0].children[2].textContent, 'ready');
    assert.equal(list.children[1].children.length, 2);
  });

  it('renders a name as text, never markup', () => {
    const list = document.getElementById('playerList');
    renderPlayers(list, ['<script>x</script>'], null, '/images');
    const name = list.children[0].children[1];
    assert.equal(name.textContent, '<script>x</script>');
    assert.equal(name.children.length, 0);
  });
});

describe('appendChatMessage', () => {
  it('appends a line with the sender wrapped and the text shown', () => {
    const log = document.getElementById('chatLog');
    appendChatMessage(log, 'Ada', 'hello');
    assert.match(log.innerHTML, /class="chat-sender">Ada</);
    assert.match(log.innerHTML, /hello/);
  });

  it('escapes markup in the sender and text', () => {
    const log = document.getElementById('chatLog');
    appendChatMessage(log, '<b>x</b>', '<script>y</script>');
    assert.doesNotMatch(log.innerHTML, /<script>/);
    assert.doesNotMatch(log.innerHTML, /<b>/);
  });

  it('renders the parts of a ruling as prose and links opened in a new tab, all escaped', () => {
    const log = document.getElementById('chatLog');
    appendChatMessage(log, 'Judge', 'ignored', [
      { text: 'According to ' },
      { text: 'XI.3.2.1.2', url: 'https://example.com/rules/x/1#xi-3-2-1-2' },
      { text: ', <b>yes</b>.' },
    ]);
    assert.match(
      log.innerHTML,
      /<\/span> According to <a class="chat-link" href="https:\/\/example\.com\/rules\/x\/1#xi-3-2-1-2" target="_blank" rel="noopener">XI\.3\.2\.1\.2<\/a>, &lt;b&gt;yes&lt;\/b&gt;\.<\/li>$/,
    );
    assert.doesNotMatch(log.innerHTML, /ignored/);
  });
});

describe('appendLogMessage', () => {
  it('renders prose as text and a card segment as a link', () => {
    const log = document.getElementById('actionLog');
    appendLogMessage(log, [{ text: 'Ada bowed ' }, { card_id: 'c1', name: 'Hida Kisada' }]);

    const segments = log.children[0].children;
    assert.equal(segments[0].textContent, 'Ada bowed ');
    assert.equal(segments[1].className, 'log-card-link');
    assert.equal(segments[1].dataset.cardId, 'c1');
    assert.equal(segments[1].textContent, 'Hida Kisada');
  });

  it('draws count rows as an indented tree, striking a row that does not count', () => {
    const log = document.getElementById('actionLog');
    appendLogMessage(log, [{ text: 'Ada counts printed Force' }], [
      { depth: 0, parts: [{ text: 'Ada' }], value: 5, counts: true },
      { depth: 1, parts: [{ card_id: 'c1', name: 'Hida Kisada' }], value: 3, counts: false },
    ]);

    const [total, unit] = log.children[0].children[1].children;
    assert.equal(total.className, 'log-tree-row is-total');
    assert.equal(unit.className, 'log-tree-row is-struck');
    assert.equal(unit.style.getPropertyValue('--depth'), '1');
    const [label, value] = unit.children;
    assert.equal(label.children[0].dataset.cardId, 'c1');
    assert.equal(value.textContent, '3');
  });

  it('renders an unknown card ("a card") as plain text, not a link', () => {
    const log = document.getElementById('actionLog');
    appendLogMessage(log, [{ text: 'Ada drew a card' }]);
    assert.equal(log.children[0].children[0].className, '');
  });
});

describe('chatFrame', () => {
  it('builds a CHAT client message for the room', () => {
    assert.deepEqual(chatFrame('r1', 'hi'), { type: 'CHAT', room: 'r1', chat: { text: 'hi' } });
  });
});

describe('setup frames', () => {
  it('wraps deck YAML in a LOAD_DECK frame', () => {
    assert.deepEqual(loadDeckFrame('r1', 'name: D'), {
      type: 'LOAD_DECK',
      room: 'r1',
      load_deck: { yaml: 'name: D' },
    });
  });

  it('carries a filename label when one is given', () => {
    assert.deepEqual(loadDeckFrame('r1', 'name: D', 'Crab Rush'), {
      type: 'LOAD_DECK',
      room: 'r1',
      load_deck: { yaml: 'name: D', filename: 'Crab Rush' },
    });
  });

  it('omits filename when it is falsy', () => {
    assert.deepEqual(loadDeckFrame('r1', 'name: D', null).load_deck, { yaml: 'name: D' });
  });

  it('builds a READY frame carrying the snapshot seq it was sent from', () => {
    assert.deepEqual(readyFrame('r1', false, 7), {
      type: 'READY',
      room: 'r1',
      ready: { ready: false, seq: 7 },
    });
  });

  it('builds a parameterless RESET frame', () => {
    assert.deepEqual(resetFrame('r1'), { type: 'RESET', room: 'r1' });
  });
});

describe('seatControlState', () => {
  const seat = (name, overrides = {}) => ({ name, ready: false, connected: true, ...overrides });
  const pregame = (mine, opponent = null) => ({
    your_seat: 'P1',
    dealt: false,
    seats: { P1: seat('Ada', mine), P2: opponent ? seat('Kenji', opponent) : { connected: false } },
  });

  it('asks for a deck before readying is possible', () => {
    const state = seatControlState(pregame({ deck: null }, {}));
    assert.equal(state.deckLabel, 'Choose deck');
    assert.equal(state.readyDisabled, true);
  });

  it('offers Start solo to a lone player and Ready once an opponent sits', () => {
    assert.equal(seatControlState(pregame({ deck: 'Crab' })).readyLabel, 'Start solo');
    const state = seatControlState(pregame({ deck: 'Crab' }, {}));
    assert.deepEqual([state.deckLabel, state.readyLabel, state.readySends], ['Deck: Crab', 'Ready', true]);
  });

  it('waits on an opponent once ready, and a click then stands down', () => {
    const state = seatControlState(pregame({ deck: 'Crab', ready: true }, {}));
    assert.deepEqual([state.readyLabel, state.readySends], ['Waiting for Kenji', false]);
  });

  it('lets a ready player whose opponent left start solo', () => {
    const state = seatControlState(pregame({ deck: 'Crab', ready: true }));
    assert.deepEqual([state.readyLabel, state.readySends], ['Start solo', true]);
  });

  it('follows the new-game vote once the table is dealt', () => {
    const dealt = (mine, opponent) => ({ ...pregame(mine, opponent), dealt: true });
    assert.equal(seatControlState(dealt({}, {})).newGameLabel, 'New game');
    assert.equal(seatControlState(dealt({}, { wants_new_game: true })).newGameLabel, 'Agree to new game');
    const voted = seatControlState(dealt({ wants_new_game: true }, {}));
    assert.deepEqual([voted.newGameLabel, voted.newGameDisabled], ['Waiting for Kenji', true]);
  });
});

describe('pileSearchProps', () => {
  const snapshot = {
    your_seat: 'P1',
    zones: {
      'P1:fate_discard': [{ id: 'a' }, { id: 'b' }, { id: 'c' }],
      'P2:dynasty_discard': [{ id: 'x' }],
    },
  };

  it('lists own fate discard top-first and allows pulling', () => {
    const props = pileSearchProps(snapshot, 'P1', 'fate_discard');
    assert.deepEqual(props.deck, { owner: 'P1', side: 'FATE' });
    assert.deepEqual(
      props.cards.map((card) => card.id),
      ['c', 'b', 'a'], // bottom-first snapshot reversed to most-recent-first
    );
    assert.equal(props.canPull, true);
  });

  it('derives the dynasty side and forbids pulling from the opponent pile', () => {
    const props = pileSearchProps(snapshot, 'P2', 'dynasty_discard');
    assert.equal(props.deck.side, 'DYNASTY');
    assert.equal(props.canPull, false);
  });

  it('forbids an observer, who holds no seat, from pulling from either pile', () => {
    const observing = { ...snapshot, your_seat: null };
    assert.equal(pileSearchProps(observing, 'P1', 'fate_discard').canPull, false);
    assert.equal(pileSearchProps(observing, 'P2', 'dynasty_discard').canPull, false);
  });

  it('opens a banish pile as its own kind', () => {
    assert.equal(pileSearchProps(snapshot, 'P1', 'fate_banish').kind, 'banish');
    assert.equal(pileSearchProps(snapshot, 'P1', 'fate_discard').kind, 'discard');
  });

  it('yields an empty list for a missing snapshot or pile', () => {
    assert.deepEqual(pileSearchProps(null, 'P1', 'fate_discard').cards, []);
    assert.deepEqual(pileSearchProps(snapshot, 'P1', 'dynasty_discard').cards, []);
  });
});

describe('initSeparator', () => {
  function wire() {
    const handle = document.getElementById('separator');
    const dragged = [];
    initSeparator(handle, {
      onPointer: (e) => dragged.push(e.clientX),
      onKey: (e) => e.key === 'ArrowLeft',
    });
    return { handle, dragged };
  }

  it('forwards pointer moves only while a drag is in progress', () => {
    const { handle, dragged } = wire();
    handle._emit('pointermove', { clientX: 1 });
    assert.deepEqual(dragged, [], 'no drag yet');

    handle._emit('pointerdown', { pointerId: 1 });
    handle._emit('pointermove', { clientX: 2 });
    handle._emit('pointerup', {});
    handle._emit('pointermove', { clientX: 3 });
    assert.deepEqual(dragged, [2], 'only the move between down and up');
  });

  it('stops dragging on pointercancel', () => {
    const { handle, dragged } = wire();
    handle._emit('pointerdown', { pointerId: 1 });
    handle._emit('pointercancel', {});
    handle._emit('pointermove', { clientX: 9 });
    assert.deepEqual(dragged, []);
  });

  it('suppresses the default only for keys onKey claims', () => {
    const { handle } = wire();
    let prevented = 0;
    const press = (key) => handle._emit('keydown', { key, preventDefault: () => (prevented += 1) });
    press('ArrowLeft');
    press('ArrowRight');
    assert.equal(prevented, 1);
  });
});

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

function installRouter(overrides = {}) {
  const routes = {
    'GET /api/config': () => ok({ image_base_url: '/images' }),
    'GET /api/me': () => ok({ user: { display_name: 'Ada' } }),
    'GET /api/rooms': () => ok({ rooms: [makeRoom({ id: 'r1', name: 'Crab Table' })] }),
    'POST /api/rooms': () => ok({ room_id: 'r2', websocket_url: '/ws/r2' }),
    ...overrides,
  };
  fetch.mock.mockImplementation((url, options) =>
    (routes[`${options?.method ?? 'GET'} ${url}`] || (() => ok({})))(),
  );
}

async function joinedRoom(overrides = {}) {
  installRouter(overrides);
  init();
  await flush();
  document.getElementById('roomList')._emit('click', { target: { dataset: { roomId: 'r1' } } });
  const ws = FakeWebSocket.instances.at(-1);
  ws.accept();
  ws.deliver({ type: 'HELLO', room: 'r1', your_seat: 'P1', players: ['Ada'] });
  return ws;
}

function fakeStorage(entries = {}) {
  const map = new Map(Object.entries(entries));
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
  };
}

const logText = () =>
  [...document.getElementById('actionLog').children]
    .map((li) => [...li.children].map((span) => span.textContent).join(''))
    .join('\n');

describe('init (room client wiring)', () => {
  it('loads and renders the open rooms on start', async () => {
    installRouter();
    init();
    await flush();
    assert.match(document.getElementById('roomList').innerHTML, /Crab Table/);
  });

  it('joins a room from the list and connects a WebSocket', async () => {
    const ws = await joinedRoom();
    assert.equal(ws.url, 'ws://testserver/ws/r1');
    assert.equal(document.getElementById('roomView').hidden, false);
    assert.match(document.getElementById('playerList').textContent, /Ada/);
  });

  it('colors a TARGET arrow by whether its seat sits at the near edge of this board', async () => {
    globalThis.requestAnimationFrame = () => 0;
    const ws = await joinedRoom();
    // Each arrow schedules its own fade, which a real timer would hold the test run open for.
    mock.timers.enable({ apis: ['setTimeout'] });
    try {
      const stage = document.getElementById('boardStage');
      const arrowClasses = () =>
        stage.children
          .find((child) => child.getAttribute('class') === 'target-arrows')
          .children.map((group) => group.getAttribute('class'));

      // No seat yet, as an observer: the board is drawn from P1's side.
      ws.deliver({ type: 'TARGET', room: 'r1', seat: 'P1', sources: ['a'], target: 'b' });
      stage.dataset.viewerSeat = 'P2';
      ws.deliver({ type: 'TARGET', room: 'r1', seat: 'P1', sources: ['a'], target: 'b' });

      assert.deepEqual(arrowClasses(), ['target-arrow near', 'target-arrow far']);
    } finally {
      mock.timers.reset();
      delete globalThis.requestAnimationFrame;
    }
  });

  it('routes inbound SNAPSHOT, CHAT, and LOG frames to the panes', async () => {
    const ws = await joinedRoom();
    ws.deliver({
      type: 'SNAPSHOT',
      room: 'r1',
      snapshot: {
        seats: {
          P1: { name: 'Ada', honor: 0, ready: false, connected: true },
          P2: { name: 'Kenji', honor: 0, ready: false, connected: true },
        },
        battlefield: [{ id: 'c1', name: 'X', img: 'a.jpg', x: 1, y: 2, face_up: true, hidden: false }],
      },
    });
    ws.deliver({ type: 'CHAT', from: 'Ada', text: 'hello there' });
    ws.deliver({ type: 'LOG', room: 'r1', parts: [{ text: 'Kenji joined' }] });

    assert.match(document.getElementById('playerList').textContent, /Kenji/);
    assert.equal(document.getElementById('battlefield').children.length, 1);
    assert.match(document.getElementById('chatLog').innerHTML, /hello there/);
    ws.deliver({ type: 'JUDGING', room: 'r1', working: true, model: 'Claude Sonnet 5.5' });
    assert.equal(document.getElementById('judgeStatus').hidden, false);
    assert.equal(
      document.getElementById('judgeStatus').textContent,
      'Waiting for response from Claude Sonnet 5.5...',
    );
    ws.deliver({ type: 'JUDGING', room: 'r1', working: false });
    assert.equal(document.getElementById('judgeStatus').hidden, true);
    const lastLog = document.getElementById('actionLog').children.at(-1);
    assert.equal(lastLog.children[0].textContent, 'Kenji joined');
  });

  it('renders the seated view — hand and board — from a SNAPSHOT for your seat', async () => {
    const ws = await joinedRoom();
    ws.deliver({
      type: 'SNAPSHOT',
      room: 'r1',
      snapshot: {
        your_seat: 'P1',
        seats: {
          P1: { name: 'Ada', honor: 0, ready: false, connected: true },
          P2: { name: 'Kenji', honor: 0, ready: false, connected: true },
        },
        decks: {},
        zones: { 'P1:hand': [{ id: 'h1', name: 'In Hand', img: 'h.jpg', face_up: true }] },
        battlefield: [{ id: 'b1', name: 'On Board', img: 'b.jpg', x: 5, y: 5, face_up: true }],
      },
    });

    assert.equal(document.getElementById('selfHand').children.length, 1, 'the hand renders');
    assert.equal(document.getElementById('battlefield').children.length, 1, 'the board renders');
  });

  it('renders an observer the whole table from the near side, without seat controls', async () => {
    const ws = await joinedRoom();
    const snapshot = (yourSeat) => ({
      type: 'SNAPSHOT',
      room: 'r1',
      snapshot: {
        your_seat: yourSeat,
        seats: {
          P1: { name: 'Ada', honor: 0, ready: false, connected: true },
          P2: { name: 'Kenji', honor: 0, ready: false, connected: true },
        },
        decks: {},
        zones: {
          'P1:hand': [{ id: 'h1', side: 'FATE', owner: 'P1', hidden: true }],
          'P2:hand': [{ id: 'h2', side: 'FATE', owner: 'P2', hidden: true }],
        },
        battlefield: [],
      },
    });

    ws.deliver(snapshot(null));
    assert.equal(document.getElementById('selfHand').dataset.owner, 'P1');
    assert.equal(document.getElementById('selfHand').children.length, 1);
    assert.equal(document.getElementById('opponentHand').children.length, 1);
    assert.equal(document.getElementById('readyButton').hidden, true);
    assert.equal(document.getElementById('deckButton').hidden, true);

    ws.deliver(snapshot('P2'));
    assert.equal(document.getElementById('selfHand').dataset.owner, 'P2');
    assert.equal(document.getElementById('readyButton').hidden, false);
  });

  it('drops a snapshot that arrives out of order (strictly older seq)', async () => {
    const ws = await joinedRoom();
    const seated = (seq, cardId) => ({
      type: 'SNAPSHOT',
      room: 'r1',
      snapshot: {
        seq,
        your_seat: 'P1',
        seats: {
          P1: { name: 'Ada', honor: 0, ready: false, connected: true },
          P2: { name: 'Kenji', honor: 0, ready: false, connected: true },
        },
        decks: {},
        zones: {},
        battlefield: [{ id: cardId, name: 'C', img: 'c.jpg', x: 5, y: 5, face_up: true }],
      },
    });
    const boardCardId = () => document.getElementById('battlefield').children[0]?.dataset.cardId;

    ws.deliver(seated(2, 'fresh'));
    assert.equal(boardCardId(), 'fresh');
    ws.deliver(seated(1, 'stale'));
    assert.equal(boardCardId(), 'fresh', 'an older snapshot is ignored');
    ws.deliver(seated(3, 'newer'));
    assert.equal(boardCardId(), 'newer', 'a newer snapshot still applies');
  });

  it('bows a card optimistically on double-click, then reverts when the server rejects', async () => {
    const ws = await joinedRoom();
    const seated = () => ({
      type: 'SNAPSHOT',
      room: 'r1',
      snapshot: {
        seq: 5,
        your_seat: 'P1',
        seats: {
          P1: { name: 'Ada', honor: 0, ready: false, connected: true },
          P2: { name: 'Kenji', honor: 0, ready: false, connected: true },
        },
        decks: {},
        zones: {},
        battlefield: [{ id: 'b1', name: 'C', img: 'c.jpg', x: 5, y: 5, face_up: true, owner: 'P1' }],
      },
    });
    const boardCard = () =>
      document.getElementById('battlefield').children.find((el) => el.dataset.cardId === 'b1');
    ws.deliver(seated());
    assert.equal(boardCard().classList.contains('bowed'), false);

    // Double-click a face-up card the viewer owns: the board predicts the bow before any reply.
    const cardEl = {
      dataset: { cardId: 'b1', owner: 'P1', bowed: '', faceUp: '1', hidden: '' },
      closest: () => null,
    };
    document.getElementById('boardStage')._emit('dblclick', {
      target: { closest: (sel) => (sel === '[data-card-id]' ? cardEl : null) },
    });
    assert.ok(boardCard().classList.contains('bowed'), 'bowed before any snapshot arrives');
    assert.ok(ws.sent.some((m) => m.intent?.op === 'BOW'), 'and the intent was still sent');

    // A rejected intent: the server re-sends the authoritative (unbowed) state at the same seq.
    ws.deliver(seated());
    assert.equal(boardCard().classList.contains('bowed'), false, 'reverted on the corrective snapshot');
  });

  it('keeps the optimistic bow and reuses the node when the server confirms', async () => {
    const ws = await joinedRoom();
    const seated = (seq, bowed) => ({
      type: 'SNAPSHOT',
      room: 'r1',
      snapshot: {
        seq,
        your_seat: 'P1',
        seats: {
          P1: { name: 'Ada', honor: 0, ready: false, connected: true },
          P2: { name: 'Kenji', honor: 0, ready: false, connected: true },
        },
        decks: {},
        zones: {},
        battlefield: [{ id: 'b1', name: 'C', img: 'c.jpg', x: 5, y: 5, face_up: true, owner: 'P1', bowed }],
      },
    });
    const boardCard = () =>
      document.getElementById('battlefield').children.find((el) => el.dataset.cardId === 'b1');
    ws.deliver(seated(5, false));

    const cardEl = {
      dataset: { cardId: 'b1', owner: 'P1', bowed: '', faceUp: '1', hidden: '' },
      closest: () => null,
    };
    document.getElementById('boardStage')._emit('dblclick', {
      target: { closest: (sel) => (sel === '[data-card-id]' ? cardEl : null) },
    });
    const el = boardCard();
    assert.ok(el.classList.contains('bowed'), 'bowed optimistically');

    // The server confirms: the authoritative snapshot lands at a newer seq, already bowed.
    ws.deliver(seated(6, true));
    assert.equal(boardCard(), el, 'same element reused — no rebuild, no flicker');
    assert.ok(boardCard().classList.contains('bowed'), 'bow confirmed');
  });

  it('suppresses a debug-level ERROR when the client debug flag is off', async () => {
    const ws = await joinedRoom();
    ws.deliver({ type: 'ERROR', room: 'r1', message: 'Intent rejected', debug: true });
    assert.doesNotMatch(logText(), /Intent rejected/);
  });

  it('shows a debug-level ERROR with a [debug] tag when the client debug flag is on', async () => {
    const ws = await joinedRoom({ 'GET /api/config': () => ok({ image_base_url: '/images', debug: true }) });
    ws.deliver({ type: 'ERROR', room: 'r1', message: 'Intent rejected', debug: true });
    assert.match(logText(), /\[debug\] Intent rejected/);
  });

  it('shows the Players button to every member once the roster arrives', async () => {
    const ws = await joinedRoom();
    assert.equal(document.getElementById('playersButton').hidden, true);
    ws.deliver({ type: 'MEMBERS', room: 'r1', host: 'm2', open_seats: 1, members: [] });
    assert.equal(document.getElementById('playersButton').hidden, false);
  });

  const openPlayers = (ws, members) => {
    ws.deliver({ type: 'HELLO', room: 'r1', your_seat: 'P1', your_member: 'm1', players: ['Ada'] });
    ws.deliver({ type: 'MEMBERS', room: 'r1', host: 'm2', open_seats: 0, members });
    document.getElementById('playersButton')._emit('click', {});
    return dialogRows();
  };
  const dialogRows = () => {
    const room = document.querySelector('.room');
    const overlay = room.children.find((c) => c.className === 'deck-dialog-overlay');
    return overlay.children[0].children[1].children;
  };
  const press = (row, label) => {
    row.children.find((c) => c.textContent === label)._emit('click', {});
  };

  it('sends leaving your own seat with the room injected', async () => {
    const ws = await joinedRoom();
    const rows = openPlayers(ws, [{ id: 'm1', name: 'Ada', seated: true, held: false }]);
    press(rows[0], 'Leave seat');
    assert.deepEqual(ws.sent.at(-1), {
      type: 'MODERATE',
      room: 'r1',
      moderate: { action: 'UNSEAT', member: 'm1' },
    });
  });

  it('rejoins watching after a dropped connection once you have left your seat', async (t) => {
    const ws = await joinedRoom();
    t.mock.timers.enable({ apis: ['setTimeout'] });
    openPlayers(ws, [{ id: 'm1', name: 'Ada', seated: false, held: true }]);

    ws._emit('close', { code: 1006 });
    t.mock.timers.tick(RECONNECT_DELAY_MS);
    const rejoined = FakeWebSocket.instances.at(-1);
    rejoined.accept();
    assert.equal(rejoined.sent[0].join.observe, true);
  });

  it("hides a muted member's chat for this viewer alone, and shows it on unmute", async () => {
    const ws = await joinedRoom();
    const kenji = { id: 'm2', name: 'Kenji', seated: true, held: false };
    ws.deliver({ type: 'CHAT', room: 'r1', from: 'Kenji', member: 'm2', text: 'first' });
    const rows = openPlayers(ws, [kenji]);
    const sentBefore = ws.sent.length;

    press(rows[0], 'Mute');
    ws.deliver({ type: 'CHAT', room: 'r1', from: 'Kenji', member: 'm2', text: 'second' });
    assert.doesNotMatch(document.getElementById('chatLog').innerHTML, /first|second/);
    assert.equal(ws.sent.length, sentBefore, 'muting sends nothing to the server');

    press(dialogRows()[0], 'Unmute');
    assert.match(document.getElementById('chatLog').innerHTML, /first[\s\S]*second/);
  });

  for (const [code, message] of [
    [4030, /The host removed you from the room/],
    [4408, /fell too far behind/],
    [4410, /The host closed the room/],
    [4401, /Your session ended/],
  ]) {
    it(`explains a server close with code ${code}`, async () => {
      const ws = await joinedRoom();
      ws._emit('close', { code });
      assert.match(logText(), message);
    });
  }

  it('always shows a user-facing (non-debug) ERROR', async () => {
    const ws = await joinedRoom();
    ws.deliver({ type: 'ERROR', room: 'r1', message: 'Table is full' });
    assert.match(logText(), /Table is full/);
    assert.doesNotMatch(logText(), /\[debug\]/);
  });

  it('highlights the referenced card anywhere on the stage when a log link is clicked', async () => {
    await joinedRoom();
    const boardStage = document.getElementById('boardStage');
    const cardEl = document.createElement('div');
    boardStage.querySelector = () => cardEl;

    const link = { dataset: { cardId: 'c1' } };
    const realSetTimeout = globalThis.setTimeout;
    globalThis.setTimeout = () => 0;
    try {
      document.getElementById('actionLog')._emit('click', {
        target: { closest: (sel) => (sel === '.log-card-link' ? link : null) },
      });
    } finally {
      globalThis.setTimeout = realSetTimeout;
    }

    assert.ok(cardEl.classList.contains('highlight'));
  });

  it('sends a CHAT frame on chat submit and clears the input', async () => {
    const ws = await joinedRoom();
    const input = document.getElementById('chatInput');
    input.value = 'gg';
    document.getElementById('chatForm')._emit('submit', { preventDefault() {} });

    assert.deepEqual(ws.sent.find((m) => m.type === 'CHAT'), {
      type: 'CHAT',
      room: 'r1',
      chat: { text: 'gg' },
    });
    assert.equal(input.value, '');
  });

  it('shows Ready before the deal and New game after, each sending its frame', async () => {
    const ws = await joinedRoom();
    const readyButton = document.getElementById('readyButton');
    const newGameButton = document.getElementById('newGameButton');
    const snapshot = (dealt, ada) => ({
      type: 'SNAPSHOT',
      room: 'r1',
      snapshot: {
        seq: 4,
        your_seat: 'P1',
        dealt,
        seats: {
          P1: { name: 'Ada', connected: true, deck: 'Crab', ...ada },
          P2: { name: 'Kenji', connected: true },
        },
        decks: {},
        zones: {},
        battlefield: [],
      },
    });

    ws.deliver(snapshot(false, { ready: true }));
    assert.deepEqual([readyButton.hidden, newGameButton.hidden], [false, true]);
    readyButton._emit('click', {});
    assert.deepEqual(ws.sent.findLast((m) => m.type === 'READY').ready, { ready: false, seq: 4 });

    ws.deliver(snapshot(true, {}));
    assert.deepEqual([readyButton.hidden, newGameButton.hidden], [true, false]);
    newGameButton._emit('click', {});
    assert.deepEqual(ws.sent.find((m) => m.type === 'RESET'), { type: 'RESET', room: 'r1' });
  });

  it('sends LOAD_DECK with the chosen file contents', async () => {
    const ws = await joinedRoom();
    const input = document.getElementById('deckFileInput');
    input.files = [{ text: () => Promise.resolve('name: D') }];
    input._emit('change', { target: input });
    await flush();

    assert.deepEqual(ws.sent.find((m) => m.type === 'LOAD_DECK'), {
      type: 'LOAD_DECK',
      room: 'r1',
      load_deck: { yaml: 'name: D' },
    });
  });

  it('labels LOAD_DECK with the file name, extension stripped', async () => {
    const ws = await joinedRoom();
    const input = document.getElementById('deckFileInput');
    input.files = [{ name: 'Crab Rush.yaml', text: () => Promise.resolve('name: D') }];
    input._emit('change', { target: input });
    await flush();

    assert.equal(ws.sent.find((m) => m.type === 'LOAD_DECK').load_deck.filename, 'Crab Rush');
  });

  it('draws from a deck on double-click, with the room injected', async () => {
    const ws = await joinedRoom();
    const stage = document.getElementById('boardStage');
    stage.dataset.viewerSeat = 'P1';
    stage._emit('dblclick', {
      target: {
        closest: (s) =>
          s === '[data-zone="deck"]' ? { dataset: { zone: 'deck', owner: 'P1', side: 'FATE' } } : null,
      },
    });
    assert.deepEqual(ws.sent.find((m) => m.type === 'INTENT'), {
      type: 'INTENT',
      room: 'r1',
      intent: { op: 'DRAW', deck: { owner: 'P1', side: 'FATE' } },
    });
  });

  it('forwards a board drag as an INTENT frame with the room injected', async () => {
    const ws = await joinedRoom();
    const stage = document.getElementById('boardStage');
    stage.dataset.viewerSeat = 'P1';
    const classes = new Set(['board-card']);
    const cardEl = {
      dataset: { cardId: 'c1' },
      style: {},
      classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c) },
      getBoundingClientRect: () => ({ left: 0, top: 0 }),
    };
    stage._emit('pointerdown', {
      button: 0,
      clientX: 10,
      clientY: 10,
      target: { closest: (s) => (s === '[data-card-id]' ? cardEl : null) },
    });
    // A genuine drag (a real pointermove, not just a press-release) so it sends SET_CARD_POS rather
    // than a select-only RAISE; the point of this test is that play-online injects `room`.
    stage._emit('pointermove', { clientX: 80, clientY: 80 });
    stage._emit('pointerup', {
      clientX: 80,
      clientY: 80,
      target: { closest: (s) => (s === '[data-zone]' ? { dataset: { zone: 'battlefield' } } : null) },
    });

    const intent = ws.sent.find((m) => m.type === 'INTENT');
    assert.equal(intent.room, 'r1');
    assert.equal(intent.intent.op, 'SET_CARD_POS');
  });

  it('creates a room and joins it', async () => {
    installRouter();
    init();
    await flush();
    document.getElementById('createForm')._emit('submit', { preventDefault() {} });
    await flush();

    assert.equal(FakeWebSocket.instances.at(-1).url, 'ws://testserver/ws/r2');
  });

  it('leaves a room, closing the client and returning to the lobby', async () => {
    const ws = await joinedRoom();
    document.getElementById('leaveRoom')._emit('click', {});

    assert.equal(ws.readyState, 3, 'client socket closed');
    assert.equal(document.getElementById('roomView').hidden, true);
    assert.equal(document.getElementById('lobbyView').hidden, false);
  });

  it('observes a room from its Observe control', async () => {
    installRouter();
    init();
    await flush();
    const observeButton = { target: { dataset: { observeId: 'r1' } } };
    document.getElementById('roomList')._emit('click', observeButton);
    const ws = FakeWebSocket.instances.at(-1);
    ws.accept();
    assert.deepEqual(ws.sent[0].join, { name: 'Ada', observe: true });
  });

  it('observes a room by typed id', async () => {
    installRouter();
    init();
    await flush();
    document.getElementById('joinRoomId').value = 'r1';
    document.getElementById('observeById')._emit('click', {});
    const ws = FakeWebSocket.instances.at(-1);
    ws.accept();
    assert.equal(ws.url, 'ws://testserver/ws/r1');
    assert.equal(ws.sent[0].join.observe, true);
  });

  it('joins a room by typed id from the join form', async () => {
    installRouter();
    init();
    await flush();
    document.getElementById('joinRoomId').value = 'r1';
    document.getElementById('joinForm')._emit('submit', { preventDefault() {} });

    assert.equal(FakeWebSocket.instances.at(-1).url, 'ws://testserver/ws/r1');
  });

  it('blocks joining until signed in', async () => {
    installRouter({ 'GET /api/me': () => ok({ user: null }) });
    init();
    await flush();
    document.getElementById('roomList')._emit('click', { target: { dataset: { roomId: 'r1' } } });

    assert.equal(FakeWebSocket.instances.length, 0, 'no connection without a session');
    assert.match(document.getElementById('lobbyStatus').textContent, /sign in/i);
  });

  it('closes a hosted room via its Close control', async () => {
    let deleted = null;
    installRouter({
      'DELETE /api/rooms/r1': () => {
        deleted = 'r1';
        return ok({ message: 'gone' });
      },
    });
    init();
    await flush();
    document.getElementById('roomList')._emit('click', { target: { dataset: { closeId: 'r1' } } });
    await flush();

    assert.equal(deleted, 'r1');
  });

  it('reports a status when the room list fails to load', async () => {
    installRouter({
      'GET /api/rooms': () => Promise.resolve({ ok: false, status: 503, statusText: 'Down' }),
    });
    init();
    await flush();

    assert.match(document.getElementById('lobbyStatus').textContent, /Could not load rooms/);
  });

  it('resizes the rail and the log panes within their bounds', async () => {
    await joinedRoom();
    const roomBody = document.querySelector('.room-body');
    const rail = document.getElementById('rail');

    // roomBody right is 200; a pointer at x=50 wants a 150px rail, clamped up to the 240px minimum.
    document.getElementById('railResizer')._emit('pointerdown', { pointerId: 1 });
    document.getElementById('railResizer')._emit('pointermove', { clientX: 50 });
    assert.equal(roomBody.style.getPropertyValue('--rail-width'), '240px');

    // rail height is 200, so the log pane's max is 200-200=0 and it clamps to the 120px minimum.
    document.getElementById('railSplitter')._emit('pointerdown', { pointerId: 1 });
    document.getElementById('railSplitter')._emit('pointermove', { clientY: 150 });
    assert.match(rail.style.gridTemplateRows, /^120px/);
  });

  it('re-renders the board when the battlefield changes size', async () => {
    const ws = await joinedRoom();
    ws.deliver({
      type: 'SNAPSHOT',
      room: 'r1',
      snapshot: {
        seats: {},
        battlefield: [{ id: 'c1', name: 'X', img: 'a.jpg', x: 1, y: 2, face_up: true }],
      },
    });
    const battlefield = document.getElementById('battlefield');
    battlefield.replaceChildren();

    const observer = FakeResizeObserver.instances.find((o) => o.target === battlefield);
    observer.callback([]);
    assert.equal(battlefield.children.length, 1);
  });

  it('folds the rail, keeps its width through drags while folded, and unfolds it', async () => {
    await joinedRoom();
    const roomBody = document.querySelector('.room-body');
    const resizer = document.getElementById('railResizer');
    const toggle = document.getElementById('railToggle');
    resizer._emit('pointerdown', { pointerId: 1 });
    resizer._emit('pointermove', { clientX: -100 });
    const widened = roomBody.style.getPropertyValue('--rail-width');

    toggle._emit('click', {});
    resizer._emit('pointermove', { clientX: 50 });
    assert.equal(roomBody.classList.contains('rail-collapsed'), true);
    assert.equal(roomBody.style.getPropertyValue('--rail-width'), widened);
    assert.equal(toggle.ariaExpanded, 'false');

    toggle._emit('click', {});
    assert.equal(roomBody.classList.contains('rail-collapsed'), false);
    assert.equal(toggle.ariaLabel, 'Hide the side panel');
  });

  it("counts and toasts others' chat while the rail is folded, and clears both on unfold", async (t) => {
    const ws = await joinedRoom();
    ws.deliver({ type: 'HELLO', room: 'r1', your_seat: 'P1', your_member: 'm1', players: ['Ada'] });
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const toggle = document.getElementById('railToggle');
    const unread = document.getElementById('railUnread');
    const toasts = document.getElementById('chatToasts');
    ws.deliver({ type: 'CHAT', room: 'r1', from: 'Kenji', member: 'm2', text: 'before folding' });
    assert.equal(unread.hidden, true);
    toggle._emit('click', {});

    ws.deliver({ type: 'CHAT', room: 'r1', from: 'Ada', member: 'm1', text: 'my own line' });
    for (const text of ['one', 'two', 'three', 'four']) {
      ws.deliver({ type: 'CHAT', room: 'r1', from: 'Kenji', member: 'm2', text });
    }
    assert.equal(unread.hidden, false);
    assert.equal(unread.textContent, '4');
    assert.equal(toggle.ariaLabel, 'Show the side panel (4 unread)');
    assert.deepEqual(
      toasts.children.map((toast) => toast.children[1].textContent),
      ['two', 'three', 'four'],
    );

    t.mock.timers.tick(5000);
    assert.equal(toasts.children.length, 0);

    ws.deliver({ type: 'CHAT', room: 'r1', from: 'Kenji', member: 'm2', text: 'five' });
    toasts.children[0]._emit('click', {});
    assert.equal(document.querySelector('.room-body').classList.contains('rail-collapsed'), false);
    assert.equal(unread.hidden, true);
    assert.equal(toasts.children.length, 0);
  });

  it('counts but does not toast folded-rail chat once notifications are muted', async () => {
    const ws = await joinedRoom();
    const mute = document.getElementById('muteChatToastsInput');
    mute.checked = true;
    mute._emit('change', {});
    document.getElementById('railToggle')._emit('click', {});

    ws.deliver({ type: 'CHAT', room: 'r1', from: 'Kenji', member: 'm2', text: 'quiet please' });

    assert.equal(document.getElementById('chatToasts').children.length, 0);
    assert.equal(document.getElementById('railUnread').textContent, '1');
  });

  it('keeps a chat toast up while the pointer rests on it', async (t) => {
    const ws = await joinedRoom();
    t.mock.timers.enable({ apis: ['setTimeout'] });
    document.getElementById('railToggle')._emit('click', {});
    ws.deliver({ type: 'CHAT', room: 'r1', from: 'Kenji', member: 'm2', text: 'hold on' });
    const toasts = document.getElementById('chatToasts');
    const [toast] = toasts.children;

    toast._emit('mouseenter', {});
    t.mock.timers.tick(10000);
    assert.equal(toasts.children.includes(toast), true);

    toast._emit('mouseleave', {});
    t.mock.timers.tick(5000);
    assert.equal(toasts.children.includes(toast), false);
  });

  describe('table settings', () => {
    const originalStorage = globalThis.localStorage;
    afterEach(() => {
      globalThis.localStorage = originalStorage;
    });

    it('resizes cards, previews and the Force counter from the sliders and remembers them', async () => {
      globalThis.localStorage = fakeStorage();
      await joinedRoom();
      const cardSize = document.getElementById('cardSizeInput');
      const previewSize = document.getElementById('previewSizeInput');
      const forceCounterSize = document.getElementById('forceCounterSizeInput');

      cardSize.value = '100';
      cardSize._emit('input', {});
      previewSize.value = '520';
      previewSize._emit('input', {});
      forceCounterSize.value = '30';
      forceCounterSize._emit('input', {});

      const stage = document.getElementById('boardStage');
      assert.equal(stage.style.getPropertyValue('--card-w'), '100px');
      assert.equal(stage.style.getPropertyValue('--card-h'), '142px');
      assert.equal(document.getElementById('roomView').style.getPropertyValue('--preview-w'), '520px');
      const counter = document.getElementById('forceCounter');
      assert.equal(counter.style.getPropertyValue('--force-counter-size'), '30px');
      assert.deepEqual(JSON.parse(globalThis.localStorage.getItem('yasuki.play-settings.v1')), {
        cardWidth: 100,
        previewWidth: 520,
        forceCounterSize: 30,
        startRailCollapsed: false,
        muteChatToasts: false,
        opponentsAdjustForce: true,
      });
    });

    it("closes the viewer's Force counter while the setting says so, asking once per mismatch", async () => {
      globalThis.localStorage = fakeStorage();
      const ws = await joinedRoom();
      const seated = (open) =>
        ws.deliver({
          type: 'SNAPSHOT',
          room: 'r1',
          snapshot: {
            your_seat: 'P1',
            seats: {
              P1: { name: 'Ada', force_counter_open: open },
              P2: { name: 'Kenji', force_counter_open: true },
            },
          },
        });
      const requests = () =>
        ws.sent
          .map((m) => m.intent?.op)
          .filter((op) => op === 'OPEN_FORCE_COUNTER' || op === 'CLOSE_FORCE_COUNTER');

      seated(true);
      assert.deepEqual(requests(), []);

      const allow = document.getElementById('opponentsAdjustForceInput');
      allow.checked = false;
      allow._emit('change', {});
      seated(true);
      assert.deepEqual(requests(), ['CLOSE_FORCE_COUNTER']);

      seated(false);
      seated(true);
      assert.deepEqual(requests(), ['CLOSE_FORCE_COUNTER', 'CLOSE_FORCE_COUNTER']);
    });

    it('labels each slider end with its pixel range', async () => {
      await joinedRoom();

      assert.equal(document.getElementById('cardSizeMin').textContent, '60px');
      assert.equal(document.getElementById('cardSizeMax').textContent, '130px');
      assert.equal(document.getElementById('previewSizeMin').textContent, '240px');
      assert.equal(document.getElementById('previewSizeMax').textContent, '640px');
    });

    it('stops the preview slider at the widest preview the window can show', async () => {
      globalThis.localStorage = fakeStorage({
        'yasuki.play-settings.v1': JSON.stringify({ previewWidth: 600 }),
      });
      globalThis.innerHeight = 600;
      try {
        await joinedRoom();
      } finally {
        globalThis.innerHeight = 1200;
      }
      const previewSize = document.getElementById('previewSizeInput');

      assert.equal(previewSize.max, '360');
      assert.equal(previewSize.value, '360');
      assert.equal(document.getElementById('previewSizeMax').textContent, '360px');
      assert.equal(JSON.parse(globalThis.localStorage.getItem('yasuki.play-settings.v1')).previewWidth, 600);
    });

    it('refits the preview slider when the window grows, back to the saved width', async () => {
      globalThis.localStorage = fakeStorage({
        'yasuki.play-settings.v1': JSON.stringify({ previewWidth: 600 }),
      });
      const resizeHandlers = [];
      globalThis.addEventListener = (type, handler) => type === 'resize' && resizeHandlers.push(handler);
      globalThis.innerHeight = 600;
      try {
        await joinedRoom();
        globalThis.innerHeight = 1200;
        resizeHandlers.forEach((handler) => handler());
      } finally {
        delete globalThis.addEventListener;
        globalThis.innerHeight = 1200;
      }
      const previewSize = document.getElementById('previewSizeInput');

      assert.equal(previewSize.max, '640');
      assert.equal(previewSize.value, '600');
      assert.equal(document.getElementById('previewSizeMax').textContent, '640px');
    });

    it('shows a card back at the preview size while the slider has focus', async () => {
      const topbar = document.createElement('header');
      topbar.appendChild(document.getElementById('settingsPanel'));
      await joinedRoom({
        'GET /api/card-backs': () => ok({ backs: { Dynasty: { new: 'backs/dynasty.webp' } } }),
      });
      const previewSize = document.getElementById('previewSizeInput');

      previewSize.value = '300';
      previewSize._emit('input', {});
      const [sample] = topbar.children.filter((child) => child.className.includes('card-view'));
      assert.equal(sample.src, '/images/backs/dynasty.webp');

      previewSize._emit('blur', {});
      assert.equal(topbar.children.includes(sample), false);
    });

    it('folds the side panel on load when the saved settings say to', async () => {
      globalThis.localStorage = fakeStorage({
        'yasuki.play-settings.v1': JSON.stringify({ startRailCollapsed: true }),
      });
      await joinedRoom();

      assert.equal(document.querySelector('.room-body').classList.contains('rail-collapsed'), true);
      assert.equal(document.getElementById('startRailCollapsedInput').checked, true);
    });

    it('opens the settings panel from its button and closes it on a click elsewhere', async () => {
      const panel = document.getElementById('settingsPanel');
      panel.hidden = true;
      await joinedRoom();
      const button = document.getElementById('settingsButton');

      button._emit('click', {});
      assert.equal(panel.hidden, false);
      assert.equal(button.ariaExpanded, 'true');

      document._emit('pointerdown', { target: { closest: () => panel } });
      assert.equal(panel.hidden, false);
      document._emit('pointerdown', { target: { closest: () => null } });
      assert.equal(panel.hidden, true);
    });
  });

  it('resizes via the keyboard and suppresses the arrow-key scroll', async () => {
    await joinedRoom();
    let prevented = 0;
    const press = (id, key) =>
      document.getElementById(id)._emit('keydown', { key, preventDefault: () => (prevented += 1) });

    press('railResizer', 'ArrowLeft');
    press('railSplitter', 'ArrowUp');
    press('railResizer', 'PageUp'); // unhandled key: no preventDefault

    assert.equal(prevented, 2);
    const railWidth = document.querySelector('.room-body').style.getPropertyValue('--rail-width');
    assert.match(railWidth, /px$/);
  });

  it('blocks creating a room until signed in', async () => {
    installRouter({ 'GET /api/me': () => ok({ user: null }) });
    init();
    await flush();
    document.getElementById('createForm')._emit('submit', { preventDefault() {} });

    assert.match(document.getElementById('lobbyStatus').textContent, /sign in/i);
    const posts = fetch.mock.calls.filter((c) => c.arguments[1]?.method === 'POST');
    assert.equal(posts.length, 0, 'no room is created');
  });
});
