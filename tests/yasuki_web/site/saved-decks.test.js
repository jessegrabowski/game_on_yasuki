import { describe, it, beforeEach, mock } from 'node:test';
import assert from 'node:assert/strict';

import { resetDOM } from '../deck_builder/dom-shim.js';

globalThis.fetch = mock.fn();

import {
  fetchMyDecks,
  fetchDeckYaml,
  deckLabel,
  openDeckPicker,
  SIGN_IN_NOTICE,
  UNAVAILABLE_NOTICE,
} from '../../../src/yasuki_web/static/site/saved-decks.js';

const respond = (body, { ok = true, status = 200 } = {}) =>
  Promise.resolve({ ok, status, json: () => Promise.resolve(body) });

beforeEach(() => {
  resetDOM();
  fetch.mock.resetCalls();
});

describe('fetchMyDecks', () => {
  it('returns the decks when signed in', async () => {
    fetch.mock.mockImplementation(() => respond({ decks: [{ slug: 'a' }] }));
    assert.deepEqual(await fetchMyDecks(), { decks: [{ slug: 'a' }], notice: null });
  });

  it('asks a player who is not signed in to sign in', async () => {
    fetch.mock.mockImplementation(() => respond({}, { ok: false, status: 401 }));
    assert.deepEqual(await fetchMyDecks(), { decks: [], notice: SIGN_IN_NOTICE });
  });

  it('reports saved decks unavailable on any other failure', async () => {
    fetch.mock.mockImplementation(() => respond({}, { ok: false, status: 503 }));
    assert.deepEqual(await fetchMyDecks(), { decks: [], notice: UNAVAILABLE_NOTICE });
  });
});

describe('fetchDeckYaml', () => {
  it('returns the deck YAML by slug', async () => {
    fetch.mock.mockImplementation(() => respond({ yaml: 'name: Crab\n' }));
    assert.equal(await fetchDeckYaml('abc'), 'name: Crab\n');
    assert.equal(fetch.mock.calls[0].arguments[0], '/api/decks/abc');
  });

  it('returns null when the deck is gone', async () => {
    fetch.mock.mockImplementation(() => respond({}, { ok: false, status: 404 }));
    assert.equal(await fetchDeckYaml('nope'), null);
  });
});

describe('deckLabel', () => {
  it('includes clan and counts when the clan is known', () => {
    assert.equal(
      deckLabel({ name: 'Crab Beats', clan: 'Crab', dynasty_count: 40, fate_count: 40 }),
      'Crab Beats — Crab (40D / 40F)',
    );
  });

  it('omits the clan when absent', () => {
    assert.equal(deckLabel({ name: 'Untitled', dynasty_count: 0, fate_count: 0 }), 'Untitled (0D / 0F)');
  });
});

describe('openDeckPicker', () => {
  const open = (props) => openDeckPicker({ onPick: () => {}, onFile: () => {}, ...props });
  const list = (handle) => handle.el.children[0].children[1];
  const fileButton = (handle) => handle.el.children[0].children[2].children[0];

  it('lists each deck by slug', () => {
    const handle = open({ decks: [{ slug: 'a', name: 'A' }, { slug: 'b', name: 'B' }] });
    assert.deepEqual(list(handle).children.map((li) => li.dataset.slug), ['a', 'b']);
  });

  it('calls onPick with the chosen slug and closes', () => {
    const picked = [];
    const handle = open({
      decks: [{ slug: 'a', name: 'A' }, { slug: 'b', name: 'B' }],
      onPick: (slug) => picked.push(slug),
    });
    list(handle).children[1]._emit('click', {});
    assert.deepEqual(picked, ['b']);
  });

  it('shows an empty-state row when there are no decks', () => {
    const handle = open({ decks: [] });
    assert.equal(list(handle).children.length, 1);
    assert.equal(list(handle).children[0].dataset.slug, undefined);
  });

  it('shows a notice in place of the decks and still offers the file', () => {
    let chose = false;
    const handle = open({ decks: [], notice: SIGN_IN_NOTICE, onFile: () => (chose = true) });
    assert.equal(list(handle).children[0].textContent, SIGN_IN_NOTICE);
    fileButton(handle)._emit('click', {});
    assert.ok(chose);
  });
});
