// Shared battlefield rendering and interaction for a play room. Cards are absolutely-positioned DOM
// elements built via createElement/CSSOM rather than innerHTML: the page CSP (style-src 'self')
// blocks inline style attributes, and property assignment needs no manual escaping.

import { buildCompositeDataURL, loadArtLayout } from '../deck_builder/js/art.js';
import { reconcile } from './reconcile.js';
import { buildAvatarElement } from './avatar.js';
import { chanceOfAtLeastOne } from './probability.js';
import { fallbackSrc } from './card-common.js';

export function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text != null) el.textContent = text;
  return el;
}

// A decorative, alt-less back image that fills its parent card or pile tile.
function backImage(src, className) {
  const img = node('img', className);
  img.src = src;
  img.alt = '';
  return img;
}

// The generic card back to draw per card side while a card is face-down, as absolute image URLs.
// Empty until the lobby loads /api/card-backs; an unset side falls back to the CSS gradient.
let backArt = {};

export function setBackArt(map) {
  backArt = map ?? {};
}

// Map the /api/card-backs payload ({deck: {era: path}}) to a back-image lookup as absolute URLs. A
// face-down card's era is itself hidden, so each deck side gets one canonical generic back; strongholds
// use the dynasty back (they are dynasty-side permanents, never tokens), and spawned tokens — keyed
// under TOKEN — use the dynasty token back.
export function backArtBySide(backs, imgBase) {
  const url = (path) => (path ? `${imgBase}/${path}` : undefined);
  return {
    FATE: url(backs?.Fate?.new),
    DYNASTY: url(backs?.Dynasty?.new),
    STRONGHOLD: url(backs?.Dynasty?.new),
    TOKEN: url(backs?.Dynasty?.token),
  };
}

// The back to draw for a face-down card: the token back for a spawned token (the server ids these
// "spawn-…"), otherwise the generic back for the card's side.
function backFor(card) {
  return card.id?.startsWith('spawn-') ? backArt.TOKEN : backArt[card.side];
}

// The placeholder art for a face-up card whose print has no scanned image (e.g. a freshly minted
// token): the type-default generic frame, or the card back as a last resort.
function fallbackArt(card, imgBase) {
  const byType = fallbackSrc({ types: card.card_type ? [card.card_type] : [] }, imgBase);
  return byType || backFor(card) || null;
}

const showsBack = (card) => card.hidden || (card.face_up === false && !(card.peeked || card.shown));

// Show a card's face: its front art, or — while face-down — the generic back for its side. A hidden
// stub carries no front, and a face-down card draws its back too — unless this viewer has been let in
// to identify it (their own peek, or the owner showing it to them), in which case the redaction sends
// the front and we draw it, with the peek/show cue riding as a class. No back art loaded falls back to
// the CSS gradient.
function applyFace(el, card, imgBase) {
  if (showsBack(card)) {
    el.classList.add('face-down');
    const back = backFor(card);
    if (back) el.appendChild(backImage(back));
    return;
  }
  const img = document.createElement('img');
  const fallback = fallbackArt(card, imgBase);
  // A face-up card with no scanned art (a minted token) would otherwise request "<base>/null"; serve
  // the placeholder up front, and let a 404 on a present-but-unscanned print fall back to it too.
  if (card.img) {
    img.src = `${imgBase}/${card.img}`;
    if (fallback) {
      img.onerror = () => {
        img.onerror = null;
        img.src = fallback;
      };
    }
  } else {
    img.src = fallback || '';
  }
  img.alt = card.name;
  el.appendChild(img);
  if (card.art) swapArt(img, card, imgBase);
  // A note rides any face-up card (battlefield or a public discard); textContent keeps it CSP-safe.
  if (card.note) el.appendChild(node('div', 'card-note', card.note));
}

export const WEALTH = 'wealth';
const HOTOTOGITSU = 'hototogitsu_experienced';
// The highest Gold coin the rulebook icons draw. A larger tally is shown as several coins summing to it.
const MAX_COIN = 10;

// The coin values that show `count` tokens: one coin up to MAX_COIN, then as many full coins as needed
// with the remainder last.
export function coinValues(count) {
  const values = Array(Math.floor(count / MAX_COIN)).fill(MAX_COIN);
  if (count % MAX_COIN) values.push(count % MAX_COIN);
  return values;
}

const wealthOf = (card) => card?.counters?.[WEALTH] ?? 0;

// The coin overlay each card element currently carries, so a tally change swaps only the overlay and
// leaves the face (and its cached art-swap composite) alone.
const coinOverlays = new WeakMap();

// Draw the card's Wealth over its face, replacing any earlier overlay. A face the viewer sees as a
// back carries none.
function patchCoins(el, card) {
  coinOverlays.get(el)?.remove();
  coinOverlays.delete(el);
  const count = wealthOf(card);
  if (count === 0 || showsBack(card)) return;
  const coins = wealthCoins(count);
  el.appendChild(coins);
  coinOverlays.set(el, coins);
}

// The card's Wealth tokens, drawn as the Gold coin the card text prints, carrying their number.
function wealthCoins(count) {
  const coins = node('div', 'wealth-coins');
  coins.title = `${count} Wealth token${count === 1 ? '' : 's'}`;
  for (const value of coinValues(count)) {
    const coin = node('img', 'wealth-coin');
    coin.src = `/images/rulebook_icons/g${value}.webp`;
    coin.alt = '';
    coins.appendChild(coin);
  }
  return coins;
}

// The art-swap spec the deck-builder canvas consumes, assembled from a card's own print (the
// recipient) and the snapshot's `art` donor payload.
export function artSpec(card) {
  const art = card.art;
  return {
    recipientImagePath: card.img,
    recipientEra: art.era,
    recipientLayout: art.layout,
    recipientKeywords: art.keywords,
    donorImagePath: art.donor_img,
    donorEra: art.donor_era,
    donorLayout: art.donor_layout,
  };
}

// Recomposites of borrowed art are expensive (two image loads + a canvas), so cache each by recipe
// across the many SNAPSHOT re-renders that rebuild the same cards.
const artComposites = new Map();

// Swap a card's borrowed art in over its base print once the canvas composite is ready, reusing the
// cached build for repeat renders. The base print stays if compositing fails (e.g. art not yet
// CORS-served) — best-effort, never blocking the render.
async function swapArt(img, card, imgBase) {
  const spec = artSpec(card);
  const key = [
    spec.recipientImagePath,
    spec.donorImagePath,
    spec.recipientEra,
    spec.recipientLayout,
    spec.donorEra,
    spec.donorLayout,
  ].join('|');
  let composite = artComposites.get(key);
  if (!composite) {
    composite = loadArtLayout((url) => fetch(url).then((r) => r.json())).then(() =>
      buildCompositeDataURL(spec, imgBase),
    );
    artComposites.set(key, composite);
  }
  try {
    img.src = await composite;
  } catch {
    artComposites.delete(key); // let a later render retry once the source art is reachable
  }
}

// Stamp the card state the context menu reads back off the DOM: identity, side, owner for routing
// "Send to…" intents and controller for gating them, the token flag that gates the "Remove" item, and
// the flags whose toggle label depends on the current value. A hidden stub carries only id + side, so
// its other fields stay empty.
function tagCard(el, card) {
  el.dataset.cardId = card.id;
  el.dataset.printedId = card.card_id ?? '';
  el.dataset.cardType = card.card_type ?? '';
  el.dataset.bowed = card.bowed ? '1' : '';
  el.dataset.dishonorable = card.dishonorable ? '1' : '';
  el.dataset.side = card.side ?? '';
  el.dataset.owner = card.owner ?? '';
  // Only a card's controller may act on it, and a card its owner controls is sent without one.
  el.dataset.controller = card.controller ?? card.owner ?? '';
  el.dataset.hidden = card.hidden ? '1' : '';
  el.dataset.faceUp = card.face_up ? '1' : '';
  el.dataset.token = card.token ? '1' : '';
  // shown: the card is public-facing (the menu offers "Stop showing"); peeked: this viewer sees it
  // only through their own private peek (rendered at reduced opacity, the menu offers "Stop peeking").
  el.dataset.shown = card.shown ? '1' : '';
  // Intent ops this card refuses, so the menu can leave them off. Comma-joined for the
  // dataset, which holds strings only.
  el.dataset.locked = (card.locked ?? []).join(',');
  el.dataset.peeked = card.peeked ? '1' : '';
  el.dataset.note = card.note ?? '';
  // name and img let the menu duplicate a card as a token; a hidden stub the viewer can't see carries
  // neither, so the duplicate option is gated on the card being face-up anyway.
  el.dataset.name = card.name ?? '';
  el.dataset.img = card.img ?? '';
  // The tokens this card can create (id + name), for the per-card "Create" menu items.
  el.dataset.creates = card.creates ? JSON.stringify(card.creates) : '';
  // The counters this card puts on cards in play, for the "Add ... token" item, and the Wealth it holds,
  // for the "Remove Wealth token" item.
  el.dataset.grants = (card.grants ?? []).join(',');
  el.dataset.wealth = String(wealthOf(card));
  // pregame (stronghold/sensei/wind) cards are setup pieces tied to a seat — they cannot change hands.
  el.dataset.pregame = card.pregame ? '1' : '';
  el.dataset.doubleFaced = card.back_card_id ? '1' : '';
  // attached: this card rides behind a parent (set client-side by layoutAttachments); gates "Detach".
  el.dataset.attached = card.attached ? '1' : '';
  // The card-target parent this card is glued behind, so a battlefield drag can carry the stack.
  el.dataset.attachParent = card.attachParent ?? '';
}

// Every field of a serialized card whose change must re-patch its element, mirroring snapshot.py
// `_card` plus the battlefield x/y. `id` and `card_id` are excluded: a card's identity never changes.
// Exported so the reconcile diff and the shape-drift guard key off the same list.
export const CARD_FIELDS = [
  'name', 'img', 'card_type', 'side', 'owner', 'pregame', 'token', 'bowed', 'face_up', 'dishonorable',
  'shown', 'peeked', 'hidden', 'back_card_id', 'showing_back', 'art', 'note', 'creates', 'counters',
  'grants', 'x', 'y', 'attached', 'attachParent',
];

// Fields that change a card's drawn face (front/back image, peek/show disclosure, note); when none of
// these moved, a re-patch keeps the existing <img> and its cached art-swap composite.
const FACE_FIELDS = ['hidden', 'face_up', 'peeked', 'shown', 'img', 'name', 'side', 'art', 'note'];

function faceChanged(prev, view) {
  return FACE_FIELDS.some((field) =>
    field === 'art'
      ? JSON.stringify(prev.art ?? null) !== JSON.stringify(view.art ?? null)
      : prev[field] !== view[field],
  );
}

// Apply a card's full visual state to its element, idempotently. `prev` is the view the element last
// held (null on first build); given it, the face is rebuilt only when a face field changed, so an
// unchanged card keeps its image across renders. A battlefield card carries an x; a zone card
// (hand/province/pile) does not and stays flow-positioned.
export function patchCard(el, view, prev, imgBase) {
  // Drop transient drag-hide: a ghost-moved source is hidden while its ghost follows the pointer, and
  // a drop back into its own zone re-patches that same reused node, which would otherwise stay hidden.
  el.style.visibility = '';
  el.classList.toggle('bowed', !!view.bowed);
  el.classList.toggle('dishonorable', !!view.dishonorable);
  el.classList.toggle('shown', !!view.shown);
  el.classList.toggle('peeked', !!view.peeked);
  tagCard(el, view);
  if (view.x !== undefined) {
    el.style.left = `${view.x}px`;
    el.style.top = `${view.y}px`;
  }
  if (!prev || faceChanged(prev, view)) {
    el.replaceChildren();
    applyFace(el, view, imgBase);
    patchCoins(el, view);
  } else if (wealthOf(prev) !== wealthOf(view)) {
    patchCoins(el, view);
  }
}

// A card laid out in a zone (hand, province, pile) — flow-positioned, no x/y.
function zoneCard(card, imgBase) {
  const el = node('div', 'zone-card');
  patchCard(el, card, null, imgBase);
  return el;
}

// Per-container reconcile state: a card keeps its element across the snapshots that re-render its
// container, so an in-flight art-swap (and, on the battlefield, the selection outline) survive
// instead of being rebuilt. Keyed weakly by the container so it clears if the container is discarded.
const cardRegistries = new WeakMap();

// Reconcile a flat card list into `container`. A new card is a bare element that patchCard fills;
// `cardClass` is 'board-card' (absolute) or 'zone-card' (flow).
function renderCards(container, cards, imgBase, cardClass) {
  let registry = cardRegistries.get(container);
  if (!registry) {
    registry = new Map();
    cardRegistries.set(container, registry);
  }
  reconcile(container, cards, registry, {
    create: () => node('div', cardClass),
    patch: (el, view, prev) => patchCard(el, view, prev, imgBase),
  });
}

export function renderBoard(boardEl, cards, imgBase) {
  renderCards(boardEl, cards, imgBase, 'board-card');
}

// A card-sized pile (deck or discard) showing its top card or a back, with a count overlaid.
// A deck carries owner/side so a double-click can draw from it.
function pile(label, count, topCard, imgBase, deck) {
  const tile = node('div', deck ? 'pile deck' : 'pile');
  if (deck) {
    tile.dataset.zone = 'deck';
    tile.dataset.owner = deck.owner;
    tile.dataset.side = deck.side;
  }
  if (topCard) {
    tile.append(zoneCard(topCard, imgBase));
  } else if (deck && count > 0) {
    // A non-empty deck shows its side's card back; the gradient stands in until the backs load.
    const back = backArt[deck.side];
    if (back) tile.append(backImage(back, 'pile-back'));
    else tile.classList.add('is-back');
  }
  tile.append(node('span', 'pile-count', String(count)), node('span', 'pile-label', label));
  return tile;
}

// A seat's `side` ('fate' or 'dynasty') discard pile as a drop zone showing its top (public) card
// and count, plus a badge counting the same side's banish pile, which has no place of its own on
// the table. The badge shows only when non-zero.
function discard(zone, owner, side, imgBase) {
  const cards = zone(`${side}_discard`);
  const banishedCount = zone(`${side}_banish`).length;
  const tile = pile('Discard', cards.length, cards.at(-1), imgBase);
  tile.dataset.zone = 'discard';
  tile.dataset.owner = owner;
  tile.dataset.role = `${side}_discard`;
  if (banishedCount > 0) {
    const badge = node('span', 'pile-banished', String(banishedCount));
    badge.title = `${banishedCount} banished`;
    tile.append(badge);
  }
  return tile;
}

// A seat's persistent tableau frame: the three layout columns plus a registry of province slots,
// built once per container so the province slots — and the cards reconciled into them — keep their
// elements across renders.
const tableauFrames = new WeakMap();

function tableauFrame(container) {
  let frame = tableauFrames.get(container);
  if (!frame) {
    frame = {
      left: node('div', 'tableau-decks'),
      provinces: node('div', 'provinces'),
      right: node('div', 'tableau-decks'),
      slots: new Map(), // province key -> { el, view }, reconciled into `provinces`
    };
    container.replaceChildren(frame.left, frame.provinces, frame.right);
    tableauFrames.set(container, frame);
  }
  return frame;
}

// A seat's tableau laid out like the desktop table: dynasty deck + discard at the left, the four
// provinces in the center, fate discard + deck at the right. The stronghold/sensei/wind are not part
// of the tableau — they are loose battlefield cards the client lays out by the dynasty discard (see
// placeUnplacedCards). Decks and discards are piles — a count plus an at-most-one shown card, not a
// card list — so they are rebuilt cheaply each render; the provinces are card-list zones, reconciled.
export function renderTableau(container, seatName, snapshot, imgBase) {
  const zones = snapshot.zones ?? {};
  const decks = snapshot.decks ?? {};
  const zone = (role) => zones[`${seatName}:${role}`] ?? [];
  const deck = (side) => decks[`${seatName}:${side}`] ?? { count: 0, top: null };
  const frame = tableauFrame(container);

  const dynasty = deck('dynasty');
  frame.left.replaceChildren(
    pile('Dynasty', dynasty.count, dynasty.top, imgBase, { owner: seatName, side: 'DYNASTY' }),
    discard(zone, seatName, 'dynasty', imgBase),
  );

  const fate = deck('fate');
  frame.right.replaceChildren(
    discard(zone, seatName, 'fate', imgBase),
    pile('Fate', fate.count, fate.top, imgBase, { owner: seatName, side: 'FATE' }),
  );

  renderProvinces(frame, seatName, zones, imgBase);
}

// Reconcile the province slots (keyed by zone key) into the persistent provinces column, then
// reconcile each slot's cards (keyed by id) so a province card keeps its element across renders.
function renderProvinces(frame, seatName, zones, imgBase) {
  const keys = Object.keys(zones)
    .filter((key) => key.startsWith(`${seatName}:province:`));
  const slotViews = keys.map((key) => ({ id: key, idx: key.split(':')[2] }));
  reconcile(frame.provinces, slotViews, frame.slots, {
    create: (slot) => {
      const el = node('div', 'province');
      el.dataset.zone = 'province';
      el.dataset.owner = seatName;
      el.dataset.idx = slot.idx;
      return el;
    },
    patch: () => {}, // slot dataset is fixed at creation
  });
  for (const key of keys) {
    renderCards(frame.slots.get(key).el, zones[key], imgBase, 'zone-card');
  }
}

// A seat's hand as a strip of full-size cards.
export function renderHand(container, cards, imgBase) {
  renderCards(container, cards ?? [], imgBase, 'zone-card');
}

// A seat's identity: avatar, name, and current honor. `editable` marks the honor with the local
// seat's editable cue; the opponent's gets the read-only cue instead.
export function renderPanel(container, info, { editable = false, imgBase } = {}) {
  const avatar = buildAvatarElement(info, imgBase, { className: 'avatar', name: info.name });
  const meta = node('div', 'panel-meta');
  const honor = node('span', 'panel-honor', String(info.honor ?? 0));
  honor.classList.add(editable ? 'is-editable' : 'read-only');
  meta.append(node('span', 'panel-name', info.name ?? ''), honor);
  container.replaceChildren(avatar, meta);
  container.classList.toggle('is-away', info.connected === false);
}

const HIGHLIGHT_MS = 1200;

// Briefly flash the board card a log link points at. A no-op if the card is not on the board.
export function highlightCard(boardEl, cardId) {
  const el = boardEl.querySelector(`[data-card-id="${CSS.escape(cardId)}"]`);
  if (!el) return;
  el.classList.add('highlight');
  setTimeout(() => el.classList.remove('highlight'), HIGHLIGHT_MS);
}

// Client messages, with `room` injected by the caller. Every card action is a game intent; spawn and
// remove are SPAWN_CARD/REMOVE_CARD intents (the server mints the spawn's card id). A spawn names one
// source — a creatable token (token_id), an in-play card to duplicate (source_card_id), or a database
// card the search dialog picked (print_card_id) — and the server copies it as a fresh public token.
export const intentMessage = (intent) => ({ type: 'INTENT', intent });
export const removeMessage = (id) => intentMessage({ op: 'REMOVE_CARD', card_id: id });

// Not an intent: taking the Favor is a sweep of every seat's proxy plus a spawn, which the
// server does as one step so two clients claiming it at once cannot both end up holding it.
export const takeFavorMessage = () => ({ type: 'TAKE_FAVOR' });

// Not an intent either: pointing cards at a card changes nothing on the table, so the server only
// broadcasts it for every client to draw and logs it.
export const targetMessage = (sources, target) => ({ type: 'TARGET', target: { sources, target } });

// Not an intent: a count reads the table and changes nothing, so the server only logs its printed
// total of `stat` (FORCE or GOLD) over the selected cards.
export const countMessage = (stat, cardIds) => ({
  type: 'COUNT',
  count: { stat, card_ids: cardIds },
});

// A spawn drops down-right of its source card so it doesn't hide it; this is its canonical position.
const DUPLICATE_OFFSET_PX = 18;
const droppedPosition = (el, toCanon) => {
  const left = (parseFloat(el.style.left) || 0) + DUPLICATE_OFFSET_PX;
  const top = (parseFloat(el.style.top) || 0) + DUPLICATE_OFFSET_PX;
  const pos = toCanon(left, top);
  return [pos.x, pos.y];
};

// Duplicate a face-up battlefield card: the server copies that in-play card (a full first-class card,
// not a name/image stub) as a fresh public token and mints the new id.
export const duplicateMessage = (el, toCanon) =>
  intentMessage({
    op: 'SPAWN_CARD',
    source_card_id: el.dataset.cardId,
    position: droppedPosition(el, toCanon),
  });

// Create one of the tokens this card makes (the context-menu "Create …" items). The server resolves
// `token_id` against the deck's pre-loaded token templates and spawns a full card at `position`.
export const createTokenMessage = (tokenId, position) =>
  intentMessage({ op: 'SPAWN_CARD', token_id: tokenId, position });

export const moveIntent = (id, x, y) => intentMessage({ op: 'SET_CARD_POS', card_id: id, x, y });
// Reposition a whole group in one message; sending one SET_CARD_POS per member instead would
// multiply the wire rate by the group size and trip the server's per-connection throttle.
export const moveGroupIntent = (moves) => intentMessage({ op: 'SET_CARD_POSITIONS', moves });
// The flag ops apply to a whole batch atomically; each builder takes one id or an array of them.
export const flipIntent = (ids) => intentMessage({ op: 'FLIP', card_ids: [].concat(ids) });
// BOW and UNBOW are distinct ops, so the toggle picks whichever one actually changes the card.
export const bowIntent = (ids, bowed) =>
  intentMessage({ op: bowed ? 'UNBOW' : 'BOW', card_ids: [].concat(ids) });
export const unbowIntent = (ids) => intentMessage({ op: 'UNBOW', card_ids: [].concat(ids) });
export const dishonorIntent = (ids, dishonorable) =>
  intentMessage({ op: dishonorable ? 'REHONOR' : 'DISHONOR', card_ids: [].concat(ids) });
// Show/peek act on a single card: show is owner-gated (reveal your own card to your opponent), peek
// is not (any player may privately peek any card). Each carries one card id, not a batch.
// Cap a note's length; mirror schemas.py IntentEnvelope.text, which the server rejects beyond.
export const NOTE_MAX = 200;
// Set (or clear, with an empty note) a card's free-text annotation.
export const setNoteIntent = (id, note) =>
  intentMessage({ op: 'SET_NOTE', card_id: id, text: note });
export const showIntent = (id) => intentMessage({ op: 'SHOW', card_id: id });
export const unshowIntent = (id) => intentMessage({ op: 'UNSHOW', card_id: id });
export const peekIntent = (id) => intentMessage({ op: 'PEEK', card_id: id });
export const unpeekIntent = (id) => intentMessage({ op: 'UNPEEK', card_id: id });
// Hand a card to the opponent: the server records the other seat as its controller. Ownership
// never changes, so the card still returns to its owner's pile when it leaves play.
export const giveControlIntent = (id) => intentMessage({ op: 'GIVE_CONTROL', card_id: id });
// Attach a battlefield card to a parent (another card or a province) so it rides behind it. `to` is
// {kind:'card', card_id} or {kind:'zone', zone:{owner, role:'province', idx}}, matching the server's
// attach-target decode. Detach breaks a card's own attachment in place.
export const attachIntent = (id, to) => intentMessage({ op: 'ATTACH', card_id: id, to });
export const detachIntent = (id) => intentMessage({ op: 'DETACH', card_id: id });
// Turn a double-faced card (a flip stronghold) to its other printed face.
export const flipFaceIntent = (ids) => intentMessage({ op: 'FLIP_FACE', card_ids: [].concat(ids) });
// The flip a card wants: a double-faced card turns its printed face, anything else front↔deck-back.
const flipIntentFor = (doubleFaced, ids) => (doubleFaced ? flipFaceIntent(ids) : flipIntent(ids));
// A card the viewer currently sees as a back: an explicit hidden stub, or simply face-down.
const isFaceDown = (el) => el.dataset.hidden === '1' || el.dataset.faceUp !== '1';
// Whether a keystroke is the user typing into a field, where board hotkeys must stay out of the way.
const isTypingTarget = (el) =>
  !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable);
// Draw the top card of a seat's deck; the server routes it (fate → hand, dynasty → province).
export const drawIntent = (owner, side) => intentMessage({ op: 'DRAW', deck: { owner, side } });
// Randomizers (shuffle, coin, die) carry no seed: the server draws it from the acting seat's
// stream, so the outcome is not the client's to choose. The opponent only learns that a shuffle
// happened.
export const shuffleIntent = (owner, side) =>
  intentMessage({ op: 'SHUFFLE', deck: { owner, side } });
export const flipDeckTopIntent = (owner, side) =>
  intentMessage({ op: 'FLIP_DECK_TOP', deck: { owner, side } });
// The server announces the same heads/tails or face to both seats without changing anything on the
// table.
export const coinFlipIntent = () => intentMessage({ op: 'FLIP_COIN' });
export const DIE_SIDES = 6;
// The fewest sides the server's RollDice accepts; the chooser guards against sending less.
export const MIN_DIE_SIDES = 2;
export const diceRollIntent = (sides = DIE_SIDES) =>
  intentMessage({ op: 'ROLL_DICE', value: sides });
// Reveal the deck to its owner: `value` carries the top-N count to log (null for a whole-deck search).
export const searchDeckIntent = (owner, side, value = null) =>
  intentMessage({ op: 'SEARCH_DECK', deck: { owner, side }, value });
// Bring a battlefield card to the top of the z-stack server-side, persisting a select-without-move.
export const raiseIntent = (id) => intentMessage({ op: 'RAISE', card_id: id });
// Move a seat's hidden deck top to a destination, keyed by the deck (its top carries no card id).
export const moveDeckTopIntent = (deck, to, position = null) =>
  intentMessage({ op: 'MOVE_DECK_TOP', deck, to, position });
const provinceZone = (owner, idx) => ({ owner, role: 'province', idx });
export const fillProvinceIntent = (owner, idx) =>
  intentMessage({ op: 'FILL_PROVINCE', zone: provinceZone(owner, idx) });
export const destroyProvinceIntent = (owner, idx) =>
  intentMessage({ op: 'DESTROY_PROVINCE', zone: provinceZone(owner, idx) });
export const discardProvinceIntent = (owner, idx) =>
  intentMessage({ op: 'DISCARD_PROVINCE', zone: provinceZone(owner, idx) });
export const createProvinceIntent = () => intentMessage({ op: 'CREATE_PROVINCE' });
// Move a card to a zone/deck/battlefield destination (position set only for the battlefield;
// to_bottom only for a deck, sliding the card under it instead of onto the top).
export const moveCardIntent = (id, to, position = null, toBottom = false, index = null) =>
  intentMessage({
    op: 'MOVE_CARD',
    card_id: id,
    to,
    position,
    ...(toBottom ? { to_bottom: true } : {}),
    ...(index == null ? {} : { value: index }),
  });
// Play a hand card onto the battlefield face down at `position`: the server lays it face down as it
// lands and privately peeks it back to you, so you keep sight of your own card (focusing in a duel)
// while the opponent sees only a back. Reveal it later by flipping it face up.
export const playFaceDownIntent = (id, position) =>
  intentMessage({ op: 'MOVE_CARD', card_id: id, to: { kind: 'battlefield' }, position, face_down: true });
// Move a card already in the owner's hand to slot `index`, reordering the hand.
export const reorderHandIntent = (id, index) =>
  intentMessage({ op: 'REORDER_HAND', card_id: id, value: index });
// Move a card within the owner's own deck or discard to top-first slot `index`, reordering the pile.
// `pile` is a deckDest/discardDest target.
export const reorderPileIntent = (pile, id, index) =>
  intentMessage({ op: 'REORDER_PILE', to: pile, card_id: id, value: index });
// Negative-sentinel battlefield position for a card dealt without real coordinates; placeUnplacedCards
// recognizes x < 0 and lays the card out by the owner's deck (mirrors the server's _UNPLACED_BOARD_POS).
export const UNPLACED_POSITION = [-1, -1];
// Put `delta` tokens of `counter` on a card (negative takes them off); the server floors the count at 0.
export const adjustCounterIntent = (id, counter, delta) =>
  intentMessage({ op: 'ADJUST_COUNTER', card_id: id, name: counter, delta });
// Adjust the acting seat's honor by a signed amount, or set it outright.
export const honorIntent = (delta) => intentMessage({ op: 'SET_HONOR', delta });
export const setHonorIntent = (value) => intentMessage({ op: 'SET_HONOR', value });
// Adjust a seat's Force counter; the server floors it at zero and refuses the other seat's counter
// while that seat keeps it closed.
export const stepForceCounterIntent = (seat, delta) =>
  intentMessage({ op: 'SET_FORCE_COUNTER', seat, delta });
export const setForceCounterIntent = (seat, value) =>
  intentMessage({ op: 'SET_FORCE_COUNTER', seat, value });
// Let the other seat adjust the viewer's Force counter, or stop it.
export const forceCounterOpenIntent = (open) =>
  intentMessage({ op: open ? 'OPEN_FORCE_COUNTER' : 'CLOSE_FORCE_COUNTER' });
// Show or hide both seats' Force counters, on both seats' tables.
export const showForceCounterIntent = (shown) =>
  intentMessage({ op: shown ? 'SHOW_FORCE_COUNTER' : 'HIDE_FORCE_COUNTER' });

// Build a MOVE_CARD destination from a drop target's data attributes (set on each drop zone).
function zoneDest(el) {
  const owner = el.dataset.owner;
  switch (el.dataset.zone) {
    case 'deck':
      return { kind: 'deck', deck: { owner, side: el.dataset.side } };
    case 'province':
      return { kind: 'zone', zone: { owner, role: 'province', idx: Number(el.dataset.idx) } };
    case 'hand':
      return { kind: 'zone', zone: { owner, role: 'hand', idx: null } };
    case 'discard':
      return { kind: 'zone', zone: { owner, role: el.dataset.role, idx: null } };
    default:
      return null;
  }
}

// Move `el` to slot `index` among its siblings (counting only the others), reordering in place.
function insertAt(parent, el, index) {
  const ref = [...(parent.children ?? [])].filter((c) => c !== el)[index] ?? null;
  parent.insertBefore(el, ref);
}

// The slot a card dropped at `clientX` lands in among a hand strip's cards — one past every card
// whose center the pointer has crossed. The dragged card is skipped so the index is relative to the
// others, matching the server's reorder (which removes the card before inserting at the slot).
export function handDropIndex(handEl, clientX, draggedId) {
  let index = 0;
  for (const cardEl of handEl.children ?? []) {
    const id = cardEl.dataset?.cardId;
    if (!id || id === draggedId) continue; // skip the gap placeholder and the dragged card itself
    const rect = cardEl.getBoundingClientRect();
    if (clientX < rect.left + rect.width / 2) break;
    index += 1;
  }
  return index;
}

// The insertion slot for a card dragged to `clientY` within a vertical list (the deck/discard search
// dialog), as an index into the list excluding the dragged item. The vertical analog of handDropIndex.
export function listDropIndex(listEl, clientY, draggedId) {
  let index = 0;
  for (const itemEl of listEl.children ?? []) {
    const id = itemEl.dataset?.cardId;
    if (!id || id === draggedId) continue;
    const rect = itemEl.getBoundingClientRect();
    if (clientY < rect.top + rect.height / 2) break;
    index += 1;
  }
  return index;
}

// MOVE_CARD destinations for the "Send to…" menu items and the deck-search deal buttons.
const handDest = (owner) => ({ kind: 'zone', zone: { owner, role: 'hand', idx: null } });
export const discardDest = (owner, side) => ({
  kind: 'zone',
  zone: { owner, role: side === 'FATE' ? 'fate_discard' : 'dynasty_discard', idx: null },
});
export const banishDest = (owner, side) => ({
  kind: 'zone',
  zone: { owner, role: side === 'FATE' ? 'fate_banish' : 'dynasty_banish', idx: null },
});
export const deckDest = (owner, side) => ({ kind: 'deck', deck: { owner, side } });

const SEP = { separator: true };

// The card branch of the menu. Items come from the clicked card's dataset: "Flip" turns a card to its
// other side — the other face of a double-faced card, or front↔deck-back for any other; a face-down
// card offers reveal/hide instead of a bow toggle it cannot evaluate; and "Send to…" appears only on a
// card the viewer owns. Every action applies to `targetIds` — the whole selection when the clicked card
// is part of one, else the clicked card alone. Flag ops go as a single batch intent; Send to…/Remove
// fan out one message per card, each routed by that card's own owner and side (`lookup` resolves a
// selected id to its dataset; the clicked card uses its own). The server re-checks every gate.
function cardMenuItems(
  el,
  viewer,
  targetIds = [el.dataset.cardId],
  lookup = () => null,
  toCanon,
  nextPlayPosition,
  boardCards = [],
) {
  const id = el.dataset.cardId;
  const side = el.dataset.side || '';
  const owner = el.dataset.owner || '';
  const faceDown = isFaceDown(el);
  const shown = el.dataset.shown === '1';
  const peeked = el.dataset.peeked === '1';
  const bowed = el.dataset.bowed === '1';
  const dishonorable = el.dataset.dishonorable === '1';
  const pregame = el.dataset.pregame === '1';
  const doubleFaced = el.dataset.doubleFaced === '1';
  const inProvince = !!el.closest?.('[data-zone="province"]');
  const inHand = !!el.closest?.('[data-zone="hand"]');
  const inDiscard = !!el.closest?.('[data-zone="discard"]');
  const onBattlefield = el.classList?.contains?.('board-card');
  const mine = owner === '' || owner === viewer;

  const dataFor = (cardId) => (cardId === id ? el.dataset : lookup(cardId) ?? el.dataset);
  // Send `build(id, dataset)` for each selected card, skipping any the builder declines (returns null).
  const fanOut = (send, build) => {
    for (const cardId of targetIds) {
      const message = build(cardId, dataFor(cardId));
      if (message) send(message);
    }
  };

  const items = [];
  // Append a separator-led group, but only when it has items and something precedes it — so the menu
  // never opens with a stray separator or doubles one up.
  const pushGroup = (group) => {
    if (!group.length) return;
    if (items.length) items.push(SEP);
    items.push(...group);
  };

  // View is a local zoom of whatever face the card shows, available on any card the viewer can see.
  items.push({ label: '&View', onClick: () => viewCard(el) });
  // Target arms a two-step pick like Attach: these cards, then the card they point at. Any seat may
  // point any card on the battlefield or in a province.
  if (canTarget(el)) {
    items.push({ label: '&Target', onClick: (e, send, container) => beginTarget(targetIds, container) });
  }

  // A hand card is played onto the board, not turned in place. "Play face down" lays it down as it
  // lands and peeks it back to you, so you keep sight of your own card (focusing in a duel) while the
  // opponent sees only a back; reveal it later by flipping it face up. Positioned like a double-click
  // play so a flurry fans out. Gated on the position helper so a caller without it omits the item.
  if (inHand && mine && nextPlayPosition) {
    items.push({
      label: 'Play face &down',
      onClick: (e, send) => send(playFaceDownIntent(id, nextPlayPosition())),
    });
  }

  // Flip, Bow, and Dishonor manipulate a card in play; a card in hand is played, not turned in
  // place. A discard pile is always public and squared up, so it offers neither flip nor bow there,
  // only dishonor and rehonor, since a dead Personality keeps the status he died with. The server
  // rejects these on a card you don't control, so they're offered only on your own (or an
  // owner-less public) card.
  if (!inHand && mine) {
    if (!inDiscard) items.push({ label: '&Flip', message: flipIntentFor(doubleFaced, targetIds) });
    // Bowing a card is meaningless in a province too, matching the desktop client's gate.
    if (!inProvince && !inDiscard) {
      items.push({ label: bowed ? 'Un&bow' : '&Bow', message: bowIntent(targetIds, bowed) });
    }
    items.push({
      label: dishonorable ? '&Rehonor' : 'D&ishonor',
      message: dishonorIntent(targetIds, dishonorable),
    });
  }
  // A note annotates a face-up battlefield card (e.g. marking a unit dead), offered only on your own
  // (or an owner-less public) card. Editing opens a small text box; "Add note" becomes "Edit note"
  // once one exists. Duplicate makes your own token copy of any visible card, owned or not.
  if (onBattlefield && !faceDown) {
    if (mine) {
      items.push({
        label: el.dataset.note ? 'Edit &note…' : 'Add &note…',
        onClick: (e, send) => openNotePrompt(el, send),
      });
    }
    items.push({ label: 'Du&plicate', onClick: (e, send) => send(duplicateMessage(el, toCanon)) });
    // Give control hands the card to the opponent, so it's offered only on a card the viewer owns
    // (not an owner-less public one, which belongs to neither seat) and never on a pregame piece
    // (stronghold/sensei/wind), which is bound to its seat.
    if (owner && owner === viewer && !pregame) {
      items.push({ label: '&Give control', onClick: (e, send) => send(giveControlIntent(id)) });
    }
  }
  // A "Create …" item per token this card makes, for its controller on the battlefield or in a
  // province. A battlefield creator drops the token down-right of itself; a province creator (a
  // revealed dynasty card not yet in play) lands it where a double-clicked hand card would.
  if (mine && !faceDown && el.dataset.creates && (onBattlefield || inProvince)) {
    pushGroup(
      JSON.parse(el.dataset.creates).map((token) => ({
        label: `Create &${token.name}`,
        onClick: (e, send) => {
          const position = onBattlefield ? droppedPosition(el, toCanon) : nextPlayPosition();
          send(createTokenMessage(token.id, position));
        },
      })),
    );
  }
  // "Add Wealth token" arms a pick like Target: the next click on a face-up card gives it one. The
  // rules decide which cards may receive it, so any face-up card may. Only the card's controller
  // offers it (CR, Card control). "Remove Wealth token" takes one off any face-up card showing some,
  // wherever it lies, since either seat may adjust a public card's counters and a card leaving a
  // province keeps them.
  const wealthItems = [];
  const grantsWealth = (el.dataset.grants || '').split(',').includes(WEALTH);
  const controlled = !el.dataset.controller || el.dataset.controller === viewer;
  if (controlled && !faceDown && grantsWealth && (onBattlefield || inProvince)) {
    wealthItems.push({
      label: 'Add &Wealth token',
      onClick: (e, send, container) => beginGrant(id, WEALTH, container),
    });
  }
  if (!faceDown && Number(el.dataset.wealth) > 0) {
    wealthItems.push({
      label: 'Remove Wealth to&ken',
      onClick: (e, send) => send(adjustCounterIntent(id, WEALTH, -1)),
    });
  }
  // Hototogitsu (Three Dynasties): "Give each of your Holdings a Wealth token." One token per face-up
  // Holding the viewer controls on the battlefield, each sent as the same single-token change.
  if (controlled && !faceDown && el.dataset.printedId === HOTOTOGITSU) {
    wealthItems.push({
      label: 'Add a Wealth token to a&ll Holdings you control',
      onClick: (e, send) => {
        for (const card of boardCards) {
          const holding = card.cardType === 'Holding' && card.faceUp === '1';
          if (holding && (card.controller || card.owner) === viewer) {
            send(adjustCounterIntent(card.cardId, WEALTH, 1));
          }
        }
      },
    });
  }
  pushGroup(wealthItems);
  // Show and Peek fan one message per qualifying selected card. Show also always covers the clicked
  // card — it may be a hand card, which the battlefield-only face-down gate would otherwise skip.
  const viewerOwns = (d) => !d.owner || d.owner === viewer;
  const refuses = (d, op) => (d.locked || '').split(',').includes(op);
  const viewerOwnsFaceDown = (d) => viewerOwns(d) && (d.hidden === '1' || d.faceUp !== '1');
  if (mine) {
    if (shown && !refuses(el.dataset, 'UNSHOW')) {
      items.push({
        label: 'Stop &showing',
        onClick: (e, send) =>
          fanOut(send, (cid, d) => (d.shown === '1' && viewerOwns(d) ? unshowIntent(cid) : null)),
      });
    } else if (inHand || faceDown) {
      items.push({
        label: '&Show opponent',
        onClick: (e, send) =>
          fanOut(send, (cid, d) =>
            d.shown !== '1' && (cid === id || viewerOwnsFaceDown(d)) ? showIntent(cid) : null,
          ),
      });
    }
  }
  if (peeked) {
    items.push({
      label: 'Stop &peeking',
      onClick: (e, send) => fanOut(send, (cid, d) => (d.peeked === '1' ? unpeekIntent(cid) : null)),
    });
  } else if (faceDown && mine) {
    items.push({
      label: '&Peek',
      onClick: (e, send) =>
        fanOut(send, (cid, d) => (viewerOwnsFaceDown(d) && d.peeked !== '1' ? peekIntent(cid) : null)),
    });
  }

  // Attach arms a two-step pick: choose this card, then click the card or province to attach it to.
  // Offered on any card you control that is in play, in hand, or in a province (a card in a discard is
  // squared away, not attachable). A hand/province child is played onto the board at the target first,
  // then attached. Detach appears only on a card already riding a parent (flagged by layoutAttachments).
  const attachItems = [];
  if (mine && !inDiscard) {
    attachItems.push({ label: '&Attach', onClick: (e, send, container) => beginAttach(el, container) });
  }
  if (onBattlefield && mine && el.dataset.attached === '1') {
    // Freeze the card just off where it rides before detaching, so it clears whatever it was riding
    // rather than landing back on the rung the stack closes into — and never snaps back to the stale
    // coordinate it held before attaching. A card-attachment pops a card-width to the side of its
    // tower; a province-attachment (no parent card) pops a card-height up off the slot. The position
    // is client-only, so the server learns it via SET_CARD_POS, ordered before DETACH to avoid a flash.
    attachItems.push({
      label: 'Detac&h',
      onClick: (e, send) => {
        const onProvince = !el.dataset.attachParent;
        const left = (parseFloat(el.style.left) || 0) + (onProvince ? 0 : cardSize.w);
        const top = (parseFloat(el.style.top) || 0) - (onProvince ? cardSize.h : 0);
        const canon = toCanon(left, top);
        send(moveIntent(id, canon.x, canon.y));
        send(detachIntent(id));
      },
    });
  }
  pushGroup(attachItems);

  if (mine) {
    const seatOf = (d) => d.owner || viewer;
    const sendItems = [];
    // Only fate cards live in a hand, and a card already there is never routed back to it.
    if (side === 'FATE' && !inHand) {
      sendItems.push({
        label: 'Send to &Hand',
        onClick: (e, send) => fanOut(send, (cid, d) => moveCardIntent(cid, handDest(seatOf(d)))),
      });
    }
    if (side) {
      // A card already in a discard pile has nowhere to be discarded to.
      if (!inDiscard) {
        sendItems.push({
          label: 'Send to &Discard',
          onClick: (e, send) =>
            fanOut(send, (cid, d) => d.side && moveCardIntent(cid, discardDest(seatOf(d), d.side))),
        });
      }
      sendItems.push(
        {
          label: '&Send to Deck (top)',
          onClick: (e, send) =>
            fanOut(send, (cid, d) => d.side && moveCardIntent(cid, deckDest(seatOf(d), d.side))),
        },
        {
          label: 'Send to Deck (b&ottom)',
          onClick: (e, send) =>
            fanOut(send, (cid, d) => d.side && moveCardIntent(cid, deckDest(seatOf(d), d.side), null, true)),
        },
      );
      sendItems.push({
        label: 'Send to Ban&ish',
        onClick: (e, send) =>
          fanOut(send, (cid, d) => d.side && moveCardIntent(cid, banishDest(seatOf(d), d.side))),
      });
    }
    pushGroup(sendItems);
  }
  // Only tokens can be removed: a real card from a deck/zone belongs to the game state, not the table.
  if (el.dataset.token === '1') {
    pushGroup([{ label: '&Remove', onClick: (e, send) => fanOut(send, (cid) => removeMessage(cid)) }]);
  }
  return items;
}

// The deck branch of the menu: draw, shuffle, reveal the top card in place, search the deck (a centered
// chooser picks the top N or the whole deck), and spin up a fresh province. Only the deck's owner may
// act, so a non-owner gets no menu. Search sends SEARCH_DECK — the only message that reveals deck
// order, and only to the owner — opening the deck dialog on the server's DECK_CONTENTS reply.
function deckMenuItems(el, viewer) {
  const owner = el.dataset.owner;
  const side = el.dataset.side;
  if (owner !== viewer) return [];
  // Shuffle takes its second letter so Draw and Search keep the D/S keys their bare hover hotkeys use.
  return [
    { label: '&Draw', message: drawIntent(owner, side) },
    { label: 'S&huffle', message: shuffleIntent(owner, side) },
    { label: '&Flip Top', message: flipDeckTopIntent(owner, side) },
    { label: '&Search…', onClick: (e, send) => openDeckSearchPrompt(owner, side, send) },
    SEP,
    { label: '&Create Province', message: createProvinceIntent() },
  ];
}

// The province branch: fill an empty province from the dynasty deck, or discard/destroy the province.
// When the slot holds a card the card's own menu opens instead, with these appended after a separator.
function provinceMenuItems(owner, idx, viewer) {
  if (owner !== viewer) return [];
  // Standalone, Fill and Discard take F and D; Destroy falls to E since Discard already took D.
  // Appended to a card's menu, the resolver shifts any that collide with the card's keys.
  return [
    { label: '&Fill', message: fillProvinceIntent(owner, idx) },
    { label: '&Discard', message: discardProvinceIntent(owner, idx) },
    { label: '&Destroy', message: destroyProvinceIntent(owner, idx) },
  ];
}

// The card footprint the board geometry uses. setCardSize keeps it and the --card-w/--card-h CSS
// variables that draw cards in step.
const CARD_ASPECT = 115 / 81;
const cardSize = { w: 81, h: 115 };

export function setCardSize(stage, width) {
  cardSize.w = width;
  cardSize.h = Math.round(width * CARD_ASPECT);
  stage.style.setProperty('--card-w', `${cardSize.w}px`);
  stage.style.setProperty('--card-h', `${cardSize.h}px`);
}

const DRAG_SEND_MS = 40;

const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

// The pointer's offset within a card's untransformed box at grab time. Derived from the box center,
// which is invariant under the bow/dishonor rotations, rather than the bounding rect's top-left: a
// bowed card is rotated 90°, so getBoundingClientRect reports a swapped-axis box, and a rect-relative
// offset would pop the card sideways the instant the drag repositions it via style.left/top (which
// address the unrotated box). Upright cards are unaffected, since their rect equals their box.
export function grabOffset(rect, clientX, clientY) {
  return {
    x: clientX - (rect.left + rect.width / 2 - cardSize.w / 2),
    y: clientY - (rect.top + rect.height / 2 - cardSize.h / 2),
  };
}

// Top-left position for a card being dragged, in battlefield-local coordinates, clamped so the card
// stays fully on the board. `grab` is the pointer's offset within the card at grab time.
export function dragPosition(clientX, clientY, boardRect, grab, card = cardSize) {
  return {
    x: Math.round(clamp(clientX - boardRect.left - grab.x, 0, boardRect.width - card.w)),
    y: Math.round(clamp(clientY - boardRect.top - grab.y, 0, boardRect.height - card.h)),
  };
}

// The position to render a drag at, which leaves the bottom edge un-clamped so a card can be dragged
// down off the board toward the hand strip below it (the board's overflow clips the overhang, so it
// reads as the card tucking under the hand). A committed board drop still uses dragPosition, so a
// card released on the board never rests partly under the hand.
export function dragVisualPosition(clientX, clientY, boardRect, grab) {
  return {
    x: Math.round(clamp(clientX - boardRect.left - grab.x, 0, boardRect.width - cardSize.w)),
    y: Math.round(Math.max(0, clientY - boardRect.top - grab.y)),
  };
}

// Battlefield positions are stored canonically as normalized card-CENTRE fractions in P1's frame.
// Each client renders them into its own (differently sized) board, and the player who is not P1 sees
// the table rotated 180° so the local player is always at the bottom — matching the desktop client's
// flip_orientation. These two pure functions are exact inverses; the board size cancels out, so two
// windows of any size agree on where a card sits.
export function canonicalToView(x, y, viewerIsP1, boardW, boardH) {
  const fx = viewerIsP1 ? x : 1 - x;
  const fy = viewerIsP1 ? y : 1 - y;
  return { x: Math.round(fx * boardW - cardSize.w / 2), y: Math.round(fy * boardH - cardSize.h / 2) };
}

export function viewToCanonical(left, top, viewerIsP1, boardW, boardH) {
  const fx = (left + cardSize.w / 2) / boardW;
  const fy = (top + cardSize.h / 2) / boardH;
  return { x: viewerIsP1 ? fx : 1 - fx, y: viewerIsP1 ? fy : 1 - fy };
}

// A normalized rectangle (top-left + size) spanning two battlefield-local corner points.
const rectBetween = (sx, sy, cx, cy) => ({
  x: Math.min(sx, cx),
  y: Math.min(sy, cy),
  w: Math.abs(cx - sx),
  h: Math.abs(cy - sy),
});

// Does a card footprint at (x, y) overlap the rectangle `r`?
const cardInRect = (r, x, y) =>
  x < r.x + r.w && x + cardSize.w > r.x && y < r.y + r.h && y + cardSize.h > r.y;

// Horizontal step between an owner's fanned-out loose battlefield cards, and the vertical gap a
// deck-anchored card leaves between itself and its deck, both in pixels.
const PREGAME_FAN = 20;
const PREGAME_DECK_GAP = 10;
// Successive hand cards played by double-click fan across this many slots before wrapping, so a flurry
// of plays spreads out instead of stacking yet never marches off the board.
const HAND_PLAY_FAN_SLOTS = 8;
// Fraction of the board height at which a double-clicked hand card lands — into the viewer's half,
// high enough above the bottom edge to clear the provinces that line it.
const HAND_PLAY_ROW = 0.6;

// Battlefield-local top-left next to a seat's `side` deck (FATE or DYNASTY), or null if the tableau is
// not laid out yet. The cards sit just inboard of the deck — above it for the bottom (viewer) seat,
// below it for the top seat — so they read as "by the deck" without covering it.
export function deckAnchor(tableau, battlefield, above, side) {
  const deckEl = tableau?.querySelector?.(`.pile.deck[data-side="${side}"]`);
  if (!deckEl) return null;
  const d = deckEl.getBoundingClientRect();
  const b = battlefield.getBoundingClientRect();
  const deckY = d.top - b.top;
  return {
    x: d.left - b.left,
    y: above ? deckY - cardSize.h - PREGAME_DECK_GAP : deckY + cardSize.h + PREGAME_DECK_GAP,
  };
}

// Battlefield-local top-left for a seat's loose pre-game permanents (stronghold/sensei/wind): one card
// width inboard of the dynasty discard so they start toward the center of the play area, kept clear of
// the discard row by the same gap as a deck-anchored card — above it for the bottom (viewer) seat,
// below it for the top seat. Null if the tableau is not laid out yet.
export function pregameAnchor(tableau, battlefield, above) {
  const discardEl = tableau?.querySelector?.('.pile[data-role="dynasty_discard"]');
  if (!discardEl) return null;
  const d = discardEl.getBoundingClientRect();
  const b = battlefield.getBoundingClientRect();
  const discardY = d.top - b.top;
  return {
    x: d.left - b.left + cardSize.w,
    y: above ? discardY - cardSize.h - PREGAME_DECK_GAP : discardY + cardSize.h + PREGAME_DECK_GAP,
  };
}

// Give each unplaced battlefield card (server x < 0 — a pre-game permanent, an overflow dynasty draw,
// or a card pulled from a deck search) a fanned-out position in one of three groups: a pre-game
// permanent (any side) starts by the dynasty discard with the others; otherwise a fate card anchors
// to the fate deck and a dynasty card to the dynasty deck. Cards already placed (x >= 0) keep their
// server position. `anchorFor(owner, isViewer, group)` returns that group's anchor or null. Each group
// fans toward the center of the board — rightward off the left-hung dynasty side, leftward off the
// right-hung fate deck — so a growing stack stays on the play space instead of running off the edge.
// The groups fan independently so they don't overlap. Returns a new array.
export function placeUnplacedCards(cards, viewerSeat, anchorFor, boardW, boardH) {
  const placedPerStack = {};
  const viewerIsP1 = viewerSeat !== 'P2';
  return cards.map((card) => {
    if (card.x >= 0) {
      return { ...card, ...canonicalToView(card.x, card.y, viewerIsP1, boardW, boardH) };
    }
    const group = card.pregame ? 'PREGAME' : card.side === 'FATE' ? 'FATE' : 'DYNASTY';
    const anchor = anchorFor(card.owner, card.owner === viewerSeat, group);
    if (!anchor) return card;
    const stack = `${card.owner}:${group}`;
    const index = placedPerStack[stack] ?? 0;
    placedPerStack[stack] = index + 1;
    const step = group === 'FATE' ? -PREGAME_FAN : PREGAME_FAN;
    return { ...card, x: anchor.x + index * step, y: anchor.y };
  });
}

// Append `item` to the list at `key` in `map`, creating the list on first use — for the group-by-key
// maps that bucket attached children by their parent.
const pushGrouped = (map, key, item) => {
  const list = map.get(key);
  if (list) list.push(item);
  else map.set(key, [item]);
};

// Pixels an attached card is shifted up per stacking slot, so its title bar clears the parent's top
// edge and each further attachment fans a little higher — matching the "sits behind, read the title"
// tabletop stack.
export const ATTACH_STACK_OFFSET = 24;

// Restack attached cards for rendering, given placed battlefield cards (view pixels, in z-order) and
// the snapshot's `attachments` map ({childId: {card: parentId} | {province: key}}). Everything hung
// (transitively) off a host card, or off a province slot, flattens into one column: each card is one
// step further than the last across the WHOLE tower — not per parent — so a branch with its own
// attachment can't land on a sibling. A card host's stack fans up and it draws in front of it; a
// province stack fans inboard from the slot (``provinceAnchorFor(key) -> {x, y, dir}``, the slot's
// battlefield-local top-left plus the inboard sign), drawn behind the slot by the tableau layer.
// Within a tower the card whose title must stay clear draws behind the one it rides. Every attached
// card is flagged ``attached`` (so its menu offers Detach) and stamped with its immediate parent (so
// a drag carries the tower). Returns a new array; a board with no attachments is returned as-is.
export function layoutAttachments(
  cards,
  attachments = {},
  provinceAnchorFor = null,
  offset = ATTACH_STACK_OFFSET,
) {
  const byId = new Map(cards.map((card) => [card.id, card]));
  const cardChildren = new Map(); // parent card id -> [child id], both on the board
  const provinceChildren = new Map(); // province key string -> [child id]
  const attachedIds = new Set(); // every child with any attachment present on the board
  for (const [childId, target] of Object.entries(attachments)) {
    if (!byId.has(childId)) continue;
    attachedIds.add(childId);
    if (target?.card && byId.has(target.card)) {
      pushGrouped(cardChildren, target.card, childId);
    } else if (target?.province) {
      pushGrouped(provinceChildren, target.province, childId);
    }
  }
  if (!attachedIds.size) return cards;

  const gluedToCard = new Set([...cardChildren.values()].flat());
  const result = [];
  const seen = new Set();
  const flag = (card) => ({ ...card, attached: true });

  // Stack everything hung (transitively) off `parentId` into one column from (baseX, baseY), each
  // card one `step` beyond the last (``count`` runs across the whole tower). DFS pre-order keeps each
  // sub-tower contiguous. Returns the placed cards nearest-the-base first.
  const growTower = (parentId, baseX, baseY, step, count) => {
    const tower = [];
    const walk = (pid) => {
      for (const childId of cardChildren.get(pid) ?? []) {
        const child = byId.get(childId);
        if (seen.has(child.id)) continue;
        seen.add(child.id);
        count.n += 1;
        tower.push({ ...flag(child), attachParent: pid, x: baseX, y: baseY + step * count.n });
        walk(child.id);
      }
    };
    walk(parentId);
    return tower;
  };

  // Draw a tower so each card's title clears the one it rides: fanning up (step < 0) the highest card
  // is furthest back, so draw it first; fanning down (step > 0) the lowest card is in front, so last.
  const drawTower = (tower, step) => {
    if (step < 0) for (let i = tower.length - 1; i >= 0; i -= 1) result.push(tower[i]);
    else for (const placed of tower) result.push(placed);
  };

  // Province towers first: everything on a province stacks from the slot anchor, fanning inboard.
  for (const [key, childIds] of provinceChildren) {
    const anchor = provinceAnchorFor ? provinceAnchorFor(key) : null;
    if (!anchor) continue; // unresolved slot — its cards fall through and keep their own position
    const step = anchor.dir * offset;
    const count = { n: 0 };
    const tower = [];
    for (const childId of childIds) {
      const child = byId.get(childId);
      if (seen.has(child.id)) continue;
      seen.add(child.id);
      count.n += 1;
      tower.push({ ...flag(child), x: anchor.x, y: anchor.y + step * count.n });
      tower.push(...growTower(child.id, anchor.x, anchor.y, step, count));
    }
    drawTower(tower, step);
  }

  // Card towers: a battlefield card not itself hung on a card is a host; its stack fans up and it
  // draws in front of the stack.
  for (const card of cards) {
    if (seen.has(card.id) || gluedToCard.has(card.id)) continue;
    seen.add(card.id);
    drawTower(growTower(card.id, card.x, card.y, -offset, { n: 0 }), -offset);
    result.push(attachedIds.has(card.id) ? flag(card) : card);
  }

  // Anything unreached (a parent that left the board, a would-be cycle): keep it, flagged if attached.
  for (const card of cards) {
    if (seen.has(card.id)) continue;
    seen.add(card.id);
    result.push(attachedIds.has(card.id) ? flag(card) : card);
  }
  return result;
}

let activeMenu = null;
let menuKeyHandler = null;
let activeCardView = null;
// A two-step attach in flight: a menu "Attach" armed a child card, and the next board click picks the
// parent (a card or province) to attach it to. Module-level so the menu item (built outside the board
// closure) can arm it and the board's pointer handler can resolve it. `stage` is the board stage the
// `.attaching` cue rides on.
let pendingAttach = null;
let attachStage = null;

// Arm an attach: remember the child card and light the board's attach cue. The next board pointer
// resolves it (see initBoardInteractions); Escape or an off-target click cancels.
function beginAttach(childEl, stage) {
  pendingAttach = {
    childId: childEl.dataset.cardId,
    onBattlefield: !!childEl.classList?.contains?.('board-card'),
  };
  attachStage = stage ?? null;
  attachStage?.classList?.add('attaching');
}

// A targeting in flight: a menu "Target" armed its source cards, and the next board click picks the
// card they point at. Module-level for the same reason as pendingAttach.
let pendingTarget = null;
let targetStage = null;

// Whether a card element may take part in a targeting: one on the battlefield or in a province, the
// places both seats see a card stand.
export const canTarget = (el) =>
  !!(el?.classList?.contains?.('board-card') || el?.closest?.('[data-zone="province"]'));

function beginTarget(sourceIds, stage) {
  pendingTarget = { sourceIds };
  targetStage = stage ?? null;
  targetStage?.classList?.add('targeting');
}

function cancelTarget() {
  targetStage?.classList?.remove('targeting');
  targetStage = null;
  pendingTarget = null;
}

// A counter grant in flight: a menu "Add ... token" armed it, and the next board click picks the face-up
// card that receives the token. Module-level for the same reason as pendingAttach.
let pendingGrant = null;
let grantStage = null;

function beginGrant(sourceId, counter, stage) {
  pendingGrant = { sourceId, counter };
  grantStage = stage ?? null;
  grantStage?.classList?.add('targeting');
}

function cancelGrant() {
  grantStage?.classList?.remove('targeting');
  grantStage = null;
  pendingGrant = null;
}

function cancelAttach() {
  attachStage?.classList?.remove('attaching');
  attachStage = null;
  pendingAttach = null;
}

function closeMenu() {
  if (menuKeyHandler) {
    document.removeEventListener?.('keydown', menuKeyHandler);
    menuKeyHandler = null;
  }
  activeMenu?.remove();
  activeMenu = null;
}

// Float a card-sized preview of the card's current face next to it on the board. The preview is
// non-modal — pointer-transparent and dismissed by the next key or pointer action anywhere — so it
// never blocks play. Viewing reads only what the card already renders, so it shows a face-down
// card's back, never its hidden front.
function viewCard(cardEl) {
  const face = cardEl?.querySelector?.('img');
  if (!face?.src) return;
  closeCardView();
  const room = document.querySelector('.room') ?? document.body;
  const preview = node('img', 'card-view');
  preview.src = face.src;
  preview.alt = face.alt ?? '';
  room.appendChild(preview);
  placeCardView(preview, cardEl, room);

  // Identity-guard the dismiss: a stale listener from a superseded preview must not close the
  // current one. Re-pressing V over another card replaces the preview rather than closing it.
  const token = {};
  const dismiss = () => {
    if (activeCardView?.token === token) closeCardView();
  };
  document.addEventListener?.('keydown', dismiss, { capture: true });
  document.addEventListener?.('pointerdown', dismiss, { capture: true });
  activeCardView = { preview, token, dismiss };
}

// Place the preview beside the card, flipping to its left side when it would overflow the room's
// right edge and clamping to stay fully on screen. Coordinates are room-local, matching the menu.
function placeCardView(preview, cardEl, room) {
  const cardRect = cardEl.getBoundingClientRect();
  const roomRect = room.getBoundingClientRect();
  // Measure the layout box, not getBoundingClientRect: the open animation scales the preview, and a
  // transformed rect would under-report its size so the clamp reserves too little and it spills off.
  const previewW = preview.offsetWidth;
  const previewH = preview.offsetHeight;
  const gap = 10;
  let left = cardRect.right - roomRect.left + gap;
  if (left + previewW > roomRect.width) left = cardRect.left - roomRect.left - gap - previewW;
  const top = cardRect.top - roomRect.top + cardRect.height / 2 - previewH / 2;
  const placed = clampMenuPosition(left, top, previewW, previewH, roomRect.width, roomRect.height);
  preview.style.left = `${placed.left}px`;
  preview.style.top = `${placed.top}px`;
}

function closeCardView() {
  if (!activeCardView) return;
  const { preview, dismiss } = activeCardView;
  document.removeEventListener?.('keydown', dismiss, { capture: true });
  document.removeEventListener?.('pointerdown', dismiss, { capture: true });
  activeCardView = null;
  preview.classList.add('closing');
  let timer;
  const drop = () => {
    clearTimeout(timer);
    preview.remove();
  };
  preview.addEventListener('transitionend', drop, { once: true });
  timer = setTimeout(drop, 250); // fall back if the fade-out transition never fires
}

// Split a label's "&" mnemonic into the clean display text and the preferred accelerator: the letter
// after the "&", at that position. No "&" means no preference (the first free letter is used instead).
function parseMnemonic(label) {
  const amp = label.indexOf('&');
  if (amp < 0 || amp === label.length - 1) return { text: label, key: null, at: -1 };
  const text = label.slice(0, amp) + label.slice(amp + 1);
  return { text, key: text[amp].toLowerCase(), at: amp };
}

// Give each item a unique single-key accelerator: its mnemonic letter when still free, else the first
// free letter of its label. Returns the display text and the underlined position alongside each item,
// so a combined menu (a province card's actions plus the province's own) never doubles up a key.
function assignAccelerators(items) {
  const used = new Set();
  return items.map((item) => {
    if (item.separator) return { item };
    const { text, key, at } = parseMnemonic(item.label);
    if (key && !used.has(key)) {
      used.add(key);
      return { item, text, key, at };
    }
    for (let i = 0; i < text.length; i++) {
      const ch = text[i].toLowerCase();
      if (ch >= 'a' && ch <= 'z' && !used.has(ch)) {
        used.add(ch);
        return { item, text, key: ch, at: i };
      }
    }
    return { item, text, key: null, at: -1 };
  });
}

// Container-local top-left for the menu, pulled back from any right/bottom edge it would overflow so
// the whole menu stays on screen; never pushed past the top/left. `margin` holds it off the edge.
export function clampMenuPosition(left, top, menuW, menuH, containerW, containerH, margin = 4) {
  return {
    left: Math.max(margin, Math.min(left, containerW - menuW - margin)),
    top: Math.max(margin, Math.min(top, containerH - menuH - margin)),
  };
}

// Open the context menu at the click point with a prebuilt item list. Each item is a separator, a
// `{label, message}` (clicking sends the message), a `{label, onClick}` (clicking runs the handler
// with the click event, `send`, and the container — used to open a flyout), or a
// `{label, submenu}` (hovering, clicking, or its accelerator opens the submenu's items in a list
// attached to the item's side). The menu mounts on `container` — the whole board stage, not the
// battlefield, whose `overflow: hidden` would clip it and whose stacking layer sits below the hand
// strip — then clampMenuPosition shifts it to stay on screen.
function openMenu(container, items, clientX, clientY, send) {
  closeMenu();
  const rect = container.getBoundingClientRect();
  // The accelerators of the innermost open list: the menu's own, or its open submenu's.
  let keys = null;
  let openSub = null;

  const trigger = (item, e) => {
    closeMenu();
    if (item.onClick) item.onClick(e, send, container);
    else send(item.message);
  };

  const closeSubmenu = () => {
    if (!openSub) return;
    openSub.list.remove();
    openSub.li.classList.remove('is-open');
    keys = openSub.parentKeys;
    openSub = null;
  };

  // Attach the submenu beside its item, flipped to the left when it would overflow the container's
  // right edge and lifted when it would overflow the bottom.
  const openSubmenu = (li, item, parentKeys) => {
    if (openSub?.li === li) return;
    closeSubmenu();
    const { list, byKey } = buildList(item.submenu, 'board-menu board-submenu', false);
    li.classList.add('is-open');
    li.appendChild(list);
    const itemRect = li.getBoundingClientRect();
    const listRect = list.getBoundingClientRect();
    list.classList.toggle('opens-left', itemRect.right + listRect.width > rect.right);
    const overflow = itemRect.top + listRect.height - rect.bottom;
    if (overflow > 0) list.style.top = `${-overflow}px`;
    openSub = { li, list, parentKeys };
    keys = byKey;
  };

  // `topLevel` lists close an open submenu when the pointer moves onto one of their other items.
  const buildList = (entries, className, topLevel) => {
    const list = document.createElement('ul');
    list.className = className;
    const byKey = new Map();
    for (const { item, text, key, at } of assignAccelerators(entries)) {
      const li = document.createElement('li');
      if (item.separator) {
        li.className = 'menu-sep';
        list.appendChild(li);
        continue;
      }
      if (at >= 0) {
        if (at > 0) li.appendChild(node('span', null, text.slice(0, at)));
        li.appendChild(node('span', 'menu-key', text[at]));
        if (at + 1 < text.length) li.appendChild(node('span', null, text.slice(at + 1)));
      } else {
        li.appendChild(node('span', null, text));
      }
      const activate = item.submenu ? () => openSubmenu(li, item, byKey) : (e) => trigger(item, e);
      if (item.submenu) {
        li.classList.add('has-submenu');
        li.addEventListener('pointerenter', activate);
      } else if (topLevel) {
        li.addEventListener('pointerenter', closeSubmenu);
      }
      li.addEventListener('click', activate);
      if (key) byKey.set(key, activate);
      list.appendChild(li);
    }
    return { list, byKey };
  };

  const { list: menu, byKey } = buildList(items, 'board-menu', true);
  keys = byKey;

  // A single key fires its underlined item in the innermost open list; Escape steps back out of a
  // submenu, then dismisses. Accelerators reach even the "destructive" actions, but only once the
  // menu is open — they are never bare hover hotkeys.
  menuKeyHandler = (e) => {
    if (e.key === 'Escape') return openSub ? closeSubmenu() : closeMenu();
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const activate = keys.get(e.key.toLowerCase());
    if (!activate) return;
    e.preventDefault();
    activate(e);
  };
  document.addEventListener?.('keydown', menuKeyHandler);

  container.appendChild(menu);
  const menuRect = menu.getBoundingClientRect();
  const { left, top } = clampMenuPosition(
    clientX - rect.left,
    clientY - rect.top,
    menuRect.width,
    menuRect.height,
    rect.width,
    rect.height,
  );
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
  activeMenu = menu;
  // Defer so the contextmenu's own pointer event doesn't close the menu we just opened.
  setTimeout(() => {
    document.addEventListener(
      'pointerdown',
      (e) => {
        if (!menu.contains(e.target)) closeMenu();
      },
      { once: true },
    );
  }, 0);
}

// Open a modal dialog shell mounted in `.room`: a backdrop overlay plus a panel with a titled header
// and × close button, dismissed by the backdrop, the × button, or Escape. Returns the panel to fill
// (its header already appended) and the close fn. `panelClass` styles the panel — 'deck-scope' for the
// board choosers, 'note-dialog' for the note editor.
function openModalShell(title, panelClass = 'deck-scope', onClose = null) {
  const overlay = node('div', 'deck-dialog-overlay');
  const modal = node('div', panelClass);
  // onClose runs once the overlay is torn down, however it was dismissed (×, backdrop, or Escape) —
  // it lets a nested dialog also close the one that opened it.
  const close = () => {
    document.removeEventListener?.('keydown', onKey);
    overlay.remove();
    onClose?.();
  };
  const onKey = (e) => {
    if (e.key === 'Escape') close();
  };

  const closeBtn = node('button', 'deck-dialog-close', '×');
  closeBtn.type = 'button';
  closeBtn.title = 'Close';
  closeBtn.addEventListener('click', close);
  const header = node('div', 'deck-dialog-header');
  header.append(node('h2', 'deck-dialog-title', title), closeBtn);

  modal.append(header);
  overlay.append(modal);
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) close();
  });
  (document.querySelector('.room') ?? document.body).appendChild(overlay);
  document.addEventListener?.('keydown', onKey);
  return { modal, close };
}

// The deck-menu "Search…" prompt: a centered chooser for how much of the deck to reveal — the top N
// (typed) or all of it. Both send a SEARCH_DECK whose `value` carries the top-N count (null for the
// whole deck); the server logs it and caps the dialog its DECK_CONTENTS reply opens.
function openDeckSearchPrompt(owner, side, send) {
  const { modal, close } = openModalShell('Search deck');

  const choose = (value) => {
    send(searchDeckIntent(owner, side, value));
    close();
  };

  const input = node('input', 'deck-scope-input');
  input.type = 'number';
  input.min = '1';
  input.placeholder = 'N';
  const searchTop = () => {
    const n = Number.parseInt(input.value, 10);
    if (n > 0) choose(n);
  };
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') searchTop();
  });
  const topBtn = node('button', 'deck-scope-btn', 'Search top N');
  topBtn.type = 'button';
  topBtn.addEventListener('click', searchTop);
  const topRow = node('div', 'deck-scope-row');
  topRow.append(input, topBtn);

  const whole = node('button', 'deck-scope-btn', 'Whole deck');
  whole.type = 'button';
  whole.addEventListener('click', () => choose(null));

  modal.append(topRow, whole);
  input.focus?.();
}

// The battlefield "Randomize…" chooser: flip a coin, or roll a die with a chosen number of sides
// (the input defaults to a d6). The server rolls both and announces the result to both seats. A
// "Calculate probabilities…" button opens the local draw-odds
// calculator as a nested popup, keeping that calculator off the top-level battlefield menu.
function openRandomizePrompt(send) {
  const { modal, close } = openModalShell('Randomize');

  const coin = node('button', 'deck-scope-btn', 'Flip a coin');
  coin.type = 'button';
  coin.addEventListener('click', () => {
    send(coinFlipIntent());
    close();
  });

  const input = node('input', 'deck-scope-input');
  input.type = 'number';
  input.min = String(MIN_DIE_SIDES);
  input.value = String(DIE_SIDES);
  const roll = () => {
    const sides = Number.parseInt(input.value, 10);
    if (sides >= MIN_DIE_SIDES) {
      send(diceRollIntent(sides));
      close();
    }
  };
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') roll();
  });
  const rollBtn = node('button', 'deck-scope-btn', 'Roll d');
  rollBtn.type = 'button';
  rollBtn.addEventListener('click', roll);
  const rollRow = node('div', 'deck-scope-row');
  rollRow.append(rollBtn, input);

  const drawOdds = node('button', 'deck-scope-btn', 'Calculate probabilities…');
  drawOdds.type = 'button';
  // Passing this chooser's own close makes dismissing the odds calculator also close the chooser
  // behind it, so the × (or Escape/backdrop) closes the whole stack in one go.
  drawOdds.addEventListener('click', () => openDrawOddsPrompt(close));

  modal.append(coin, rollRow, drawOdds);
  input.focus?.();
}

// The probability calculator, opened from the Randomize chooser: the hypergeometric chance of seeing
// at least one copy of a card, for a single fate draw and for a dynasty province flip. Purely local —
// it computes and shows a percentage, sending nothing to the server — and live-updates as the inputs
// change.
function openDrawOddsPrompt(onClose) {
  const { modal } = openModalShell('Calculate probabilities', 'deck-scope', onClose);

  const field = (labelText, value) => {
    const input = node('input', 'deck-scope-input');
    input.type = 'number';
    input.min = '0';
    input.value = String(value);
    const row = node('label', 'draw-odds-row');
    row.append(node('span', null, labelText), input);
    return { row, input };
  };

  const fateDeck = field('Fate deck', 40);
  const fateCopies = field('Copies', 3);
  const fateResult = node('div', 'draw-odds-result');

  const dynDeck = field('Dynasty deck', 40);
  const dynCopies = field('Copies', 3);
  const dynProvinces = field('Provinces refilling', 1);
  const dynResult = node('div', 'draw-odds-result');

  const percent = (p) => (Number.isFinite(p) ? `${(p * 100).toFixed(1)}%` : '—');
  const intOf = (entry) => Number.parseInt(entry.input.value, 10);
  const update = () => {
    const draw = chanceOfAtLeastOne(intOf(fateDeck), intOf(fateCopies), 1);
    const flip = chanceOfAtLeastOne(intOf(dynDeck), intOf(dynCopies), intOf(dynProvinces));
    fateResult.textContent = `Next draw: ${percent(draw)}`;
    dynResult.textContent = `At least one: ${percent(flip)}`;
  };
  for (const { input } of [fateDeck, fateCopies, dynDeck, dynCopies, dynProvinces]) {
    input.addEventListener('input', update);
  }
  update();

  modal.append(
    node('h3', 'draw-odds-heading', 'Draw from fate'),
    fateDeck.row,
    fateCopies.row,
    fateResult,
    node('h3', 'draw-odds-heading', 'Flip from dynasty'),
    dynDeck.row,
    dynCopies.row,
    dynProvinces.row,
    dynResult,
  );
  fateDeck.input.focus?.();
}

// Edit a card's note in a small text box: Save sends the new text, Remove (offered only when a note
// exists) clears it. Reads the current note off the card's dataset. Ctrl/Cmd+Enter saves; a bare Enter
// keeps a newline.
function openNotePrompt(cardEl, send) {
  const id = cardEl.dataset.cardId;
  const current = cardEl.dataset.note || '';

  const { modal, close } = openModalShell(current ? 'Edit note' : 'Add note', 'note-dialog');

  const input = node('textarea', 'note-dialog-input');
  input.value = current;
  input.maxLength = NOTE_MAX;
  input.placeholder = 'Note…';
  const save = () => {
    send(setNoteIntent(id, input.value));
    close();
  };
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      save();
    }
  });

  const saveBtn = node('button', 'deck-dialog-btn', 'Save');
  saveBtn.type = 'button';
  saveBtn.addEventListener('click', save);
  const footer = node('div', 'deck-dialog-footer');
  footer.append(saveBtn);
  if (current) {
    const removeBtn = node('button', 'deck-dialog-btn', 'Remove note');
    removeBtn.type = 'button';
    removeBtn.addEventListener('click', () => {
      send(setNoteIntent(id, ''));
      close();
    });
    footer.append(removeBtn);
  }

  modal.append(input, footer);
  input.focus?.();
}

// The banish pile has no place on the table, so it is searched from its side's discard.
const banishRoleOf = (discardRole) => discardRole.replace('_discard', '_banish');

// Search a discard pile or its side's banish pile. Both are public, so every viewer gets these,
// observers too.
function pileSearchItems(zoneEl, onSearchPile) {
  if (!onSearchPile) return [];
  const { owner, role } = zoneEl.dataset;
  return [
    { label: '&Search Discard…', onClick: () => onSearchPile(owner, role) },
    { label: 'Search &Banish…', onClick: () => onSearchPile(owner, banishRoleOf(role)) },
  ];
}

// Choose the menu for a right-click: a deck pile shows deck actions (even though its top card
// carries a card id); a discard pile shows the discard and banish searches (either player may
// search either pile) plus the top card's menu; an occupied province shows the card's menu plus the
// province lifecycle ops; an empty province shows just those ops; any other card shows the card
// menu. An observer holds no seat and can change nothing, so it gets only View on a card and the
// searches on a discard. Returns [] for an empty target.
function menuItemsFor(
  target,
  viewer,
  targetIds,
  lookup,
  {
    onSearchPile,
    onCreateToken,
    spawnAt,
    toCanon,
    nextPlayPosition,
    selection = [],
    boardCards = [],
    forceCounterShown = false,
  } = {},
) {
  const zoneEl = target?.closest?.('[data-zone]');
  const zone = zoneEl?.dataset.zone;
  const cardEl = target?.closest?.('[data-card-id]');
  const search = zone === 'discard' ? pileSearchItems(zoneEl, onSearchPile) : [];
  const cardItems = () =>
    cardMenuItems(cardEl, viewer, targetIds, lookup, toCanon, nextPlayPosition, boardCards);
  if (!viewer) {
    const view = cardEl ? [{ label: '&View', onClick: () => viewCard(cardEl) }] : [];
    return [...view, ...search];
  }
  if (zone === 'deck') return deckMenuItems(zoneEl, viewer);
  if (zone === 'discard') {
    if (!cardEl) return search;
    const card = cardItems();
    return search.length ? [...card, SEP, ...search] : card;
  }
  if (zone === 'province') {
    const province = provinceMenuItems(zoneEl.dataset.owner, Number(zoneEl.dataset.idx), viewer);
    if (!cardEl) return province;
    const card = cardItems();
    return province.length ? [...card, SEP, ...province] : card;
  }
  if (cardEl) return cardItems();
  if (zone === 'battlefield') {
    return battlefieldMenuItems(viewer, { onCreateToken, spawnAt, selection, forceCounterShown });
  }
  return [];
}

// The menu for a right-click on empty battlefield. Unbow all squares up every bowed card the viewer
// may act on (the ones they control and owner-less ones), batched into one UNBOW so the rate limiter
// sees one message — and so the server's all-or-nothing control gate never rejects the batch. Randomize
// opens a chooser to flip a coin or roll a die, whose result the server announces to both seats (and
// which also hosts the local draw-odds calculator). Create token (when wired) opens a card search and
// spawns the choice as a token at the click point.
function battlefieldMenuItems(viewer, { onCreateToken, spawnAt, selection, forceCounterShown }) {
  // An owner-less ('') card is public and actionable by anyone, mirroring the server's
  // controls_card. Control rather than ownership, since only a controller may act (CR, Card control).
  const controlledByViewer = (el) => !el.dataset.controller || el.dataset.controller === viewer;
  const items = [
    {
      label: 'Unbo&w all',
      onClick: (e, send, container) => {
        const ids = [...(container.querySelectorAll?.('.board-card') ?? [])]
          .filter((el) => el.dataset.bowed === '1' && controlledByViewer(el))
          .map((el) => el.dataset.cardId);
        if (ids.length) send(unbowIntent(ids));
      },
    },
    { label: '&Randomize…', onClick: (e, send) => openRandomizePrompt(send) },
  ];
  // Count reads printed values off the selected cards, so it is offered only over a selection.
  if (selection.length) {
    items.push({
      label: '&Count…',
      submenu: [
        { label: '&Force', message: countMessage('FORCE', selection) },
        { label: '&Gold', message: countMessage('GOLD', selection) },
      ],
    });
  }
  if (onCreateToken) items.push({ label: 'Create &token…', onClick: () => onCreateToken(spawnAt) });
  items.push({ label: 'Take the Imperial &Favor', onClick: (e, send) => send(takeFavorMessage()) });
  items.push({
    label: forceCounterShown ? 'Hide Force cou&nters' : 'Show Force cou&nters',
    message: showForceCounterIntent(!forceCounterShown),
  });
  return items;
}

// A pointer-following clone shown while dragging a source that stays put in its zone (a deck top, or
// a hand/province card). It mirrors the card's current face — front art when face-up, the generic
// back when face-down — and its orientation, so the player drags a faithful image of what they are
// moving rather than a blank placeholder.
function dragGhost(sourceEl) {
  const ghost = node('div', 'board-card dragging');
  ghost.style.pointerEvents = 'none';
  for (const cls of ['face-down', 'bowed', 'dishonorable']) {
    if (sourceEl.classList.contains(cls)) ghost.classList.add(cls);
  }
  const face = sourceEl.querySelector('img');
  if (face) {
    const ghostFace = node('img');
    ghostFace.src = face.src;
    ghostFace.alt = '';
    ghost.appendChild(ghostFace);
  } else {
    ghost.classList.add('face-down');
  }
  return ghost;
}

// Wire dragging, selection, and the right-click menu once on the table `root` (which spans the
// battlefield and every seat zone), so delegation survives the full re-render each SNAPSHOT does.
// A card can be picked up anywhere and dropped on any zone: a drop on the battlefield repositions
// (SET_CARD_POS) or plays a card there, a drop on another zone is a MOVE_CARD. Clicking a
// battlefield card selects it; Ctrl/Cmd-click toggles it in a multi-selection; a marquee dragged
// across empty table picks every card it covers; dragging a card that is part of a multi-selection
// moves the whole group together. `boardEl` is the battlefield, used for position maths; `send`
// receives a room-less client message. The selection outline rides on the card elements, which the
// reconciling render reuses across snapshots, so it survives a re-render without re-applying.
export function initBoardInteractions(
  root,
  boardEl,
  send,
  { onSearchPile, onCreateToken, arrows } = {},
) {
  let drag = null;
  let marquee = null;
  let lastSent = 0;
  // The element last under the pointer, so a hover-driven hotkey knows which card/deck it targets.
  let hovered = null;
  // The viewer's hand strip while a draggable card hovers it, glowing as a drop target.
  let handTarget = null;
  const setHandTarget = (el) => {
    if (handTarget === el) return;
    handTarget?.classList.remove('drop-active');
    handTarget = el;
    handTarget?.classList.add('drop-active');
  };
  // Counts hand cards played by double-click, to fan each across the board instead of stacking them.
  let handPlays = 0;
  // Selection is keyed by card id so it survives the element churn of each SNAPSHOT re-render.
  const selected = new Set();
  const battleRect = () => boardEl.getBoundingClientRect();
  // Convert a card's view-pixel top-left to the stored canonical position (a normalized card-center
  // fraction in P1's frame), so a drop is recorded in the seat-symmetric frame every viewer reads.
  const toCanon = (left, top) => {
    const rect = battleRect();
    const viewerIsP1 = root.dataset.viewerSeat !== 'P2';
    return viewToCanonical(left, top, viewerIsP1, rect.width, rect.height);
  };
  // The canonical battlefield spot a played card lands at: board-center, fanned across slots so a
  // flurry of plays spreads instead of stacking, into the viewer's half above the provinces. Shared by
  // hand double-click plays and province-card token creation, so the two never stack on one spot.
  const nextPlayPosition = () => {
    const rect = battleRect();
    const fan = (handPlays++ % HAND_PLAY_FAN_SLOTS) * PREGAME_FAN;
    const x = clamp(Math.round((rect.width - cardSize.w) / 2) + fan, 0, rect.width - cardSize.w);
    const y = Math.round(rect.height * HAND_PLAY_ROW - cardSize.h / 2);
    const canon = toCanon(x, y);
    return [canon.x, canon.y];
  };
  // Battlefield-local top-left of a card element, read from its inline position.
  const cardX = (el) => parseFloat(el.style.left) || 0;
  const cardY = (el) => parseFloat(el.style.top) || 0;
  // The viewer may only act on cards they control (CR, Card control), which is the owner unless
  // control was given away. A card with no owner (neutral/token) answers to every seated player,
  // and an observer holding no seat controls nothing. The gate lives at the source so a card never
  // mutates locally ahead of the server reject.
  const controlsCard = (el) => {
    const seat = root.dataset.viewerSeat || '';
    const controller = el?.dataset?.controller || '';
    return Boolean(seat) && (!controller || controller === seat);
  };
  // An owned zone (a deck or a hand) always has an owner, so — unlike a card — ownerless never shares.
  const ownsZone = (el) => el.dataset.owner === (root.dataset.viewerSeat || '');
  // Id of the topmost battlefield card (last in render/z order), or null when the board is empty.
  const topmostId = () => {
    const cards = boardEl.querySelectorAll('.board-card');
    return cards.length ? cards[cards.length - 1].dataset.cardId : null;
  };
  // A group-drag member's clamped position after shifting its origin by the pointer delta.
  const memberPos = (member, dx, dy, rect) => ({
    x: clamp(Math.round(member.originX + dx), 0, rect.width - cardSize.w),
    y: clamp(Math.round(member.originY + dy), 0, rect.height - cardSize.h),
  });

  // The battlefield cards glued (transitively) behind `rootId`, walked via their data-attach-parent
  // linkage, each with its start position so the drag can translate the whole stack rigidly. Excludes
  // the root itself; a would-be cycle is broken by the seen-set.
  const attachedDescendants = (rootId) => {
    const byParent = new Map();
    for (const el of boardEl.querySelectorAll('.board-card')) {
      const parent = el.dataset.attachParent;
      if (parent) pushGrouped(byParent, parent, el);
    }
    const out = [];
    const seen = new Set([rootId]);
    const stack = [rootId];
    while (stack.length) {
      for (const el of byParent.get(stack.pop()) ?? []) {
        const id = el.dataset.cardId;
        if (seen.has(id)) continue;
        seen.add(id);
        out.push({ el, originX: cardX(el), originY: cardY(el) });
        stack.push(id);
      }
    }
    return out;
  };

  // Paint the `.selected` outline onto the battlefield cards in the current selection. Idempotent,
  // so the caller re-runs it after every re-render to reattach the outline to the fresh elements.
  const markSelection = () => {
    for (const el of boardEl.querySelectorAll('.board-card')) {
      el.classList.toggle('selected', selected.has(el.dataset.cardId));
    }
  };

  // End the drag and clear its visuals. A committed ghost move keeps its hidden source hidden: the
  // card has "left", and the incoming SNAPSHOT rebuilds the source zone, so restoring it here would
  // only flash the card back in place for the server round-trip. Cancels and no-op drops restore it.
  const release = (restoreSource = true, keepAttached = false) => {
    setHandTarget(null);
    boardEl.classList.remove('is-dragging');
    if (!drag) return;
    drag.handGap?.remove(); // the incoming-card gap placeholder, if any
    // Return a re-arranged hand card to its home slot; the SNAPSHOT after a committed reorder/move
    // re-renders the hand anyway, so this only matters for an abandoned drag.
    if (drag.handParent) insertAt(drag.handParent, drag.el, drag.handHome);
    drag.el.style.pointerEvents = '';
    if (restoreSource) drag.el.style.visibility = '';
    drag.el.classList.remove('dragging');
    // The attached stack drops its lift; on a committed reposition it stays where dragged for the
    // SNAPSHOT to re-glue (no flicker back), otherwise it snaps home to where the drag began.
    for (const member of drag.attached ?? []) {
      member.el.classList.remove('dragging');
      if (!keepAttached) {
        member.el.style.left = `${member.originX}px`;
        member.el.style.top = `${member.originY}px`;
      }
    }
    drag.ghost?.remove();
    drag = null;
  };

  const dropMarquee = () => {
    marquee?.box?.remove();
    marquee = null;
  };

  // Resolve an armed attach against a board click: attach the pending child to the card or province
  // under the pointer. A child already on the battlefield just sends ATTACH; one still in a hand or a
  // province is first played onto the board (MOVE_CARD) — onto the parent card, or mid-board for a
  // province target — then attached. A non-left click, or a miss (empty table, or the child itself),
  // only cancels.
  const resolveAttach = (e) => {
    const pending = pendingAttach;
    cancelAttach();
    if (e.button !== 0) return;
    const targetCardEl = e.target?.closest?.('[data-card-id]');
    const provinceEl = e.target?.closest?.('[data-zone="province"]');
    let to = null;
    let landing = null; // canonical [x, y] to play a not-yet-in-play child onto before attaching
    // Only a battlefield card is a valid card parent (the server gates on it); a card resting in a
    // hand/discard is not, so fall through — a click on a province slot still attaches to the province.
    if (
      targetCardEl &&
      targetCardEl.dataset.cardId !== pending.childId &&
      targetCardEl.classList?.contains?.('board-card')
    ) {
      to = { kind: 'card', card_id: targetCardEl.dataset.cardId };
      const canon = toCanon(cardX(targetCardEl), cardY(targetCardEl));
      landing = [canon.x, canon.y];
    } else if (provinceEl) {
      const idx = Number(provinceEl.dataset.idx);
      to = { kind: 'zone', zone: { owner: provinceEl.dataset.owner, role: 'province', idx } };
    } else {
      return; // no valid parent under the pointer — the attach is simply cancelled
    }
    if (!pending.onBattlefield) {
      send(moveCardIntent(pending.childId, { kind: 'battlefield' }, landing ?? [0.5, 0.5]));
    }
    send(attachIntent(pending.childId, to));
  };

  const endTarget = () => {
    cancelTarget();
    arrows?.stopAiming();
  };

  // Resolve an armed targeting against a board click: point the sources at the battlefield or
  // province card under the pointer, leaving out a source that is the target itself. A non-left
  // click, or a miss, only cancels.
  const resolveTarget = (e) => {
    const { sourceIds } = pendingTarget;
    endTarget();
    if (e.button !== 0) return;
    const cardEl = e.target?.closest?.('[data-card-id]');
    if (!canTarget(cardEl)) return;
    const targetId = cardEl.dataset.cardId;
    const sources = sourceIds.filter((id) => id !== targetId);
    if (sources.length) send(targetMessage(sources, targetId));
  };

  const endGrant = () => {
    cancelGrant();
    arrows?.stopAiming();
  };

  // Resolve an armed grant against a board click: give one token to the face-up battlefield or
  // province card under the pointer. A non-left click, or a miss, only cancels.
  const resolveGrant = (e) => {
    const { counter } = pendingGrant;
    endGrant();
    if (e.button !== 0) return;
    const cardEl = e.target?.closest?.('[data-card-id]');
    if (!canTarget(cardEl) || isFaceDown(cardEl)) return;
    send(adjustCounterIntent(cardEl.dataset.cardId, counter, 1));
  };

  root.addEventListener('pointerdown', (e) => {
    // An armed attach, targeting, or grant swallows the next board press to pick its card, ahead of
    // any drag/selection.
    if (pendingAttach) return resolveAttach(e);
    if (pendingTarget) return resolveTarget(e);
    if (pendingGrant) return resolveGrant(e);
    if (e.button !== 0) return;
    // A press that starts on a deck pile grabs that deck's hidden top card (no card id to move by);
    // only the deck's owner may, and the drop resolves to a MOVE_DECK_TOP keyed by the deck.
    const deckEl = e.target?.closest?.('[data-zone="deck"]');
    if (deckEl) {
      if (!ownsZone(deckEl)) return;
      const rect = deckEl.getBoundingClientRect();
      drag = {
        deck: { owner: deckEl.dataset.owner, side: deckEl.dataset.side },
        el: deckEl,
        onBattlefield: false,
        grab: { x: e.clientX - rect.left, y: e.clientY - rect.top },
        moved: false,
        canEnterHand: deckEl.dataset.side === 'FATE',
      };
      return;
    }
    const cardEl = e.target?.closest?.('[data-card-id]');
    if (!cardEl) {
      // A press on the open table (not a real drop zone) starts a marquee and, on release without a
      // drag, clears the selection.
      const zoneEl = e.target?.closest?.('[data-zone]');
      if (zoneEl && zoneEl.dataset.zone !== 'battlefield') return;
      const rect = battleRect();
      marquee = {
        startX: e.clientX - rect.left,
        startY: e.clientY - rect.top,
        moved: false,
        box: null,
      };
      return;
    }
    // Block a drag (and therefore any move) on a card the viewer does not own, at the source.
    if (!controlsCard(cardEl)) return;
    const rect = cardEl.getBoundingClientRect();
    const id = cardEl.dataset.cardId;
    const onBattlefield = cardEl.classList.contains('board-card');
    drag = {
      id,
      el: cardEl,
      onBattlefield,
      grab: grabOffset(rect, e.clientX, e.clientY),
      moved: false,
      additive: e.ctrlKey || e.metaKey,
      // Only fate cards live in a hand, so only they cross its boundary; others bump against it.
      canEnterHand: cardEl.dataset.side === 'FATE',
      fromHand: !!cardEl.closest?.('[data-zone="hand"]'),
    };
    // Remember a hand card's home slot so its gap can slide as it's re-arranged and snap back if the
    // drag is abandoned.
    if (drag.fromHand) {
      drag.handParent = cardEl.parentNode;
      drag.handHome = [...(cardEl.parentNode?.children ?? [])].indexOf(cardEl);
    }
    // Grabbing a card that is already part of a multi-selection drags the whole group by one delta.
    if (onBattlefield && selected.size > 1 && selected.has(id)) {
      drag.startX = e.clientX;
      drag.startY = e.clientY;
      drag.members = [];
      for (const el of boardEl.querySelectorAll('.board-card')) {
        // A marquee can sweep an opponent's card into the selection; never move one in a group drag.
        if (selected.has(el.dataset.cardId) && controlsCard(el)) {
          drag.members.push({ id: el.dataset.cardId, el, originX: cardX(el), originY: cardY(el) });
        }
      }
    }
    // A single battlefield card carries its attached stack, so the whole tower moves with the host
    // rather than the host tearing away from its followers. (A group drag moves the selection instead;
    // an attached card rides along there only if it too was selected.)
    if (onBattlefield && !drag.members) {
      drag.parentStartX = cardX(cardEl);
      drag.parentStartY = cardY(cardEl);
      drag.attached = attachedDescendants(id);
    }
  });

  root.addEventListener('pointermove', (e) => {
    hovered = e.target;
    if (pendingTarget || pendingGrant) {
      arrows?.aim(pendingTarget?.sourceIds ?? [pendingGrant.sourceId], e.clientX, e.clientY);
      return;
    }
    if (marquee) {
      marquee.moved = true;
      const rect = battleRect();
      const cx = clamp(e.clientX - rect.left, 0, rect.width);
      const cy = clamp(e.clientY - rect.top, 0, rect.height);
      const box = rectBetween(marquee.startX, marquee.startY, cx, cy);
      if (!marquee.box) {
        marquee.box = node('div', 'marquee');
        boardEl.appendChild(marquee.box);
      }
      marquee.box.style.left = `${box.x}px`;
      marquee.box.style.top = `${box.y}px`;
      marquee.box.style.width = `${box.w}px`;
      marquee.box.style.height = `${box.h}px`;
      return;
    }
    if (!drag) return;
    // Glow the viewer's own hand when a card that can enter it is dragged over, as a drop target.
    const handUnder = drag.members || !drag.canEnterHand ? null : e.target?.closest?.('[data-zone="hand"]');
    setHandTarget(handUnder && ownsZone(handUnder) ? handUnder : null);
    // Over the hand, open a gap at the slot the card will land in so the others make room: a card
    // already in the hand slides its own hidden source there; an incoming card opens a placeholder.
    if (drag.canEnterHand && handTarget) {
      const index = handDropIndex(handTarget, e.clientX, drag.id);
      if (index !== drag.handIndex) {
        drag.handIndex = index;
        if (drag.fromHand) {
          insertAt(handTarget, drag.el, index);
        } else {
          drag.handGap ??= node('div', 'hand-gap');
          insertAt(handTarget, drag.handGap, index);
        }
      }
    }
    // On the first real move, pick the element that will follow the pointer (`drag.mover`) and lift it
    // so the drop lands on the zone beneath. A deck top or a card resting in a zone stays put while a
    // face-mirroring ghost moves instead; a battlefield card moves itself. Stop clipping the board so
    // the mover can cross the bottom edge into the hand strip below.
    if (!drag.moved) {
      drag.moved = true;
      boardEl.classList.add('is-dragging');
      if (drag.deck || !drag.onBattlefield) {
        drag.ghost = dragGhost(drag.el);
        boardEl.appendChild(drag.ghost);
        if (!drag.deck) drag.el.style.visibility = 'hidden'; // hide the source so the ghost is the card
        drag.mover = drag.ghost;
      } else {
        drag.el.style.pointerEvents = 'none';
        drag.el.classList.add('dragging');
        drag.mover = drag.el;
        // Lift the attached stack with the host so the whole tower rides above the board together.
        for (const member of drag.attached ?? []) member.el.classList.add('dragging');
      }
    }
    if (drag.members) {
      const rect = battleRect();
      const dx = e.clientX - drag.startX;
      const dy = e.clientY - drag.startY;
      const now = Date.now();
      const flush = now - lastSent > DRAG_SEND_MS;
      const moves = flush ? [] : null;
      for (const member of drag.members) {
        const { x, y } = memberPos(member, dx, dy, rect);
        member.el.style.left = `${x}px`;
        member.el.style.top = `${y}px`;
        moves?.push({ id: member.id, ...toCanon(x, y) });
      }
      if (flush) {
        send(moveGroupIntent(moves));
        lastSent = now;
      }
      return;
    }
    // Move the mover locally and commit only on drop, never streaming each step. Streaming would echo
    // back a SNAPSHOT that re-renders the card at its clamped board position, snapping it back from the
    // hand it was crossing into. The drop sends the final move. A card that cannot enter the hand stays
    // clamped to the board, so it bumps against the hand's edge instead of crossing it.
    const place = drag.canEnterHand ? dragVisualPosition : dragPosition;
    const pos = place(e.clientX, e.clientY, battleRect(), drag.grab);
    drag.mover.style.left = `${pos.x}px`;
    drag.mover.style.top = `${pos.y}px`;
    // Carry the attached stack by the same delta the host moved, so it stays glued in formation.
    if (drag.attached?.length) {
      const dx = pos.x - drag.parentStartX;
      const dy = pos.y - drag.parentStartY;
      for (const member of drag.attached) {
        member.el.style.left = `${member.originX + dx}px`;
        member.el.style.top = `${member.originY + dy}px`;
      }
    }
  });

  root.addEventListener('pointerup', (e) => {
    if (marquee) {
      const rect = battleRect();
      if (marquee.moved) {
        const cx = clamp(e.clientX - rect.left, 0, rect.width);
        const cy = clamp(e.clientY - rect.top, 0, rect.height);
        const box = rectBetween(marquee.startX, marquee.startY, cx, cy);
        selected.clear();
        for (const el of boardEl.querySelectorAll('.board-card')) {
          if (cardInRect(box, cardX(el), cardY(el))) selected.add(el.dataset.cardId);
        }
      } else {
        selected.clear();
      }
      markSelection();
      dropMarquee();
      return;
    }
    if (!drag) return;
    const card = drag;
    const target = e.target?.closest?.('[data-zone]');
    const zone = target?.dataset.zone;
    // The hand only accepts a card that can live there; a barriered card has no hand destination.
    const dropsInHand = zone === 'hand' && card.canEnterHand;
    const dest = zone && zone !== 'battlefield' && (zone !== 'hand' || dropsInHand) ? zoneDest(target) : null;
    // The clamped board position to land on, computed lazily so a drop that needs no coordinates
    // (a card sent to a zone, a deck top onto a pile) skips the layout read.
    const dropPos = () => dragPosition(e.clientX, e.clientY, battleRect(), card.grab);
    // A ghost-moved source (a hidden hand/province/discard card) stays hidden when the drop actually
    // commits a move — the SNAPSHOT will rebuild its zone — and reappears on a no-op drop or cancel.
    const commitsGhostMove =
      card.moved && !card.onBattlefield && !card.deck && (zone === 'battlefield' || !!dest);
    // A battlefield card repositioned in place leaves its attached stack where dragged for the SNAPSHOT
    // to re-glue; a card sent off the board (its stack detaches server-side) or a no-op restores it.
    const keepAttachedPlaced =
      card.onBattlefield && card.moved && !card.members && (zone === 'battlefield' || !dest);
    release(!commitsGhostMove, keepAttachedPlaced);
    // A press that never moved is a click: (de)select the card rather than treating it as a drop.
    if (!card.moved && card.onBattlefield) {
      if (card.additive) {
        if (selected.has(card.id)) selected.delete(card.id);
        else selected.add(card.id);
      } else {
        selected.clear();
        selected.add(card.id);
      }
      markSelection();
      // Persist the raise a pure selection implies — only for the viewer's own card and only when it
      // is not already on top. A drag instead raises via the SET_CARD_POS it sends, so don't double up.
      const raisable = !card.members && controlsCard(card.el) && topmostId() !== card.id;
      if (selected.has(card.id) && raisable) {
        send(raiseIntent(card.id));
      }
    }
    if (card.deck) {
      // A deck-top drag fires only on a real move, resolving the drop the same way a card move does.
      if (card.moved) {
        let to = null;
        let position = null;
        if (zone === 'battlefield') {
          const pos = dropPos();
          const canon = toCanon(pos.x, pos.y);
          to = { kind: 'battlefield' };
          position = [canon.x, canon.y];
        } else if (zone) {
          to = zoneDest(target);
        }
        if (to) send(moveDeckTopIntent(card.deck, to, position));
      }
    } else if (card.members) {
      const rect = battleRect();
      const dx = e.clientX - card.startX;
      const dy = e.clientY - card.startY;
      const moves = card.members.map((member) => {
        const { x, y } = memberPos(member, dx, dy, rect);
        return { id: member.id, ...toCanon(x, y) };
      });
      send(moveGroupIntent(moves));
    } else if (zone === 'battlefield' || (card.onBattlefield && !dest)) {
      // A battlefield card re-sends its position when it actually moved (the raise above covers a pure
      // selection), including when it's dropped on a zone it cannot enter, so it settles on the board
      // rather than vanishing; a card played from elsewhere lands on the board even without a drag.
      if (card.onBattlefield) {
        if (card.moved) {
          const pos = dropPos();
          const canon = toCanon(pos.x, pos.y);
          send(moveIntent(card.id, canon.x, canon.y));
        }
      } else {
        const pos = dropPos();
        const canon = toCanon(pos.x, pos.y);
        send(moveCardIntent(card.id, { kind: 'battlefield' }, [canon.x, canon.y]));
      }
    } else if (dropsInHand) {
      // Land the card at the slot the gap previewed: reorder a card already in the hand, or move an
      // incoming one straight into that slot (the server no-ops a move onto a zone it already holds).
      const index = card.handIndex ?? handDropIndex(target, e.clientX, card.id);
      if (card.fromHand) send(reorderHandIntent(card.id, index));
      else send(moveCardIntent(card.id, dest, null, false, index));
    } else if (dest) {
      send(moveCardIntent(card.id, dest));
    }
  });

  root.addEventListener('pointercancel', () => {
    release();
    dropMarquee();
  });

  // A pointer released or cancelled outside the table never reaches the handlers above; this net
  // restores a dragged card to hit-testing and drops any in-flight marquee so nothing gets stuck.
  if (typeof window !== 'undefined' && window.addEventListener) {
    const reset = () => {
      release();
      dropMarquee();
    };
    window.addEventListener('pointerup', reset);
    window.addEventListener('pointercancel', reset);
  }

  root.addEventListener('contextmenu', (e) => {
    // Right-clicking a card that is part of a multi-selection targets the whole selection;
    // otherwise the menu defaults to just the clicked card.
    const id = e.target?.closest?.('[data-card-id]')?.dataset.cardId;
    const targetIds = id && selected.size > 1 && selected.has(id) ? [...selected] : undefined;
    // Resolve a selected card id to its dataset so per-card Send to…/Remove route by each card's side.
    const datasets = [...boardEl.querySelectorAll('.board-card')].map((cardEl) => cardEl.dataset);
    const lookup = (cardId) => datasets.find((d) => d.cardId === cardId) ?? null;
    // A token created from the empty-board menu spawns where the right-click landed, recorded in the
    // canonical frame so the opponent sees it mirrored to their side like any other card.
    const board = battleRect();
    const spawnAt = toCanon(e.clientX - board.left, e.clientY - board.top);
    const items = menuItemsFor(e.target, root.dataset.viewerSeat || '', targetIds, lookup, {
      onSearchPile,
      onCreateToken,
      spawnAt,
      toCanon,
      nextPlayPosition,
      selection: [...selected],
      boardCards: datasets,
      forceCounterShown: root.dataset.forceCounterShown === '1',
    });
    if (!items.length) return;
    e.preventDefault();
    openMenu(root, items, e.clientX, e.clientY, send);
  });

  // Double-click shortcuts on the viewer's own cards/decks. A face-up card in a province is left
  // alone — bowing one there is meaningless, matching the menu's gate.
  root.addEventListener('dblclick', (e) => {
    const deckEl = e.target?.closest?.('[data-zone="deck"]');
    if (deckEl) {
      if (ownsZone(deckEl)) send(drawIntent(deckEl.dataset.owner, deckEl.dataset.side));
      return;
    }
    const cardEl = e.target?.closest?.('[data-card-id]');
    if (!cardEl || !controlsCard(cardEl)) return;
    const id = cardEl.dataset.cardId;
    if (cardEl.closest?.('[data-zone="hand"]')) {
      send(moveCardIntent(id, { kind: 'battlefield' }, nextPlayPosition()));
    } else if (isFaceDown(cardEl)) {
      send(flipIntentFor(cardEl.dataset.doubleFaced === '1', id));
    } else if (!cardEl.closest?.('[data-zone="province"]')) {
      send(bowIntent(id, cardEl.dataset.bowed === '1'));
    }
  });

  // Leaving the board clears the hover target so a hotkey can't act on a card the pointer has left.
  root.addEventListener('pointerleave', () => {
    hovered = null;
  });

  // Hover-driven hotkeys on the card/deck under the pointer, gated to the viewer's own pieces and
  // suppressed while typing: F flip, B bow/unbow, I dishonor/rehonor (cards); D draw, S search
  // (decks); S search the discard, B search the same side's banish (any discard, observers too,
  // since both piles are public). A card flag op applies to the whole selection when the hovered
  // card is part of one, like its menu item. T arms a targeting from any card, owned or not, the
  // same way.
  const DECK_HOTKEYS = new Set(['d', 's']);
  document.addEventListener('keydown', (e) => {
    // An armed attach owns the keyboard until it resolves: Escape cancels it, and every hover hotkey
    // is held back so a stray key can't act on a card mid-attach.
    if (pendingAttach) {
      if (e.key === 'Escape') cancelAttach();
      return;
    }
    if (pendingTarget) {
      if (e.key === 'Escape') endTarget();
      return;
    }
    if (pendingGrant) {
      if (e.key === 'Escape') endGrant();
      return;
    }
    // An open context menu owns the keyboard: its accelerators take over and the hover hotkeys yield.
    // An open card preview does not — any hotkey still acts and the preview's own listener dismisses it.
    if (activeMenu) return;
    if (e.ctrlKey || e.metaKey || e.altKey || isTypingTarget(e.target)) return;
    const key = e.key.toLowerCase();
    if (!hovered) return;
    // View enlarges any card under the pointer, owned or not — it only reveals what's already shown.
    if (key === 'v') {
      const cardEl = hovered.closest?.('[data-card-id]');
      if (!cardEl) return;
      e.preventDefault();
      viewCard(cardEl);
      return;
    }
    if (key === 't') {
      if (!root.dataset.viewerSeat || drag || marquee) return;
      const cardEl = hovered.closest?.('[data-card-id]');
      if (!canTarget(cardEl)) return;
      e.preventDefault();
      const id = cardEl.dataset.cardId;
      beginTarget(selected.size > 1 && selected.has(id) ? [...selected] : [id], root);
      return;
    }
    const pileEl = hovered.closest?.('[data-zone="discard"]');
    if (pileEl && onSearchPile && (key === 's' || key === 'b')) {
      const { owner, role } = pileEl.dataset;
      e.preventDefault();
      onSearchPile(owner, key === 's' ? role : banishRoleOf(role));
      return;
    }
    const deckEl = hovered.closest?.('[data-zone="deck"]');
    if (DECK_HOTKEYS.has(key)) {
      if (!deckEl || !ownsZone(deckEl)) return;
      const { owner, side } = deckEl.dataset;
      // Consume the keystroke so opening the search prompt doesn't also type the key into its
      // freshly-focused input.
      e.preventDefault();
      if (key === 'd') send(drawIntent(owner, side));
      else openDeckSearchPrompt(owner, side, send);
      return;
    }
    if (key !== 'f' && key !== 'b' && key !== 'i') return;
    const cardEl = hovered.closest?.('[data-card-id]');
    if (!cardEl || cardEl.closest?.('[data-zone="deck"]') || !controlsCard(cardEl)) return;
    e.preventDefault();
    const id = cardEl.dataset.cardId;
    const ids = selected.size > 1 && selected.has(id) ? [...selected] : [id];
    // A discard pile is public and squared up: no flip (face-down) or bow there, only dishonor.
    // Bowing is likewise meaningless in a province. Both gates mirror the menu's, so F and B no-op
    // there.
    const inDiscard = !!cardEl.closest?.('[data-zone="discard"]');
    if (key === 'f') {
      if (!inDiscard) send(flipIntentFor(cardEl.dataset.doubleFaced === '1', ids));
    } else if (key === 'i') send(dishonorIntent(ids, cardEl.dataset.dishonorable === '1'));
    else if (!inDiscard && !cardEl.closest?.('[data-zone="province"]'))
      send(bowIntent(ids, cardEl.dataset.bowed === '1'));
  });

}

// How long a stepped count waits after its last step or typed digit before sending, so a streak of
// clicks, a scroll or a typed number is one change on the server and one line in the log.
export const STEP_SETTLE_MS = 400;

// The most digits a typed count takes, which keeps it inside the server's integer bound.
const TYPED_COUNT_DIGITS = 4;

// Wire the local seat's honor as a stepper, bound once on the persistent `panel` container so it
// survives the inner-DOM swap each SNAPSHOT does. Binding only the local panel is what keeps the
// opponent's honor read-only. Steps show at once and reach the server as one change when the streak
// settles. A number typed while hovering the honor sets it outright, sent when the typing settles.
// A leading "-" makes it negative, and waits for its first digit for as long as the pointer stays
// on the honor. `send` receives a room-less client message.
export function initPanelHonor(panel, send) {
  const streaks = stepStreaks((_, change) => send(honorIntent(change)));
  const shownHonor = () =>
    [...panel.children]
      .flatMap((child) => [...child.children])
      .find((el) => el.className.includes('panel-honor'));
  let typed = null;
  let hovering = false;

  const commitTyped = () => {
    if (!typed) return;
    clearTimeout(typed.timer);
    const { text, from } = typed;
    typed = null;
    if (text !== '-') {
      send(setHonorIntent(Number(text)));
      return;
    }
    // A snapshot may have redrawn the honor while the "-" was showing, leaving none to take back.
    const honor = shownHonor();
    if (honor.textContent === '-') honor.textContent = from;
  };

  const setHovering = (over) => {
    hovering = over;
    if (!hovering && typed?.text === '-') commitTyped();
  };
  panel.addEventListener('pointerover', (e) => {
    setHovering(Boolean(e.target?.closest?.('.panel-honor')));
  });
  panel.addEventListener('pointerleave', () => setHovering(false));

  bindStepper(panel, '.panel-honor', (delta, honor) => {
    commitTyped();
    streaks.step('honor', honor, delta);
  });

  document.addEventListener('keydown', (e) => {
    if (!hovering || e.ctrlKey || e.metaKey || e.altKey || isTypingTarget(e.target)) return;
    const isSign = e.key === '-' && !typed;
    if (!isSign && !/^[0-9]$/.test(e.key)) return;
    // An observer sees the near seat's honor in this panel, read-only.
    const honor = shownHonor();
    if (!honor.classList.contains('is-editable')) return;
    e.preventDefault();
    typed ??= { text: '', from: honor.textContent, timer: null };
    // A sign alone starts no timer: were it to lapse before its first digit, the digits would set
    // the positive number.
    if (isSign) {
      typed.text = '-';
      honor.textContent = '-';
      return;
    }
    streaks.drop('honor');
    if (typed.text.replace('-', '').length < TYPED_COUNT_DIGITS) typed.text += e.key;
    honor.textContent = String(Number(typed.text));
    clearTimeout(typed.timer);
    typed.timer = setTimeout(commitTyped, STEP_SETTLE_MS);
  });
}

// Wire the Force counter's halves as steppers like honor, bound once on the counter's persistent
// container. Only a half marked editable steps. Steps show at once and reach the server as one
// change per seat when that seat's streak settles. Digits typed while hovering an editable half set
// that count outright, sent when the typing settles. A press on the counter stops at it, so the
// board never reads it as a press on the table.
export function initForceCounter(container, send) {
  const editable = '.force-counter-seat.is-editable';
  const halfOf = (seat) => [...container.children].find((half) => half.dataset.seat === seat);
  const streaks = stepStreaks((seat, change) => send(stepForceCounterIntent(seat, change)), {
    floor: 0,
  });
  let typed = null;
  let hoveredSeat = null;

  const commitTyped = () => {
    if (!typed) return;
    clearTimeout(typed.timer);
    send(setForceCounterIntent(typed.seat, Number(typed.digits)));
    typed = null;
  };

  container.addEventListener('pointerdown', (e) => e.stopPropagation());
  container.addEventListener('pointerover', (e) => {
    hoveredSeat = e.target?.closest?.(editable)?.dataset.seat ?? null;
  });
  container.addEventListener('pointerleave', () => {
    hoveredSeat = null;
  });

  bindStepper(container, editable, (delta, half) => {
    const seat = half.dataset.seat;
    if (typed?.seat === seat) commitTyped();
    streaks.step(seat, half.children[0], delta);
  });

  document.addEventListener('keydown', (e) => {
    if (!hoveredSeat || e.ctrlKey || e.metaKey || e.altKey || isTypingTarget(e.target)) return;
    if (!/^[0-9]$/.test(e.key)) return;
    // The pointer can rest on a half that a later render made read-only, or on a counter since
    // hidden, without moving off it.
    const half = halfOf(hoveredSeat);
    if (container.hidden || !half?.className.includes('is-editable')) return;
    e.preventDefault();
    if (typed && typed.seat !== hoveredSeat) commitTyped();
    streaks.drop(hoveredSeat);
    typed ??= { seat: hoveredSeat, digits: '', timer: null };
    if (typed.digits.length < TYPED_COUNT_DIGITS) typed.digits += e.key;
    halfOf(typed.seat).children[0].textContent = String(Number(typed.digits));
    clearTimeout(typed.timer);
    typed.timer = setTimeout(commitTyped, STEP_SETTLE_MS);
  });
}

// Step streaks keyed by what they count. A step shows on its `shown` element at once, never below
// `floor`, and `commit(key, change)` runs once that key's steps stop for STEP_SETTLE_MS, unless the
// streak ends where it began.
function stepStreaks(commit, { floor = -Infinity } = {}) {
  const streaks = new Map();
  return {
    step(key, shown, delta) {
      let streak = streaks.get(key);
      if (!streak) {
        const count = Number(shown.textContent);
        streak = { from: count, to: count, timer: null };
        streaks.set(key, streak);
      }
      streak.to = Math.max(floor, streak.to + delta);
      shown.textContent = String(streak.to);
      clearTimeout(streak.timer);
      streak.timer = setTimeout(() => {
        streaks.delete(key);
        const change = streak.to - streak.from;
        if (change) commit(key, change);
      }, STEP_SETTLE_MS);
    },
    drop(key) {
      clearTimeout(streaks.get(key)?.timer);
      streaks.delete(key);
    },
  };
}

// A click or wheel-up steps the element matching `selector` up by one; a right-click, middle-click
// or wheel-down steps it down. `step` receives the delta and the stepped element.
function bindStepper(container, selector, step) {
  const adjust = (e, delta) => {
    const stepped = e.target?.closest?.(selector);
    if (!stepped) return;
    e.preventDefault?.();
    step(delta, stepped);
  };
  container.addEventListener('click', (e) => adjust(e, 1));
  container.addEventListener('contextmenu', (e) => adjust(e, -1));
  container.addEventListener('auxclick', (e) => {
    if (e.button === 1) adjust(e, -1);
  });
  container.addEventListener('wheel', (e) => adjust(e, e.deltaY < 0 ? 1 : -1));
}

// Both seats' Force counters on the table's right edge, the `far` seat's above the midline and the
// `near` seat's below it. A seated `viewer` steps their own half, and the other seat's while that
// seat keeps it open.
export function renderForceCounter(container, { shown, seats, near, far, viewer }) {
  container.hidden = !shown;
  if (!shown) return;
  const seatCount = (seatId, side) => {
    const seat = seats[seatId];
    const editable = Boolean(viewer) && (seatId === viewer || seat?.force_counter_open !== false);
    const half = node('div', `force-counter-seat ${side} ${editable ? 'is-editable' : 'read-only'}`);
    half.dataset.seat = seatId;
    half.append(node('span', 'force-counter-value', String(seat?.force_counter ?? 0)));
    if (seat?.name) half.title = `${seat.name} Force`;
    return half;
  };
  container.replaceChildren(seatCount(far, 'opponent'), seatCount(near, 'self'));
}
