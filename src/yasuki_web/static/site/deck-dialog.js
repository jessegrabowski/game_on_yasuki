// The search dialog for a deck, a discard or a banish pile: the cards top-first, filterable by card
// search, with a small preview of the selected one and buttons to take it. A deck (private) offers
// Pull to the battlefield, Discard, or Bottom, and a footer that can shuffle on close to
// re-randomize the order the search exposed. A discard or banish pile (public, anyone may search
// it) offers only Pull, and only from one's own pile (`canPull`). Built with createElement (no
// innerHTML, no inline styles) so it stays CSP-safe under the page's style-src 'self'. It stays
// open after a deal so several cards can be taken in one sitting; the dealt card leaves the list
// and the rest keep their order.

import {
  banishDest,
  deckDest,
  discardDest,
  listDropIndex,
  moveCardIntent,
  node,
  reorderPileIntent,
  shuffleIntent,
  UNPLACED_POSITION,
} from './board.js';
import { matches } from './search-eval.js';

const SIDE_LABELS = { FATE: 'Fate', DYNASTY: 'Dynasty' };
const SEARCH_DEBOUNCE_MS = 200;
const UNAVAILABLE = {
  predicate: { type: 'Nothing' },
  problems: ['Search is unavailable right now'],
  records: new Map(),
};

const getJson = async (url) => {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url} answered ${response.status}`);
  return response.json();
};

// The server parses a query into a predicate tree and serves each card's search record; the dialog
// evaluates the one against the other for the cards it holds.
const serverSearch = {
  parse: (text) => getJson(`/api/search/parse?q=${encodeURIComponent(text)}`),
  records: async (cardIds) => {
    const params = new URLSearchParams(cardIds.map((cardId) => ['card_id', cardId]));
    return (await getJson(`/api/search/records?${params}`)).records;
  },
};

// A card passes when its record satisfies the predicate. One without a record passes only a query
// that places no condition.
const passes = (filter, card) => {
  const record = filter.records.get(card.card_id);
  return record ? matches(filter.predicate, record) : filter.predicate == null;
};

// A predicate this client cannot evaluate, such as a type added on the server since the page
// loaded, would throw on every render, so it is caught once here and shown as unavailable.
function evaluable(filter, cards) {
  try {
    cards.forEach((card) => passes(filter, card));
    return filter;
  } catch (error) {
    console.error('deck search cannot evaluate the query', error);
    return UNAVAILABLE;
  }
}

const PILE_DESTS = { deck: deckDest, discard: discardDest, banish: banishDest };

// Open the dialog over the page. `cards` is top-first; `limit` caps the list to the top N (null =
// whole pile). `kind` is 'deck' (default), 'discard' or 'banish'; the last two trim to Pull-only
// with no shuffle. `canPull` gates the Pull button — false for an opponent's pile. `send` receives
// a room-less client message. `search` parses a query and fetches search records, and defaults to
// the server's (it's injectable for tests). Returns { el, close }. Closes on the overlay, the × or
// footer buttons, or Escape.
export function openDeckDialog({
  deck,
  cards,
  imgBase,
  limit = null,
  send,
  onClose,
  kind = 'deck',
  canPull = true,
  search = serverSearch,
}) {
  const isPublicPile = kind !== 'deck';
  // Reordering writes to the pile, so it's offered only on one's own — always for a deck (its search
  // is owner-only), and for a public pile when `canPull` says it's the viewer's. The target is the
  // pile's own dest, and the reorder index is the top-first slot the dialog shows.
  const canReorder = isPublicPile ? canPull : true;
  const pileDest = PILE_DESTS[kind](deck.owner, deck.side);
  // The working list, capped to the chosen limit and kept top-first; a pulled card is spliced out.
  let pool = (cards ?? []).slice(0, limit ?? (cards ?? []).length);
  let query = '';
  // The applied search: its predicate, its problems, and the records it is evaluated on. Null shows
  // the whole pool. It lags `query` while a search is in flight, and dealing waits for it, since the
  // list on screen is then not the list the box describes.
  let filter = null;
  let appliedQuery = '';
  const pending = () => query !== appliedQuery;
  let latestSearch = 0;
  let debounce;
  let recordsRequest = null;
  let selectedId = pool[0]?.id ?? null;

  const overlay = node('div', 'deck-dialog-overlay');
  const modal = node('div', 'deck-dialog');

  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    clearTimeout(debounce);
    document.removeEventListener?.('keydown', onKey);
    overlay.remove();
    onClose?.();
  };
  const onKey = (e) => {
    if (e.key === 'Escape') close();
  };

  const title = node('h2', 'deck-dialog-title');
  const closeBtn = node('button', 'deck-dialog-close', '×');
  closeBtn.type = 'button';
  closeBtn.title = 'Close';
  closeBtn.addEventListener('click', close);
  const header = node('div', 'deck-dialog-header');
  header.append(title, closeBtn);

  const filterInput = node('input', 'deck-dialog-filter');
  filterInput.type = 'text';
  filterInput.placeholder = 'Search, e.g. doji or t:personality force>2';
  filterInput.addEventListener('input', () => {
    const wasEmpty = !query;
    query = filterInput.value.trim();
    clearTimeout(debounce);
    if (query) {
      debounce = setTimeout(() => applySearch(query), SEARCH_DEBOUNCE_MS);
    } else {
      latestSearch += 1; // an emptied box outranks any search still in flight
      filter = null;
      appliedQuery = '';
    }
    // The rows change only when the box empties or reordering stops at its first keystroke.
    if (wasEmpty || !query) renderList();
    else renderPending();
  });

  // The pool only shrinks, so the records of the cards it opened with cover every later search. A
  // failed request is dropped so the next search retries it. A hidden card carries no card_id.
  const poolCardIds = () =>
    [...new Set(pool.map((card) => card.card_id).filter((cardId) => cardId != null))];
  const poolRecords = () => {
    recordsRequest ??= search
      .records(poolCardIds())
      .then((records) => new Map(records.map((record) => [record.card_id, record])))
      .catch((error) => {
        recordsRequest = null;
        throw error;
      });
    return recordsRequest;
  };

  async function applySearch(text) {
    const seq = ++latestSearch;
    const next = await Promise.all([search.parse(text), poolRecords()])
      .then(([parsed, records]) => ({ ...parsed, records }))
      .catch((error) => {
        console.error('deck search failed', error);
        return UNAVAILABLE;
      });
    if (seq !== latestSearch || closed) return; // a newer search, or an emptied box, owns the list
    filter = evaluable(next, pool);
    appliedQuery = text;
    renderList();
  }

  const list = node('ul', 'deck-dialog-list');
  const previewImg = node('img', 'deck-dialog-preview-img');

  // Pull deals the card to the battlefield via the unplaced sentinel, which the client routes to
  // the fate or dynasty side; Discard and Bottom (deck only) use plain destinations. Each deal
  // removes the card from the list and keeps the dialog open. A public pile offers Pull alone,
  // gated by `canPull`.
  const dealActions = isPublicPile
    ? [{ label: 'Pull', dest: { kind: 'battlefield' }, position: UNPLACED_POSITION, enabled: canPull }]
    : [
        { label: 'Pull', dest: { kind: 'battlefield' }, position: UNPLACED_POSITION },
        { label: 'Discard', dest: discardDest(deck.owner, deck.side) },
        { label: 'Bottom', dest: deckDest(deck.owner, deck.side), toBottom: true },
      ];
  const dealButtons = dealActions.map((action) => {
    const btn = node('button', 'deck-dialog-deal', action.label);
    btn.type = 'button';
    btn.addEventListener('click', () =>
      deal((id) => moveCardIntent(id, action.dest, action.position ?? null, action.toBottom ?? false)),
    );
    return { btn, enabled: action.enabled !== false };
  });
  const preview = node('div', 'deck-dialog-preview');
  preview.append(previewImg, ...dealButtons.map((d) => d.btn));
  const body = node('div', 'deck-dialog-body');
  body.append(list, preview);

  const footerClose = node('button', 'deck-dialog-btn', 'Close');
  footerClose.type = 'button';
  footerClose.addEventListener('click', close);
  const footer = node('div', 'deck-dialog-footer');
  footer.append(footerClose);
  // Only a deck re-randomizes on close; a public pile has no hidden order to restore.
  if (!isPublicPile) {
    const footerShuffle = node('button', 'deck-dialog-btn', 'Close and shuffle');
    footerShuffle.type = 'button';
    footerShuffle.addEventListener('click', () => {
      send(shuffleIntent(deck.owner, deck.side));
      close();
    });
    footer.append(footerShuffle);
  }

  modal.append(header, filterInput, body, footer);
  overlay.appendChild(modal);
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) close();
  });

  const visible = () => (filter ? pool.filter((card) => passes(filter, card)) : pool);

  // Drag-to-reorder the pile, offered only on the full (unfiltered) list of one's own pile. The
  // dragged row follows the pointer slot-by-slot; on release the new top-first index is sent and the
  // pool is reordered to match. listDropIndex gives the slot among the other rows.
  let reorderId = null;
  let reorderMoved = false;
  const reorderable = () => canReorder && !query;
  const onReorderMove = (e) => {
    reorderMoved = true;
    const item = [...list.children].find((li) => li.dataset.cardId === reorderId);
    if (!item) return;
    const others = [...list.children].filter((li) => li !== item);
    list.insertBefore(item, others[listDropIndex(list, e.clientY, reorderId)] ?? null);
  };
  const onReorderEnd = (e) => {
    document.removeEventListener?.('pointermove', onReorderMove);
    document.removeEventListener?.('pointerup', onReorderEnd);
    const id = reorderId;
    const moved = reorderMoved;
    reorderId = null;
    reorderMoved = false;
    // A press without a drag is a plain click; bail untouched so the row's click handler can still
    // select the card — rebuilding here would detach the <li> before the click lands.
    if (id == null || !moved) return;
    const from = pool.findIndex((card) => card.id === id);
    const index = listDropIndex(list, e.clientY, id);
    if (from < 0 || index === from) return renderList(); // dragged back to its slot — restore the order
    const [card] = pool.splice(from, 1);
    pool.splice(index, 0, card);
    send(reorderPileIntent(pileDest, id, index));
    renderList();
  };
  const startReorder = (id) => {
    reorderId = id;
    reorderMoved = false;
    document.addEventListener?.('pointermove', onReorderMove);
    document.addEventListener?.('pointerup', onReorderEnd);
  };

  function renderTitle() {
    const side = SIDE_LABELS[deck.side] ?? deck.side ?? '';
    title.textContent = `${side} ${kind} — ${pool.length} cards`.trim();
  }

  function renderList() {
    const cards = visible();
    if (!cards.some((card) => card.id === selectedId)) selectedId = cards[0]?.id ?? null;
    const problems = filter?.problems?.length
      ? [node('li', 'deck-dialog-problems', filter.problems.join('. '))]
      : [];
    list.replaceChildren(
      ...problems,
      ...cards.map((card) => {
        const li = node('li', 'deck-dialog-name', card.name ?? '');
        li.dataset.cardId = card.id;
        if (card.id === selectedId) li.classList.add('selected');
        li.addEventListener('click', () => {
          selectedId = card.id;
          renderList();
        });
        if (reorderable()) {
          li.classList.add('reorderable');
          li.addEventListener('pointerdown', () => startReorder(card.id));
        }
        return li;
      }),
    );
    renderPreview();
  }

  function renderPreview() {
    const selectedCard = pool.find((card) => card.id === selectedId);
    if (selectedCard?.img) {
      previewImg.src = `${imgBase}/${selectedCard.img}`;
      previewImg.alt = selectedCard.name ?? '';
    } else {
      previewImg.removeAttribute('src');
    }
    previewImg.classList.toggle('is-empty', !selectedCard?.img);
    renderPending();
  }

  function renderPending() {
    const hasSelection = pool.some((card) => card.id === selectedId);
    list.classList.toggle('is-pending', pending());
    for (const { btn, enabled } of dealButtons) btn.disabled = !enabled || !hasSelection || pending();
  }

  function deal(makeIntent) {
    if (!selectedId) return;
    send(makeIntent(selectedId));
    const idx = pool.findIndex((card) => card.id === selectedId);
    if (idx >= 0) pool.splice(idx, 1);
    // Keep the reading position: select whatever card slid into the dealt one's slot, else the last.
    selectedId = pool[Math.min(idx, pool.length - 1)]?.id ?? null;
    renderTitle();
    renderList();
  }

  // Mount inside `.room`, not the document body: the board's color palette (--r-panel, --r-gold, …)
  // is scoped to `.room`, so an overlay outside it would render unstyled and let cards show through.
  (document.querySelector('.room') ?? document.body).appendChild(overlay);
  document.addEventListener?.('keydown', onKey);
  filterInput.focus?.();
  renderTitle();
  renderList();
  return { el: overlay, close };
}
