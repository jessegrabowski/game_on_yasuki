import { afterEach, beforeEach, describe, it, mock } from 'node:test';
import assert from 'node:assert/strict';

import * as pdfjs from '../../../src/yasuki_web/static/deck_builder/vendor/pdfjs/pdf.min.mjs';
import {
  MAX_ART_DISTANCE,
  MAX_FRAME_DISTANCE,
  MAX_MATCH_DISTANCE,
  MIN_ART_GAP,
  MIN_CARD_GAP,
  artRectKey,
  artWindowDigests,
  deckYamlFromMatches,
  deckYamlFromPdf,
  dhash,
  importFailureMessage,
  readCardImages,
  swapArtDigests,
  thumbnail,
} from '../../../src/yasuki_web/static/deck_builder/js/pdf-import.js';
import { setArtLayout } from '../../../src/yasuki_web/static/deck_builder/js/art.js';

pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  '../../../src/yasuki_web/static/deck_builder/vendor/pdfjs/pdf.worker.min.mjs',
  import.meta.url,
).href;

const WIDTH = 40;
const HEIGHT = 33;

// tests/yasuki_core/test_image_hash.py hashes the same image and expects the same digest, which is
// what holds the JavaScript and Python implementations to one definition.
const REFERENCE_DIGEST = 'fda9fdabfdabfdaafdaafd2af92ae92a992a3929fb29fb21fb65fb45fb6df35d';
const REFERENCE_ART_DIGEST = 'f39af39bfb9bfb9bfb9bfb9bfbbbf1bbf7bbe7b3b7b777b7f7b7f7b6f7b7f7b7';
const REFERENCE_WIDE_ART_DIGEST = 'f7c8f7c6f7cef7cef74ef59ee39eeb9eef9eaf9caf9cef9cef9ce79ce79cef9c';
const MODERN_PERSONALITY_RECT = [0.048, 0.108, 0.955, 0.606];
// A window wider than 3:2 whose height in the enlarged image is odd, so its trimmed width ends in .5.
const WIDE_RECT = [0.1, 0.2, 0.9, 0.55];

function image(channelsAt, width = WIDTH, height = HEIGHT) {
  const pixels = new Uint8Array(width * height * 3);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) pixels.set(channelsAt(x, y), (y * width + x) * 3);
  }
  return pixels;
}

const REFERENCE = image((x, y) => [(7 * x + 13 * y) % 256, (x * x + 3 * y) % 256, (x * y) % 256]);
const OTHER = image((x, y) => [(x * y) % 256, (5 * x + y * y) % 256, (11 * y) % 256]);

// Images in a card's 63.5 x 90 shape, which the reference image is not.
const CARD_WIDTH = 40;
const CARD_HEIGHT = 56;
const card = (channelsAt) => ({ pixels: image(channelsAt, CARD_WIDTH, CARD_HEIGHT), width: CARD_WIDTH, height: CARD_HEIGHT });
const CARD = card((x, y) => [(7 * x + 13 * y) % 256, (x * x + 3 * y) % 256, (x * y) % 256]);
const OTHER_CARD = card((x, y) => [(x * y) % 256, (5 * x + y * y) % 256, (11 * y) % 256]);
const LOGO = { pixels: REFERENCE, width: WIDTH, height: HEIGHT };
// Pixels of seeded noise, so that images of different seeds have different digests.
const noise = (seed) => () => {
  seed = (seed * 1103515245 + 12345) % 2147483648;
  return [seed % 256, (seed >> 8) % 256, (seed >> 16) % 256];
};
const digestOf = ({ pixels, width, height }) => dhash(pixels, width, height, 3);

// A PDF holding `images` as uncompressed RGB image objects. `pages[p]` lists, by index into
// `images`, what page p draws, in order.
function sheetPdf(images, pages) {
  const latin1 = (text) => Uint8Array.from(text, (c) => c.charCodeAt(0));
  const stream = (dict, bytes) => [latin1(`<< ${dict} /Length ${bytes.length} >>\nstream\n`), bytes, latin1('\nendstream')];

  const firstImage = 3 + 2 * pages.length;
  const xobjects = images.map((_, i) => `/Im${i} ${firstImage + i} 0 R`).join(' ');
  const kids = pages.map((_, p) => `${3 + 2 * p} 0 R`).join(' ');
  const objects = [
    [latin1('<< /Type /Catalog /Pages 2 0 R >>')],
    [latin1(`<< /Type /Pages /Kids [${kids}] /Count ${pages.length} >>`)],
    ...pages.flatMap((draws, p) => [
      [latin1(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents ${4 + 2 * p} 0 R /Resources << /XObject << ${xobjects} >> >> >>`)],
      stream('', latin1(draws.map((i) => `q 100 0 0 100 0 0 cm /Im${i} Do Q`).join('\n'))),
    ]),
    ...images.map(({ pixels, width, height }) =>
      stream(`/Type /XObject /Subtype /Image /Width ${width} /Height ${height} /ColorSpace /DeviceRGB /BitsPerComponent 8`, pixels),
    ),
  ];

  const chunks = [latin1('%PDF-1.3\n')];
  const size = () => chunks.reduce((total, chunk) => total + chunk.length, 0);
  const offsets = objects.map((parts, i) => {
    const offset = size();
    chunks.push(latin1(`${i + 1} 0 obj\n`), ...parts, latin1('\nendobj\n'));
    return offset;
  });
  const xrefStart = size();
  const entries = offsets.map((offset) => `${String(offset).padStart(10, '0')} 00000 n \n`).join('');
  chunks.push(
    latin1(`xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${entries}`),
    latin1(`trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefStart}\n%%EOF\n`),
  );

  const pdf = new Uint8Array(size());
  let position = 0;
  for (const chunk of chunks) {
    pdf.set(chunk, position);
    position += chunk.length;
  }
  return pdf;
}

describe('dhash', () => {
  it('matches the digest the Python implementation gives the reference image', () => {
    assert.equal(dhash(REFERENCE, WIDTH, HEIGHT, 3), REFERENCE_DIGEST);
  });

  it('skips the alpha byte of four-channel pixels', () => {
    const rgba = new Uint8Array(WIDTH * HEIGHT * 4).fill(255);
    for (let i = 0; i < WIDTH * HEIGHT; i++) rgba.set(REFERENCE.subarray(i * 3, i * 3 + 3), i * 4);

    assert.equal(dhash(rgba, WIDTH, HEIGHT, 4), REFERENCE_DIGEST);
  });
});

describe('readCardImages', () => {
  it('counts how many times the PDF draws each image across its pages and keeps its pixels', async () => {
    const pagesRead = [];
    const onPage = (read, total) => pagesRead.push([read, total]);
    const pdf = sheetPdf([CARD, OTHER_CARD], [[0, 0], [1, 0]]);

    const images = await readCardImages(pdfjs, pdf, { artRects: [MODERN_PERSONALITY_RECT], onPage });

    assert.deepEqual([...images.keys()], [digestOf(CARD), digestOf(OTHER_CARD)]);
    assert.deepEqual([...images.values()].map((image) => [image.count, image.page]), [[3, 1], [1, 2]]);
    assert.deepEqual(pagesRead, [[1, 2], [2, 2]]);
  });

  it('keeps a thumbnail and the art hashes of each image in place of its pixels', async () => {
    const images = await readCardImages(pdfjs, sheetPdf([CARD], [[0]]), { artRects: [MODERN_PERSONALITY_RECT] });

    const image = images.get(digestOf(CARD));
    assert.deepEqual(Object.keys(image), ['count', 'page', 'thumbnail', 'artDigests']);
    assert.deepEqual(image.thumbnail, thumbnail(CARD.pixels, CARD_WIDTH, CARD_HEIGHT, 3));
    assert.deepEqual(image.artDigests, artWindowDigests(CARD.pixels, CARD_WIDTH, CARD_HEIGHT, 3, [MODERN_PERSONALITY_RECT]));
    assert.equal(image.artDigests.size, 1);
  });

  it('passes over an image that is not shaped like a card', async () => {
    const images = await readCardImages(pdfjs, sheetPdf([LOGO, CARD], [[0, 1]]), { artRects: [] });

    assert.deepEqual([...images.keys()], [digestOf(CARD)]);
  });

  it('stops with the abort error of a signal that was aborted', async () => {
    const signal = AbortSignal.abort();

    await assert.rejects(readCardImages(pdfjs, sheetPdf([CARD], [[0]]), { artRects: [], signal }), { name: 'AbortError' });
  });

  it('destroys the document when the PDF cannot be read', async () => {
    let destroyed = false;
    const getDocument = (source) => {
      const loading = pdfjs.getDocument(source);
      const destroy = loading.destroy.bind(loading);
      loading.destroy = () => {
        destroyed = true;
        return destroy();
      };
      return loading;
    };
    const notAPdf = Uint8Array.from('not a pdf', (c) => c.charCodeAt(0));

    await assert.rejects(readCardImages({ OPS: pdfjs.OPS, getDocument }, notAPdf, { artRects: [] }));
    assert.equal(destroyed, true);
  });
});

describe('deckYamlFromPdf', () => {
  const file = { name: 'Sheet.pdf', arrayBuffer: async () => sheetPdf([CARD, OTHER_CARD], [[0, 1, 0]]).buffer };
  const options = { onProgress: () => {}, signal: undefined };
  const respondWith = (response) => mock.method(globalThis, 'fetch', async () => response);
  beforeEach(() => setArtLayout({ rects: { '2016+|Personality': MODERN_PERSONALITY_RECT } }));
  afterEach(() => mock.restoreAll());

  it('lists the printings the server matches to the images', async () => {
    const matches = [match('Farm', { decks: ['Dynasty'] }), match('Strike')];
    const fetched = respondWith({ ok: true, json: async () => ({ matches }) });

    const result = await deckYamlFromPdf(file, '/api', options);

    assert.equal(result.yaml, 'name: Sheet\n\nDynasty:\n  - 2x Farm [Set]\n\nFate:\n  - 1x Strike [Set]\n');
    const [url, request] = fetched.mock.calls[0].arguments;
    assert.equal(url, '/api/cards/match-images');
    assert.deepEqual(JSON.parse(request.body), { digests: [digestOf(CARD), digestOf(OTHER_CARD)] });
  });

  it('asks whose art an art swap carries and lists it as a custom print', async () => {
    const swap = match('Donor', { distance: 20, frame: swapFrame });
    const donor = printing('Donor', { set_name: 'Other Set', distance: 4, runner_up_distance: 4 + MIN_ART_GAP });
    const answers = { '/api/cards/match-images': [swap, match('Strike')], '/api/cards/match-art': [donor] };
    const fetched = mock.method(globalThis, 'fetch', async (url) => ({
      ok: true,
      json: async () => ({ matches: answers[url] }),
    }));

    const result = await deckYamlFromPdf(file, '/api', options);

    assert.equal(result.yaml, 'name: Sheet\n\nFate:\n  - 2x Frame [Set] {art: Donor [Other Set]}\n  - 1x Strike [Set]\n');
    const [url, request] = fetched.mock.calls[1].arguments;
    assert.equal(url, '/api/cards/match-art');
    assert.equal(JSON.parse(request.body).digests.length, 1);
  });

  it('asks the server twenty images at a time and keeps the answers in image order', async () => {
    const cards = Array.from({ length: 21 }, (_, i) => card(noise(i + 1)));
    const sheet = { name: 'Sheet.pdf', arrayBuffer: async () => sheetPdf(cards, [cards.map((_, i) => i)]).buffer };
    const names = new Map(cards.map((image, i) => [digestOf(image), `Card ${i}`]));
    const fetched = mock.method(globalThis, 'fetch', async (url, request) => ({
      ok: true,
      json: async () => ({ matches: JSON.parse(request.body).digests.map((digest) => match(names.get(digest))) }),
    }));

    const { yaml } = await deckYamlFromPdf(sheet, '/api', options);

    assert.deepEqual(fetched.mock.calls.map((call) => JSON.parse(call.arguments[1].body).digests.length), [20, 1]);
    assert.deepEqual(yaml.match(/Card \d+/g), cards.map((_, i) => `Card ${i}`));
  });

  it('stops with the abort error when the import is cancelled during a request', async () => {
    const cancelling = new AbortController();
    mock.method(globalThis, 'fetch', async () => {
      cancelling.abort();
      throw cancelling.signal.reason;
    });

    await assert.rejects(deckYamlFromPdf(file, '/api', { ...options, signal: cancelling.signal }), { name: 'AbortError' });
  });

  it('raises a server failure when the card database does not answer', async () => {
    respondWith({ ok: false, status: 429, statusText: 'Too Many Requests' });

    const failure = await deckYamlFromPdf(file, '/api', options).catch((error) => error);

    assert.equal(failure.reason, 'server');
    assert.match(importFailureMessage(failure), /could not reach the card database/);
    assert.match(importFailureMessage(new Error('bad xref')), /could not read the card images/);
  });
});

describe('thumbnail', () => {
  it('averages the block of the image each of its pixels covers, as opaque RGBA', () => {
    const pixels = Uint8Array.of(0, 10, 20, 2, 30, 40, 100, 0, 0, 200, 0, 0);

    assert.deepEqual(thumbnail(pixels, 4, 1, 3, 2), { pixels: Uint8ClampedArray.of(1, 20, 30, 255, 150, 0, 0, 255), width: 2, height: 1 });
  });

  it('keeps an image no wider than the limit at its own size', () => {
    const { pixels, width, height } = thumbnail(Uint8Array.of(1, 2, 3, 4, 5, 6), 2, 1, 3, 2);

    assert.deepEqual([[...pixels], width, height], [[1, 2, 3, 255, 4, 5, 6, 255], 2, 1]);
  });
});

function enlarged(pixels, factor) {
  const out = new Uint8Array(WIDTH * factor * HEIGHT * factor * 3);
  for (let y = 0; y < HEIGHT * factor; y++) {
    for (let x = 0; x < WIDTH * factor; x++) {
      const source = (Math.floor(y / factor) * WIDTH + Math.floor(x / factor)) * 3;
      out.set(pixels.subarray(source, source + 3), (y * WIDTH * factor + x) * 3);
    }
  }
  return { pixels: out, width: WIDTH * factor, height: HEIGHT * factor, channels: 3 };
}

describe('artWindowDigests', () => {
  it('matches the digests the Python implementation gives the enlarged reference image', () => {
    const { pixels, width, height, channels } = enlarged(REFERENCE, 4);

    const digests = artWindowDigests(pixels, width, height, channels, [MODERN_PERSONALITY_RECT, WIDE_RECT]);

    assert.deepEqual([...digests], [
      [artRectKey(MODERN_PERSONALITY_RECT), REFERENCE_ART_DIGEST],
      [artRectKey(WIDE_RECT), REFERENCE_WIDE_ART_DIGEST],
    ]);
  });

  it('leaves out a window too small to hash', () => {
    assert.equal(artWindowDigests(REFERENCE, WIDTH, HEIGHT, 3, [[0.4, 0.4, 0.6, 0.6]]).size, 0);
  });
});

const printing = (name, fields) => ({ card_id: name, name, set_name: 'Set', decks: ['Fate'], is_back: false, ...fields });
// A genuine render: the whole image and its frame rows name one printing, whose art it carries.
const match = (name, fields) => ({
  ...printing(name, { distance: 0 }),
  frame: printing(name, { distance: 0, art_distance: 0, art_rect: MODERN_PERSONALITY_RECT }),
  ...fields,
});
const swapFrame = printing('Frame', {
  distance: MAX_FRAME_DISTANCE,
  art_distance: MAX_ART_DISTANCE + 1,
  art_rect: MODERN_PERSONALITY_RECT,
});

describe('swapArtDigests', () => {
  it('gives each art swap the art hash cut with its frame\'s art rect', () => {
    const artDigests = new Map([
      [artRectKey(WIDE_RECT), 'wide'],
      [artRectKey(MODERN_PERSONALITY_RECT), 'personality'],
    ]);
    const images = new Map(['genuine', 'swap', 'other layout'].map((digest) => [digest, { artDigests }]));
    const matches = [
      match('Card'),
      match('Donor', { frame: swapFrame }),
      match('Donor', { frame: { ...swapFrame, art_rect: [0, 0, 1, 1] } }),
    ];

    assert.deepEqual([...swapArtDigests(images, matches)], [['swap', 'personality']]);
  });
});

describe('deckYamlFromMatches', () => {
  const images = (...counts) => new Map(counts.map((count, i) => [`digest${i}`, { count, page: i + 1 }]));
  const noSwaps = new Map();

  it('lists each match under its deck, merging images of one printing', () => {
    const matches = [
      match('Keep', { extended_title: 'Keep of Stone', decks: ['Pre-Game'] }),
      match('Farm', { decks: ['Dynasty'] }),
      match('Strike', { distance: MAX_MATCH_DISTANCE }),
      match('Strike', { distance: 4 }),
    ];

    const { name, yaml, identified, unidentified } = deckYamlFromMatches('Sheet', images(1, 3, 2, 1), matches, noSwaps);

    assert.equal(name, 'Sheet');
    assert.equal(identified, 7);
    assert.deepEqual(unidentified, []);
    assert.equal(
      yaml,
      'name: Sheet\n\nPre-Game:\n  - 1x Keep of Stone [Set]\n\nDynasty:\n  - 3x Farm [Set]\n\nFate:\n  - 3x Strike [Set]\n',
    );
  });

  it('reports an image too far from any printing with its nearest one, and leaves out back faces', () => {
    const far = match('Far', { distance: MAX_MATCH_DISTANCE + 1 });
    const matches = [far, match('Keep', { is_back: true }), match('Strike')];

    const { yaml, identified, unidentified } = deckYamlFromMatches('Sheet', images(2, 1, 1), matches, noSwaps);

    assert.equal(identified, 1);
    assert.deepEqual(unidentified, [{ count: 2, page: 1, guess: far }]);
    assert.equal(yaml, 'name: Sheet\n\nFate:\n  - 1x Strike [Set]\n');
  });

  it('recognizes a sheet when any image is near a printing, whole or by its frame', () => {
    const far = { distance: MAX_MATCH_DISTANCE + 1, frame: { ...swapFrame, distance: MAX_FRAME_DISTANCE + 1 } };
    const nearFrame = { ...far, frame: swapFrame };
    const recognized = (...matches) => deckYamlFromMatches('Sheet', images(...matches.map(() => 1)), matches, noSwaps).recognized;

    assert.equal(recognized(match('Far', far), undefined), false);
    assert.equal(recognized(match('Far', far), match('Strike', { distance: MAX_MATCH_DISTANCE })), true);
    assert.equal(recognized(match('Donor', nearFrame)), true);
  });

  it('reports an image that another card is nearly as near to, unless it is a back face', () => {
    const lead = (bits) => ({ distance: 3, runner_up_distance: 3 + bits });
    const twin = match('Twin', lead(MIN_CARD_GAP - 1));
    const matches = [twin, match('Strike', lead(MIN_CARD_GAP)), match('Keep', { ...lead(0), is_back: true })];

    const { yaml, unidentified } = deckYamlFromMatches('Sheet', images(1, 1, 1), matches, noSwaps);

    assert.deepEqual(unidentified, [{ count: 1, page: 1, guess: twin, ambiguous: true }]);
    assert.equal(yaml, 'name: Sheet\n\nFate:\n  - 1x Strike [Set]\n');
  });

  it('lists an art swap as its frame with the art it borrows only when one printing leads for the art', () => {
    const donor = (gap) => printing('Donor', { set_name: 'Other Set', distance: 30, runner_up_distance: 30 + gap });
    const unclear = match('Donor', { frame: { ...swapFrame, distance: MAX_FRAME_DISTANCE + 1 } });
    const matches = [
      match('Donor', { distance: 20, frame: swapFrame }),
      match('Frame', { distance: 20, frame: swapFrame }),
      unclear,
    ];
    matches.push(match('Donor', { distance: 20, frame: swapFrame }));
    const artMatches = new Map([
      ['digest0', donor(MIN_ART_GAP)],
      ['digest1', donor(MIN_ART_GAP - 1)],
    ]);

    const { yaml, identified, unidentified } = deckYamlFromMatches('Sheet', images(2, 1, 1, 1), matches, artMatches);

    assert.equal(identified, 2);
    assert.deepEqual(unidentified, [
      { count: 1, page: 2, guess: swapFrame, customArt: true },
      { count: 1, page: 3, guess: unclear },
      { count: 1, page: 4, guess: swapFrame, customArt: true },
    ]);
    assert.equal(yaml, 'name: Sheet\n\nFate:\n  - 2x Frame [Set] {art: Donor [Other Set]}\n');
  });
});
