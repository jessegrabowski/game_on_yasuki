// Choosing a deck in the room: one dialog lists the signed-in user's saved decks and offers a file
// instead, handing the choice back so the caller can load the deck's YAML into the room via
// LOAD_DECK. Built with the same createElement idiom as the deck dialog so it stays CSP-safe under
// style-src 'self'.

import { node } from './board.js';

// What the deck picker says in place of the saved decks when it cannot list them.
export const SIGN_IN_NOTICE = 'Sign in to choose from your saved decks.';
export const UNAVAILABLE_NOTICE = 'Saved decks are unavailable right now.';

// The signed-in user's decks (summary rows) as { decks, notice }. A player who is not signed in
// (401), and any other failure, get no decks and the notice to show instead.
export async function fetchMyDecks() {
  try {
    const res = await fetch('/api/me/decks');
    if (res.status === 401) return { decks: [], notice: SIGN_IN_NOTICE };
    if (!res.ok) return { decks: [], notice: UNAVAILABLE_NOTICE };
    return { decks: (await res.json()).decks, notice: null };
  } catch {
    return { decks: [], notice: UNAVAILABLE_NOTICE };
  }
}

// A shared deck's YAML rendering by slug, ready to feed LOAD_DECK, or null if it is gone.
export async function fetchDeckYaml(slug) {
  try {
    const res = await fetch(`/api/decks/${encodeURIComponent(slug)}`);
    if (!res.ok) return null;
    return (await res.json()).yaml;
  } catch {
    return null;
  }
}

// One-line label for a deck row: its name, clan when known, and dynasty/fate counts.
export function deckLabel(deck) {
  const counts = `${deck.dynasty_count ?? 0}D / ${deck.fate_count ?? 0}F`;
  return deck.clan ? `${deck.name} — ${deck.clan} (${counts})` : `${deck.name} (${counts})`;
}

// Open the deck picker over the room. Choosing a saved deck calls onPick(slug), and the file button
// calls onFile(), each then closing. A `notice` replaces the saved decks, leaving only the file.
// Returns { el, close }; closes on the overlay, the ×, or Escape.
export function openDeckPicker({ decks, notice = null, onPick, onFile, onClose }) {
  const overlay = node('div', 'deck-dialog-overlay');
  const modal = node('div', 'deck-dialog');

  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    document.removeEventListener?.('keydown', onKey);
    overlay.remove();
    onClose?.();
  };
  const onKey = (e) => {
    if (e.key === 'Escape') close();
  };

  const title = node('h2', 'deck-dialog-title', 'Choose a deck');
  const closeBtn = node('button', 'deck-dialog-close', '×');
  closeBtn.type = 'button';
  closeBtn.title = 'Close';
  closeBtn.addEventListener('click', close);
  const header = node('div', 'deck-dialog-header');
  header.append(title, closeBtn);

  const list = node('ul', 'deck-dialog-list');
  if (notice) {
    list.append(node('li', 'deck-dialog-empty', notice));
  } else if (decks.length === 0) {
    list.append(node('li', 'deck-dialog-empty', 'No saved decks yet — build one in the deck builder.'));
  } else {
    for (const deck of decks) {
      const li = node('li', 'deck-dialog-name', deckLabel(deck));
      li.dataset.slug = deck.slug;
      li.addEventListener('click', () => {
        onPick(deck.slug);
        close();
      });
      list.append(li);
    }
  }

  const fileButton = node('button', 'deck-dialog-btn', 'Load from file...');
  fileButton.type = 'button';
  fileButton.addEventListener('click', () => {
    onFile();
    close();
  });
  const footer = node('div', 'deck-dialog-footer');
  footer.append(fileButton);

  modal.append(header, list, footer);
  overlay.appendChild(modal);
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) close();
  });

  (document.querySelector('.room') ?? document.body).appendChild(overlay);
  document.addEventListener?.('keydown', onKey);
  return { el: overlay, close };
}
