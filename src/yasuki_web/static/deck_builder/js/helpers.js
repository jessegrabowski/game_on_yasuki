export const $ = (id) => document.getElementById(id);

export function esc(s) {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function displayName(card) {
  const title = card.extended_title || card.name;
  return card.is_unique ? '\u25C6 ' + title : title;
}

// Strip the unique marker (the \u25C6 displayName prepends) from a name, so a display string round-trips
// to the stored card name for lookup.
export function stripUnique(name) {
  return (name || '').replace(/^[\u25C6\u2022]\s*/, '');
}

// The key /cards/lookup returns a decklist line's card under: the name lowercased, then the line's
// set in brackets when it gives one. The set is what tells apart two cards that share a title.
export function lookupKey(name, setName) {
  const key = stripUnique(name).toLowerCase();
  return setName ? `${key} [${setName}]` : key;
}

// The deck-builder bucket a card belongs to: FATE, DYNASTY, or PRE_GAME (strongholds, senseis,
// anything not in the Fate or Dynasty deck). Derived from the card's `decks` array.
export function deckSide(card) {
  const decks = card.decks || [];
  if (decks.includes('Fate')) return 'FATE';
  if (decks.includes('Dynasty')) return 'DYNASTY';
  return 'PRE_GAME';
}

// Primary deck label for the card-list side tag (e.g. "Fate", "Dynasty", "Pre-Game").
export function primaryDeck(card) {
  return (card.decks || [])[0] || '';
}

export function pluralize(word) {
  const w = word.toLowerCase();
  let result;
  if (w.endsWith('y')) result = w.slice(0, -1) + 'ies';
  else if (w.endsWith('s') || w.endsWith('sh') || w.endsWith('ch') || w.endsWith('x') || w.endsWith('z'))
    result = w + 'es';
  else result = w + 's';
  if (word[0] === word[0].toUpperCase()) result = result[0].toUpperCase() + result.slice(1);
  return result;
}

export function debounce(fn, ms) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

// A function that runs async tasks no more than `limit` at a time, in the order they are given:
// `run(task)` resolves or rejects as `task()` does.
export function concurrencyLimit(limit) {
  const waiting = [];
  let running = 0;

  return async (task) => {
    if (running < limit) running++;
    else await new Promise((resolve) => waiting.push(resolve));
    try {
      return await task();
    } finally {
      // A waiting task takes this one's place, so the count stays as it is.
      if (waiting.length) waiting.shift()();
      else running--;
    }
  };
}

export function titleCase(s) {
  return s
    .toLowerCase()
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function scrollToSelected(containerId, selector) {
  const container = $(containerId);
  const item = container.querySelector(selector);
  if (item) item.scrollIntoView({ block: 'nearest' });
}
