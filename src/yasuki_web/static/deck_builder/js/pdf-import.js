import { fetchJSON } from './api.js';
import { coverCrop } from './art.js';
import { deckSide } from './helpers.js';

const HASH_ROWS = 16;
const HASH_COLUMNS = 16;

// Integer Rec. 601 luma weights, as yasuki_core.image_hash has them.
const RED_WEIGHT = 299;
const GREEN_WEIGHT = 587;
const BLUE_WEIGHT = 114;

// Bits two hashes may differ in and still show the same card. An OOTV render sits within 7 bits of
// our image of the same printing and within 18 of our pre-errata image of an errata'd one, while
// the nearest different card is at least 54 bits away.
export const MAX_MATCH_DISTANCE = 32;

// Bits an image's rows outside the art window may differ in from a printing for the image to be
// that printing's frame. Simulated art swaps sit within 17 bits of their frame's printing when
// the two cards share a layout and within 24 when they do not, while an image that is no card at
// all is 24 or more from everything.
export const MAX_FRAME_DISTANCE = 20;

// Bits an image's rows over the art window may differ in from the printing whose frame it has and
// still carry that printing's own art. A genuine render sits within 6 bits there, and an art swap
// at least 18 away.
export const MAX_ART_DISTANCE = 12;

// Bits the nearest other card's art must be farther than the nearest printing's for that printing
// to be the source of an art swap's art. Unrelated art sits about as far from every card, so its
// two nearest are within 3 bits of each other. Of 100 random swaps, the 80 whose nearest art led
// by 20 or more all named the true source, and 8 named a wrong one, each with a lead of 3 or less.
export const MIN_ART_GAP = 20;

// Bits the nearest other card must be farther than the nearest printing for an image to be that
// printing's card. Some cards share art, and 25 of our images have another card's image within 8
// bits, where a render's own few bits of drift can put the wrong card nearest.
export const MIN_CARD_GAP = 8;

// A card is 63.5 x 90 mm. An image whose shape is farther than this share from that is a logo or a
// page background, and is not read as a card.
const CARD_ASPECT = 63.5 / 90;
const CARD_ASPECT_TOLERANCE = 0.15;

// Distinct images a deck sheet may hold. A PDF with more is some other document.
export const MAX_SHEET_IMAGES = 500;

// An import that failed for a reason the user can be told: 'server' when the card database could
// not be asked, 'too-many-images' when the PDF is not a deck sheet.
export class PdfImportError extends Error {
  constructor(reason, options) {
    super(reason, options);
    this.reason = reason;
  }
}

const FAILURE_MESSAGE = {
  server: 'Import failed: could not reach the card database. Try again in a minute.',
  'too-many-images': 'Import failed: that PDF holds too many images to be a deck sheet.',
};

// What to tell the user about an error `deckYamlFromPdf` threw.
export function importFailureMessage(error) {
  return FAILURE_MESSAGE[error.reason] ?? 'Import failed: could not read the card images in that PDF.';
}

// Width and height of the shape an art window is trimmed to before it is hashed, as
// yasuki_core.card_art.ART_HASH_ASPECT has it.
const ART_HASH_ASPECT = [3, 2];

const SECTION_LABEL = { PRE_GAME: 'Pre-Game', DYNASTY: 'Dynasty', FATE: 'Fate' };

function cellEdges(length, cells) {
  return Array.from({ length: cells + 1 }, (_, i) => Math.floor((i * length) / cells));
}

// Each pixel's cell along one axis, so the pixel loop below indexes instead of searching.
function cellOfEach(length, cells) {
  const edges = cellEdges(length, cells);
  const cellOf = new Uint8Array(length);
  for (let cell = 0; cell < cells; cell++) cellOf.fill(cell, edges[cell], edges[cell + 1]);
  return cellOf;
}

// Difference hash of an image, the same bits yasuki_core.image_hash.dhash computes on the server:
// whether each cell of a 16 x 17 grid is darker than its right-hand neighbor. Integer arithmetic
// throughout, so the two implementations agree exactly. `pixels` holds `channels` bytes per pixel
// (3 or 4), red, green, blue first.
export function dhash(pixels, width, height, channels) {
  const gridColumns = HASH_COLUMNS + 1;
  const rowOf = cellOfEach(height, HASH_ROWS);
  const columnOf = cellOfEach(width, gridColumns);
  const sums = new Float64Array(HASH_ROWS * gridColumns);

  for (let y = 0; y < height; y++) {
    const rowStart = rowOf[y] * gridColumns;
    for (let x = 0; x < width; x++) {
      const offset = (y * width + x) * channels;
      sums[rowStart + columnOf[x]] +=
        RED_WEIGHT * pixels[offset] + GREEN_WEIGHT * pixels[offset + 1] + BLUE_WEIGHT * pixels[offset + 2];
    }
  }

  // Cells in a row share a height, so comparing means needs only each cell's width.
  const columnEdges = cellEdges(width, gridColumns);
  const widths = Array.from({ length: gridColumns }, (_, i) => columnEdges[i + 1] - columnEdges[i]);

  let hex = '';
  let nibble = 0;
  for (let row = 0; row < HASH_ROWS; row++) {
    for (let column = 0; column < HASH_COLUMNS; column++) {
      const left = sums[row * gridColumns + column];
      const right = sums[row * gridColumns + column + 1];
      nibble = (nibble << 1) | (right * widths[column] > left * widths[column + 1] ? 1 : 0);
      if (column % 4 === 3) {
        hex += nibble.toString(16);
        nibble = 0;
      }
    }
  }
  return hex;
}

const BYTES_PER_PIXEL = { 2: 3, 3: 4 }; // pdf.js ImageKind.RGB_24BPP and RGBA_32BPP

function isCardSized(width, height) {
  const isCardShaped = Math.abs(width / height / CARD_ASPECT - 1) <= CARD_ASPECT_TOLERANCE;
  return isCardShaped && width > HASH_COLUMNS && height >= HASH_ROWS;
}

function resolvedImage(page, objectId) {
  const store = objectId.startsWith('g_') ? page.commonObjs : page.objs;
  return new Promise((resolve) => store.get(objectId, resolve));
}

// The distinct images a PDF draws: a Map of dhash -> { count, page, pixels, width, height, channels },
// in first-drawn order. A sheet of card images draws one image per card copy, so the counts are the
// decklist's. `page` is the first page the image appears on, and the pixels stay so that an image
// no printing matches can be shown to the user. An image that is not card-shaped, or that pdf.js
// could not decode, is passed over. `onPage(pagesRead, pageCount)` runs after each page, and
// aborting `signal` stops the read between pages with the signal's AbortError.
export async function readCardImages(pdfjs, data, { onPage = () => {}, signal } = {}) {
  // Decoding on the main data path returns raw pixel arrays in every browser, where the defaults
  // may hand back an ImageBitmap that needs a canvas to read.
  const loading = pdfjs.getDocument({
    data,
    isOffscreenCanvasSupported: false,
    isImageDecoderSupported: false,
    isEvalSupported: false,
  });
  const images = new Map();
  try {
    const pdf = await loading.promise;

    for (let pageNumber = 1; pageNumber <= pdf.numPages; pageNumber++) {
      signal?.throwIfAborted();
      const page = await pdf.getPage(pageNumber);
      const operators = await page.getOperatorList();
      const digestOf = new Map();

      for (let i = 0; i < operators.fnArray.length; i++) {
        if (operators.fnArray[i] !== pdfjs.OPS.paintImageXObject) continue;
        const objectId = operators.argsArray[i][0];
        if (!digestOf.has(objectId)) {
          const { data: pixels, width, height, kind } = (await resolvedImage(page, objectId)) ?? {};
          const channels = BYTES_PER_PIXEL[kind];
          const hashable = channels && pixels && isCardSized(width, height);
          const digest = hashable ? dhash(pixels, width, height, channels) : null;
          digestOf.set(objectId, digest);
          if (digest && !images.has(digest)) {
            if (images.size === MAX_SHEET_IMAGES) throw new PdfImportError('too-many-images');
            images.set(digest, { count: 0, page: pageNumber, pixels, width, height, channels });
          }
        }
        const digest = digestOf.get(objectId);
        if (digest) images.get(digest).count++;
      }
      page.cleanup();
      onPage(pageNumber, pdf.numPages);
    }
  } finally {
    await loading.destroy();
  }
  return images;
}

// An image's pixels as the RGBA bytes a canvas ImageData takes.
export function rgbaPixels({ pixels, width, height, channels }) {
  if (channels === 4) return new Uint8ClampedArray(pixels);
  const rgba = new Uint8ClampedArray(width * height * 4).fill(255);
  for (let i = 0; i < width * height; i++) rgba.set(pixels.subarray(i * 3, i * 3 + 3), i * 4);
  return rgba;
}

// Hash of an image's art window, the bits the server stores as each printing's art_dhash: the
// window `rect` gives as (left, top, right, bottom) fractions of the image, trimmed to a fixed
// shape as yasuki_core.card_art.art_hash_box trims it.
export function artWindowDigest({ pixels, width, height, channels }, rect) {
  const window = rect.map((edge, i) => Math.round(edge * (i % 2 === 0 ? width : height)));
  const [left, top, right, bottom] = coverCrop(window, ...ART_HASH_ASPECT);

  const cropWidth = right - left;
  const crop = new Uint8Array(cropWidth * (bottom - top) * channels);
  for (let y = top; y < bottom; y++) {
    const rowStart = (y * width + left) * channels;
    crop.set(pixels.subarray(rowStart, rowStart + cropWidth * channels), (y - top) * cropWidth * channels);
  }
  return dhash(crop, cropWidth, bottom - top, channels);
}

// A printing as a decklist line names it.
export function printingName(printing) {
  return `${printing.extended_title || printing.name} [${printing.set_name}]`;
}

// An art swap hashes nearest the card its art came from, so it is recognized by parts: its rows
// outside the art window are a printing's, and its rows over the art are not that printing's.
function isArtSwap(match) {
  const { frame } = match;
  return frame.distance <= MAX_FRAME_DISTANCE && frame.art_distance > MAX_ART_DISTANCE;
}

// The art window hash of each image that is an art swap: a Map of the image's dhash -> the hash of
// its art, cut by the art rect of the printing whose frame it has. `matches[i]` answers the i-th
// image of `images`.
export function swapArtDigests(images, matches) {
  const artDigests = new Map();
  [...images].forEach(([digest, image], i) => {
    if (matches[i] && isArtSwap(matches[i])) {
      artDigests.set(digest, artWindowDigest(image, matches[i].frame.art_rect));
    }
  });
  return artDigests;
}

// What one image's matches say it is: `{ line, side }` for a decklist line and the deck it goes
// in, `{ unidentified }` with the fields that report it, or `{}` for a back face. `art` is the
// printing with the nearest art, which only an art swap has.
function readImage(match, art) {
  if (!match) return { unidentified: { guess: null } };
  const { frame } = match;
  const leadOf = (nearest) => (nearest.runner_up_distance ?? Infinity) - nearest.distance;

  if (isArtSwap(match)) {
    if (!art || leadOf(art) < MIN_ART_GAP) return { unidentified: { guess: frame, customArt: true } };
    if (frame.is_back) return {};
    return { line: `${printingName(frame)} {art: ${printingName(art)}}`, side: deckSide(frame) };
  }
  if (match.distance > MAX_MATCH_DISTANCE || frame.card_id !== match.card_id) return { unidentified: { guess: match } };
  if (match.is_back) return {};
  if (leadOf(match) < MIN_CARD_GAP) return { unidentified: { guess: match, ambiguous: true } };
  return { line: printingName(match), side: deckSide(match) };
}

// The decklist YAML for the server's matches, in the grammar parseDeckYaml reads. `matches[i]`
// answers the i-th image of `images`, and `artMatches` maps an art swap's dhash to the printing
// with the nearest art. `name` is the deck's, `identified` counts the card copies listed, and
// `unidentified` holds each image left out, with the printing it most likely shows as its `guess`.
//
// An art swap whose art has a clear source is listed as the frame's card with an `{art: ...}`
// suffix, which the import rebuilds as a custom print. One whose art no printing leads for is left
// out with `customArt` set and the frame's printing as its guess. An image is also left out when
// no printing is near enough, when its frame rows name a different card than the whole image
// does, or, with `ambiguous` set, when another card is about as near as the nearest. A flip card's
// back face is neither listed nor unidentified: its front face already lists the card.
export function deckYamlFromMatches(name, images, matches, artMatches) {
  const sections = { PRE_GAME: new Map(), DYNASTY: new Map(), FATE: new Map() };
  const unidentified = [];
  let identified = 0;

  [...images].forEach(([digest, image], i) => {
    const reading = readImage(matches[i], artMatches.get(digest));
    if (reading.unidentified) unidentified.push({ ...image, ...reading.unidentified });
    if (!reading.line) return;
    const section = sections[reading.side];
    section.set(reading.line, (section.get(reading.line) || 0) + image.count);
    identified += image.count;
  });

  const lines = [`name: ${name}`];
  for (const side of ['PRE_GAME', 'DYNASTY', 'FATE']) {
    if (sections[side].size === 0) continue;
    lines.push('', `${SECTION_LABEL[side]}:`);
    for (const [line, count] of sections[side]) lines.push(`  - ${count}x ${line}`);
  }
  return { name, yaml: lines.join('\n') + '\n', identified, unidentified };
}

// Digests sent in one request. A sheet is matched a batch at a time so that the import can show
// how far along it is.
const MATCH_BATCH = 10;

// The server's matches for `digests`, asked for a batch at a time. `onBatch(done, total)` runs
// after each batch, and aborting `signal` stops between batches. A request the server does not
// answer raises a PdfImportError with reason 'server'.
async function postDigests(url, digests, onBatch, signal) {
  const matches = [];
  for (let start = 0; start < digests.length; start += MATCH_BATCH) {
    signal?.throwIfAborted();
    let response;
    try {
      response = await fetchJSON(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ digests: digests.slice(start, start + MATCH_BATCH) }),
      });
    } catch (cause) {
      throw new PdfImportError('server', { cause });
    }
    matches.push(...response.matches);
    onBatch(matches.length, digests.length);
  }
  return matches;
}

// Where each step of the import starts on the whole-import bar. Reading ends where identifying
// cards starts, and so on. The last stretch, from ADDING_STARTS to 1, belongs to the caller, which
// adds the cards to the deck.
const READING_STARTS = 0.05;
const MATCHING_CARDS_STARTS = 0.5;
const MATCHING_ART_STARTS = 0.7;
export const ADDING_STARTS = 0.85;

// Read a PDF sheet of card images into a decklist: hash each image in the browser, ask the server
// which printing each hash is nearest, ask again whose art each art swap carries, and write the
// result as decklist YAML for the normal import. Returns null for a PDF that holds no images.
// `onProgress(fraction, label, stepFraction)` reports how far along the whole read is, what it is
// doing, and how far along the current step is. Aborting `signal` stops the read with the signal's
// AbortError.
export async function deckYamlFromPdf(file, api, { onProgress, signal }) {
  const step = (start, end, doing) => (done, total) =>
    onProgress(start + ((end - start) * done) / total, `${doing} ${done} of ${total}`, done / total);

  onProgress(0, 'Opening the PDF');
  const pdfjs = await import('../vendor/pdfjs/pdf.min.mjs');
  pdfjs.GlobalWorkerOptions.workerSrc = new URL('../vendor/pdfjs/pdf.worker.min.mjs', import.meta.url).href;

  const onPage = step(READING_STARTS, MATCHING_CARDS_STARTS, 'Reading page');
  const images = await readCardImages(pdfjs, new Uint8Array(await file.arrayBuffer()), { onPage, signal });
  if (images.size === 0) return null;

  const onCards = step(MATCHING_CARDS_STARTS, MATCHING_ART_STARTS, 'Identifying card');
  onCards(0, images.size);
  const matches = await postDigests(`${api}/cards/match-images`, [...images.keys()], onCards, signal);

  const artDigests = swapArtDigests(images, matches);
  const onArt = step(MATCHING_ART_STARTS, ADDING_STARTS, 'Identifying custom art');
  const found = await postDigests(`${api}/cards/match-art`, [...artDigests.values()], onArt, signal);
  const artMatches = new Map([...artDigests.keys()].map((digest, i) => [digest, found[i]]));

  return deckYamlFromMatches(file.name.replace(/\.pdf$/i, ''), images, matches, artMatches);
}
