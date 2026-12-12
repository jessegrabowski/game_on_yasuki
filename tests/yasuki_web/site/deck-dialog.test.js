import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import { resetDOM } from '../deck_builder/dom-shim.js';
import { openDeckDialog } from '../../../src/yasuki_web/static/site/deck-dialog.js';

beforeEach(() => {
  resetDOM();
});

// A representative DECK_CONTENTS payload for seat P1's fate deck, top of deck first (see
// ServerDeckContents in src/yasuki_web/schemas.py and serialize_deck_cards in snapshot.py). The
// owner receives full identities, so each card carries name and art.
function deckContents() {
  return {
    deck: { owner: 'P1', side: 'FATE' },
    cards: [
      { id: 't3', card_id: 'top', name: 'Top Card', img: 'sets/x/t3.jpg', side: 'FATE', hidden: false },
      { id: 'm2', card_id: 'mid', name: 'Mid Card', img: 'sets/x/m2.jpg', side: 'FATE', hidden: false },
      { id: 'b1', card_id: 'bottom', name: 'Bottom Card', img: 'sets/x/b1.jpg', side: 'FATE', hidden: false },
    ],
  };
}

// A search whose parse reads the query as a minimum Force, the way the server would encode force>=N,
// over records giving each fixture card its own Force. Everything else in a record is empty.
const FORCE = { top: 1, mid: 2, bottom: 3 };
const forceSearch = (calls = []) => ({
  parse: async (text) => {
    calls.push(text);
    if (text === 'bad') return { predicate: { type: 'Nothing' }, problems: ['no field is named "bad"'] };
    return { predicate: { type: 'StatRange', stat: 'force', low: Number(text), high: null }, problems: [] };
  },
  records: async (cardIds) =>
    cardIds.map((cardId) => ({ card_id: cardId, stats: { force: FORCE[cardId] }, back_stats: null })),
});
const settle = () => new Promise((resolve) => setImmediate(resolve));

const open = (overrides = {}) => {
  const sent = [];
  const payload = deckContents();
  const handle = openDeckDialog({
    deck: payload.deck,
    cards: payload.cards,
    imgBase: '/images',
    send: (frame) => sent.push(frame),
    search: forceSearch(),
    ...overrides,
  });
  return { handle, sent };
};

// Layout: overlay > modal > [header, filterInput, body]; body > [list, preview]; preview > [img, pull].
const modalOf = (overlay) => overlay.children[0];
const filterOf = (overlay) => modalOf(overlay).children[1];
const listOf = (overlay) => modalOf(overlay).children[2].children[0];
const previewOf = (overlay) => modalOf(overlay).children[2].children[1];
const names = (overlay) => listOf(overlay).children.map((li) => li.dataset.cardId);
const selectedName = (overlay) =>
  listOf(overlay).children.find((li) => li.classList.contains('selected'))?.dataset.cardId;

describe('openDeckDialog', () => {
  it('lists the deck top-first, first card selected with its art previewed', () => {
    const { handle } = open();
    assert.deepEqual(names(handle.el), ['t3', 'm2', 'b1']);
    assert.equal(selectedName(handle.el), 't3');
    assert.equal(previewOf(handle.el).children[0].src, '/images/sets/x/t3.jpg');
  });

  const type = (handle, text) => {
    const filter = filterOf(handle.el);
    filter.value = text;
    filter._emit('input', {});
  };

  it('filters by the parsed search once typing pauses, preserving the pile order', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const calls = [];
    const { handle } = open({ search: forceSearch(calls) });

    type(handle, '1');
    type(handle, '2');
    assert.deepEqual(names(handle.el), ['t3', 'm2', 'b1'], 'the list holds until a search lands');
    t.mock.timers.tick(200);
    await settle();

    assert.deepEqual(calls, ['2'], 'only the query typing paused on is parsed');
    assert.deepEqual(names(handle.el), ['m2', 'b1']);
  });

  it('fetches each distinct card record once, however many searches run', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const requested = [];
    const search = forceSearch();
    const records = search.records;
    search.records = (cardIds) => {
      requested.push(cardIds);
      return records(cardIds);
    };
    const copy = { id: 'm9', card_id: 'mid', name: 'Mid Card', img: 'sets/x/m2.jpg', side: 'FATE' };
    const faceDown = { id: 'h1', side: 'FATE', hidden: true };
    const { handle } = open({ search, cards: [...deckContents().cards, copy, faceDown] });

    type(handle, '2');
    t.mock.timers.tick(200);
    await settle();
    type(handle, '3');
    t.mock.timers.tick(200);
    await settle();

    assert.deepEqual(requested, [['top', 'mid', 'bottom']]);
    assert.deepEqual(names(handle.el), ['b1']);
  });

  it('holds dealing while a search is pending, so a click never takes a card the list hides', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const { handle, sent } = open();
    const pull = previewOf(handle.el).children[1];

    type(handle, '3');
    assert.equal(pull.disabled, true);
    assert.ok(listOf(handle.el).classList.contains('is-pending'));
    t.mock.timers.tick(200);
    await settle();

    assert.equal(pull.disabled, false);
    pull._emit('click', {});
    assert.equal(sent[0].intent.card_id, 'b1');
  });

  it('shows search as unavailable for a predicate the client cannot evaluate', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    t.mock.method(console, 'error', () => {});
    const search = forceSearch();
    search.parse = async () => ({ predicate: { type: 'Telepathy' }, problems: [] });
    const { handle } = open({ search });

    type(handle, 'anything');
    t.mock.timers.tick(200);
    await settle();
    listOf(handle.el).children[0]._emit('click', {});

    assert.deepEqual(
      listOf(handle.el).children.map((li) => li.textContent),
      ['Search is unavailable right now'],
    );
  });

  it('keeps the newest search when an older reply lands after it', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    let releaseSlow;
    const search = forceSearch();
    const parse = search.parse;
    search.parse = (text) =>
      text === '1' ? new Promise((resolve) => (releaseSlow = () => resolve(parse(text)))) : parse(text);
    const { handle } = open({ search });

    type(handle, '1');
    t.mock.timers.tick(200);
    type(handle, '3');
    t.mock.timers.tick(200);
    await settle();
    releaseSlow();
    await settle();

    assert.deepEqual(names(handle.el), ['b1']);
  });

  it('lists why a query is invalid above an empty list, and clearing the box shows every card', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const { handle } = open();

    type(handle, 'bad');
    t.mock.timers.tick(200);
    await settle();
    assert.deepEqual(
      listOf(handle.el).children.map((li) => li.textContent),
      ['no field is named "bad"'],
    );

    type(handle, '');
    assert.deepEqual(names(handle.el), ['t3', 'm2', 'b1']);
  });

  it('says search is unavailable when the server cannot answer, then retries the records', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    t.mock.method(console, 'error', () => {});
    const search = forceSearch();
    const records = search.records;
    let failures = 1;
    search.records = (cardIds) => (failures-- > 0 ? Promise.reject(new Error('503')) : records(cardIds));
    const { handle } = open({ search });

    type(handle, '3');
    t.mock.timers.tick(200);
    await settle();
    assert.equal(listOf(handle.el).children[0].textContent, 'Search is unavailable right now');

    type(handle, '2');
    t.mock.timers.tick(200);
    await settle();
    assert.deepEqual(names(handle.el), ['m2', 'b1']);
  });

  it('previews the card whose name is clicked', () => {
    const { handle } = open();
    listOf(handle.el).children[1]._emit('click', {}); // Mid Card
    assert.equal(selectedName(handle.el), 'm2');
    assert.equal(previewOf(handle.el).children[0].src, '/images/sets/x/m2.jpg');
  });

  it('pulls the selected card to the battlefield above its dynasty deck', () => {
    const { handle, sent } = open();
    listOf(handle.el).children[1]._emit('click', {}); // select Mid Card
    previewOf(handle.el).children[1]._emit('click', {}); // Pull
    assert.deepEqual(sent, [
      {
        type: 'INTENT',
        intent: {
          op: 'MOVE_CARD',
          card_id: 'm2',
          to: { kind: 'battlefield' },
          position: [-1, -1],
        },
      },
    ]);
  });

  it('discards the selected card to the matching discard pile', () => {
    const { handle, sent } = open();
    listOf(handle.el).children[1]._emit('click', {}); // select Mid Card
    previewOf(handle.el).children[2]._emit('click', {}); // Discard
    assert.deepEqual(sent[0].intent, {
      op: 'MOVE_CARD',
      card_id: 'm2',
      to: { kind: 'zone', zone: { owner: 'P1', role: 'fate_discard', idx: null } },
      position: null,
    });
    assert.deepEqual(names(handle.el), ['t3', 'b1'], 'the discarded card leaves the list');
  });

  it('sends the selected card to the bottom of the deck', () => {
    const { handle, sent } = open();
    previewOf(handle.el).children[3]._emit('click', {}); // Bottom (top card selected)
    assert.deepEqual(sent[0].intent, {
      op: 'MOVE_CARD',
      card_id: 't3',
      to: { kind: 'deck', deck: { owner: 'P1', side: 'FATE' } },
      position: null,
      to_bottom: true,
    });
  });

  it('drops the pulled card from the list, advances selection, and stays open', () => {
    let closed = 0;
    const { handle } = open({ onClose: () => (closed += 1) });
    listOf(handle.el).children[1]._emit('click', {}); // select Mid Card
    previewOf(handle.el).children[1]._emit('click', {}); // Pull
    assert.deepEqual(names(handle.el), ['t3', 'b1'], 'pulled card leaves the list');
    assert.equal(selectedName(handle.el), 'b1', 'selection slides to the next card');
    assert.equal(closed, 0, 'the dialog stays open for more pulls');
  });

  it('caps the list to the top N when a limit is given', () => {
    const { handle } = open({ limit: 2 });
    assert.deepEqual(names(handle.el), ['t3', 'm2']);
  });

  it('closes on a backdrop click but not a click inside the modal', () => {
    let closed = 0;
    const { handle } = open({ onClose: () => (closed += 1) });
    handle.el._emit('click', { target: modalOf(handle.el) });
    assert.equal(closed, 0, 'a click inside the modal keeps it open');
    handle.el._emit('click', { target: handle.el });
    assert.equal(closed, 1, 'a click on the backdrop closes it');
  });

  it('closes from the header close button, and close is idempotent', () => {
    let closed = 0;
    const { handle } = open({ onClose: () => (closed += 1) });
    modalOf(handle.el).children[0].children[1]._emit('click', {}); // close button
    handle.close();
    assert.equal(closed, 1, 'closing twice fires onClose once');
  });

  const footerOf = (overlay) => modalOf(overlay).children[3];

  it('closes from the footer Close button without sending anything', () => {
    let closed = 0;
    const { handle, sent } = open({ onClose: () => (closed += 1) });
    footerOf(handle.el).children[0]._emit('click', {}); // Close
    assert.equal(closed, 1);
    assert.deepEqual(sent, []);
  });

  it('shuffles the deck and closes from "Close and shuffle"', () => {
    let closed = 0;
    const { handle, sent } = open({ onClose: () => (closed += 1) });
    footerOf(handle.el).children[1]._emit('click', {}); // Close and shuffle
    assert.equal(sent[0].intent.op, 'SHUFFLE');
    assert.deepEqual(sent[0].intent.deck, { owner: 'P1', side: 'FATE' });
    assert.equal(closed, 1);
  });
});

describe('openDeckDialog — discard mode', () => {
  const openDiscard = (overrides = {}) => {
    const sent = [];
    const handle = openDeckDialog({
      kind: 'discard',
      deck: { owner: 'P1', side: 'FATE' },
      cards: deckContents().cards,
      imgBase: '/images',
      send: (frame) => sent.push(frame),
      ...overrides,
    });
    return { handle, sent };
  };
  const titleOf = (overlay) => modalOf(overlay).children[0].children[0];

  it('offers only Pull and a plain Close footer (no Discard, Bottom, or shuffle)', () => {
    const { handle } = openDiscard();
    assert.deepEqual(
      previewOf(handle.el).children.slice(1).map((b) => b.textContent),
      ['Pull'],
    );
    assert.deepEqual(
      modalOf(handle.el).children[3].children.map((b) => b.textContent),
      ['Close'],
    );
  });

  it('titles the dialog as a discard', () => {
    assert.match(titleOf(openDiscard().handle.el).textContent, /Fate discard — 3 cards/);
  });

  it('pulls the selected card from one own discard to the battlefield', () => {
    const { handle, sent } = openDiscard();
    previewOf(handle.el).children[1]._emit('click', {}); // Pull (top card selected)
    assert.deepEqual(sent[0].intent, {
      op: 'MOVE_CARD',
      card_id: 't3',
      to: { kind: 'battlefield' },
      position: [-1, -1],
    });
  });

  it('titles a banish pile and reorders within it', () => {
    const { handle, sent } = openDiscard({ kind: 'banish' });
    assert.match(titleOf(handle.el).textContent, /Fate banish — 3 cards/);
    const rows = listOf(handle.el).children;
    rows[0]._emit('pointerdown', {});
    document._emit('pointermove', { clientY: 999 });
    document._emit('pointerup', { clientY: 999 });
    assert.deepEqual(sent.find((frame) => frame.intent.op === 'REORDER_PILE').intent.to, {
      kind: 'zone',
      zone: { owner: 'P1', role: 'fate_banish', idx: null },
    });
  });

  it('disables Pull on an opponent discard (canPull false)', () => {
    const { handle } = openDiscard({ canPull: false });
    assert.equal(previewOf(handle.el).children[1].disabled, true);
  });
});

describe('openDeckDialog — drag to reorder', () => {
  it('marks own-pile rows reorderable and sends REORDER_PILE on a drag', () => {
    const { handle, sent } = open(); // own fate deck
    const rows = listOf(handle.el).children;
    assert.ok(rows[0].classList.contains('reorderable'));
    rows[0]._emit('pointerdown', {}); // grab the top card (t3)
    document._emit('pointermove', { clientY: 999 }); // drag down
    document._emit('pointerup', { clientY: 999 }); // drop at the bottom
    assert.deepEqual(
      sent.find((frame) => frame.intent.op === 'REORDER_PILE').intent,
      {
        op: 'REORDER_PILE',
        to: { kind: 'deck', deck: { owner: 'P1', side: 'FATE' } },
        card_id: 't3',
        value: 2,
      },
    );
  });

  it('treats a press without a drag as a click: no reorder, rows left in place to select', () => {
    const { handle, sent } = open();
    const row = listOf(handle.el).children[1];
    row._emit('pointerdown', {});
    document._emit('pointerup', { clientY: 5 }); // released without a pointermove
    assert.ok(!sent.some((frame) => frame.intent.op === 'REORDER_PILE'), 'a click sends no reorder');
    // The same <li> survives, so its click handler can still select (the regression: a rebuild here
    // detached the row before the browser's click landed).
    assert.strictEqual(listOf(handle.el).children[1], row, 'the rows were not rebuilt');
  });

  it('does not offer reorder on an opponent discard', () => {
    const handle = openDeckDialog({
      kind: 'discard',
      deck: { owner: 'P2', side: 'FATE' },
      cards: deckContents().cards,
      imgBase: '/images',
      canPull: false,
      send: () => {},
    });
    assert.ok(!listOf(handle.el).children[0].classList.contains('reorderable'));
  });

  it('disables reorder while a filter is active', () => {
    const { handle } = open();
    const filter = filterOf(handle.el);
    filter.value = 'card';
    filter._emit('input', {});
    assert.ok(!listOf(handle.el).children[0].classList.contains('reorderable'));
  });
});
