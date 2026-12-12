const KEY = 'yasuki.play-settings.v1';

// The ranges the settings sliders offer, in pixels of card and preview width.
export const CARD_WIDTH = { min: 60, max: 130, initial: 81 };
export const PREVIEW_WIDTH = { min: 240, max: 640, initial: 400 };
// The Force counter's numeral size, in pixels.
export const FORCE_COUNTER_SIZE = { min: 12, max: 40, initial: 17 };
// The cap .card-view in play.css puts on a preview's width, as a share of the window height (its
// 60dvh), so that the taller card it draws stays on screen.
const PREVIEW_HEIGHT_SHARE = 0.6;

// The widest preview this window can show, which is where the preview size slider stops.
export function previewWidthMax(viewportHeight) {
  const fits = Math.floor(viewportHeight * PREVIEW_HEIGHT_SHARE);
  return Math.max(PREVIEW_WIDTH.min, Math.min(PREVIEW_WIDTH.max, fits));
}

// localStorage, so the settings stay with this browser: card size depends on the screen it plays on.
// Access is best-effort: privacy modes throw on read, writes can hit quota, and neither may break
// the table.
function storage() {
  try {
    return globalThis.localStorage || null;
  } catch (_) {
    return null;
  }
}

function within(value, range) {
  if (!Number.isFinite(value)) return range.initial;
  return Math.min(range.max, Math.max(range.min, Math.round(value)));
}

// The settings a stored entry holds, each number kept inside its slider's range, so a stale or
// hand-edited entry falls back to the initial value instead of breaking the board.
export function parsePlaySettings(raw) {
  let stored = null;
  try {
    stored = JSON.parse(raw);
  } catch (_) {
    stored = null;
  }
  return {
    cardWidth: within(stored?.cardWidth, CARD_WIDTH),
    previewWidth: within(stored?.previewWidth, PREVIEW_WIDTH),
    forceCounterSize: within(stored?.forceCounterSize, FORCE_COUNTER_SIZE),
    startRailCollapsed: stored?.startRailCollapsed === true,
    muteChatToasts: stored?.muteChatToasts === true,
    opponentsAdjustForce: stored?.opponentsAdjustForce !== false,
  };
}

export function loadPlaySettings() {
  let raw = null;
  try {
    raw = storage()?.getItem(KEY) ?? null;
  } catch (_) {
    raw = null;
  }
  return parsePlaySettings(raw);
}

export function savePlaySettings(settings) {
  try {
    storage()?.setItem(KEY, JSON.stringify(settings));
  } catch (_) {
    /* quota or disabled */
  }
}
