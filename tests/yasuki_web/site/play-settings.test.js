import { describe, it, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import {
  loadPlaySettings,
  parsePlaySettings,
  previewWidthMax,
  savePlaySettings,
} from '../../../src/yasuki_web/static/site/play-settings.js';

const INITIAL = {
  cardWidth: 81,
  previewWidth: 400,
  forceCounterSize: 17,
  startRailCollapsed: false,
  muteChatToasts: false,
  opponentsAdjustForce: true,
};

function fakeStorage() {
  const map = new Map();
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
  };
}

const original = globalThis.localStorage;
afterEach(() => {
  globalThis.localStorage = original;
});

describe('parsePlaySettings', () => {
  it('gives the initial settings for a missing or unreadable entry', () => {
    assert.deepEqual(parsePlaySettings(null), INITIAL);
    assert.deepEqual(parsePlaySettings('{not json'), INITIAL);
  });

  it('keeps each stored number inside its slider range', () => {
    const stored = JSON.stringify({
      cardWidth: 500,
      previewWidth: 10,
      forceCounterSize: 99,
      startRailCollapsed: true,
      opponentsAdjustForce: false,
    });

    assert.deepEqual(parsePlaySettings(stored), {
      cardWidth: 130,
      previewWidth: 240,
      forceCounterSize: 40,
      startRailCollapsed: true,
      muteChatToasts: false,
      opponentsAdjustForce: false,
    });
  });
});

describe('previewWidthMax', () => {
  it('stops at the widest preview the window height leaves room for, within the slider range', () => {
    assert.equal(previewWidthMax(1200), 640);
    assert.equal(previewWidthMax(850), 510);
    assert.equal(previewWidthMax(300), 240);
  });
});

describe('play settings persistence', () => {
  it('round-trips saved settings', () => {
    globalThis.localStorage = fakeStorage();
    const settings = {
      cardWidth: 96,
      previewWidth: 520,
      forceCounterSize: 24,
      startRailCollapsed: true,
      muteChatToasts: true,
      opponentsAdjustForce: false,
    };

    savePlaySettings(settings);

    assert.deepEqual(loadPlaySettings(), settings);
  });

  it('loads the initial settings and never throws without localStorage', () => {
    globalThis.localStorage = undefined;

    savePlaySettings({ ...INITIAL, cardWidth: 100 });

    assert.deepEqual(loadPlaySettings(), INITIAL);
  });
});
