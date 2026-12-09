import { describe, it, beforeEach, mock } from 'node:test';
import assert from 'node:assert/strict';

import { resetDOM } from './dom-shim.js';
import { makeCard, makePrint } from './fixtures.js';

const fetchMock = mock.fn();
globalThis.fetch = fetchMock;

import { addSelectedToDeck } from '../../../src/yasuki_web/static/deck_builder/js/deck-actions.js';
import { clearDeck, getDeck } from '../../../src/yasuki_web/static/deck_builder/js/deck-state.js';
import {
  initCardList,
  updateResults,
  setSelectedCard,
  selectCard,
  navigateCardList,
} from '../../../src/yasuki_web/static/deck_builder/js/card-list.js';
import {
  initPreview,
  showPreview,
  addCustomPrintToCycle,
} from '../../../src/yasuki_web/static/deck_builder/js/preview.js';

const CARD = makeCard({ card_id: 'kisada', types: ['Personality'], decks: ['Dynasty'] });
const PRINTS = [
  makePrint({ print_id: 10, set_name: 'Imperial Edition' }),
  makePrint({ print_id: 30, set_name: 'Twenty Festivals' }),
];

function mockFetchPrints(prints) {
  fetchMock.mock.mockImplementation(() =>
    Promise.resolve({ ok: true, json: () => Promise.resolve({ card: CARD, prints }) }),
  );
}

beforeEach(() => {
  resetDOM();
  initPreview('/images');
  clearDeck();
  updateResults([], false, false);
  setSelectedCard(null);
  mockFetchPrints(PRINTS);
});

describe('addSelectedToDeck', () => {
  it("adds the preview's preferred print when called while the preview is still loading", async () => {
    setSelectedCard(CARD);
    showPreview(CARD, 30, '/api');

    assert.equal(await addSelectedToDeck(), true);
    assert.deepEqual(getDeck().DYNASTY.kisada.prints, {
      30: { qty: 1, set_name: 'Twenty Festivals' },
    });
  });

  it("adds the next card's preferred print when space follows an arrow press mid-load", async () => {
    const first = makeCard({ card_id: 'yakamo', decks: ['Dynasty'] });
    const next = { ...CARD, default_print_id: 30 };
    initCardList({
      onSelect: (card) => showPreview(card, card.default_print_id ?? null, '/api'),
      onLoadMore: () => {},
    });
    updateResults([first, next], false, false);
    selectCard(first);

    navigateCardList(1);

    assert.equal(await addSelectedToDeck(), true);
    assert.deepEqual(getDeck().DYNASTY, {
      kisada: { card: next, prints: { 30: { qty: 1, set_name: 'Twenty Festivals' } } },
    });
  });

  it('still adds when a search refresh replaces the selected card with an equal copy', async () => {
    setSelectedCard(CARD);
    showPreview(CARD, 30, '/api');

    const added = addSelectedToDeck();
    setSelectedCard({ ...CARD });

    assert.equal(await added, true);
    assert.deepEqual(Object.keys(getDeck().DYNASTY.kisada.prints), ['30']);
  });

  it('adds a custom art print with its recipe and composite but not its recipient print', async () => {
    const art = { donorName: 'Hida Yakamo', donorSet: 'Gold Edition' };
    const recipe = { recipientPrintId: 30, donorCardId: 'yakamo', donorPrintId: 50 };
    setSelectedCard(CARD);
    await showPreview(CARD, 30, '/api');
    addCustomPrintToCycle({
      print_id: -7,
      set_name: 'Twenty Festivals',
      isCustom: true,
      art,
      recipe,
      dataUrl: 'data:image/jpeg;base64,xxx',
      recipientPrint: PRINTS[1],
    });

    assert.equal(await addSelectedToDeck(), true);
    assert.deepEqual(getDeck().DYNASTY.kisada.prints, {
      [-7]: {
        qty: 1,
        set_name: 'Twenty Festivals',
        isCustom: true,
        art,
        recipe,
        dataUrl: 'data:image/jpeg;base64,xxx',
      },
    });
  });

  it('adds nothing when the selection moves to another card while the preview loads', async () => {
    const other = makeCard({ card_id: 'yokuni', decks: ['Dynasty'] });
    setSelectedCard(CARD);
    showPreview(CARD, 30, '/api');

    const added = addSelectedToDeck();
    setSelectedCard(other);
    showPreview(other, null, '/api');

    assert.equal(await added, false);
    assert.deepEqual(getDeck().DYNASTY, {});
  });

  it('adds nothing when no card is selected', async () => {
    await showPreview(CARD, 30, '/api');

    assert.equal(await addSelectedToDeck(), false);
    assert.deepEqual(getDeck().DYNASTY, {});
  });
});
