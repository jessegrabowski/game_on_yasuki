import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  concurrencyLimit,
  displayName,
  pluralize,
  titleCase,
  esc,
  deckSide,
  primaryDeck,
  lookupKey,
  stripUnique,
} from '../../../src/yasuki_web/static/deck_builder/js/helpers.js';

describe('lookupKey', () => {
  it('keys a line by its lowercased name, then its set when it gives one', () => {
    assert.equal(lookupKey('◆ Aulus', 'Chaos Reigns Part III'), 'aulus [Chaos Reigns Part III]');
    assert.equal(lookupKey('Aulus', null), 'aulus');
  });
});

describe('stripUnique', () => {
  it('drops the unique marker so a display name resolves to the stored name', () => {
    assert.equal(stripUnique('◆ Anvil of Earth'), 'Anvil of Earth');
    assert.equal(stripUnique(displayName({ name: 'Anvil of Earth', is_unique: true })), 'Anvil of Earth');
  });
  it('leaves a plain name untouched', () => {
    assert.equal(stripUnique('Ambush'), 'Ambush');
    assert.equal(stripUnique(''), '');
  });
});

describe('displayName', () => {
  it('returns name for non-unique card', () => {
    assert.equal(displayName({ name: 'Hida Kisada' }), 'Hida Kisada');
  });

  it('prefixes diamond for unique card', () => {
    assert.equal(displayName({ name: 'Hida Kisada', is_unique: true }), '◆ Hida Kisada');
  });

  it('prefers extended_title when present', () => {
    const card = { name: 'Hida Kisada', extended_title: 'Hida Kisada \u2022 Experienced' };
    assert.equal(displayName(card), 'Hida Kisada \u2022 Experienced');
  });

  it('prefixes diamond on extended_title for unique', () => {
    const card = { name: 'Hida Kisada', extended_title: 'Hida Kisada \u2022 Exp', is_unique: true };
    assert.equal(displayName(card), '\u25C6 Hida Kisada \u2022 Exp');
  });
});

describe('pluralize', () => {
  it('adds s to regular words', () => {
    assert.equal(pluralize('Holding'), 'Holdings');
  });

  it('changes y to ies', () => {
    assert.equal(pluralize('Strategy'), 'Strategies');
  });

  it('adds es for sibilants', () => {
    assert.equal(pluralize('strongbox'), 'strongboxes');
  });

  it('preserves initial capitalization', () => {
    assert.equal(pluralize('event'), 'events');
  });
});

describe('titleCase', () => {
  it('title-cases simple words', () => {
    assert.equal(titleCase('DYNASTY'), 'Dynasty');
    assert.equal(titleCase('FATE'), 'Fate');
  });

  it('replaces underscores with spaces', () => {
    assert.equal(titleCase('PRE_GAME'), 'Pre Game');
  });
});

describe('esc', () => {
  it('escapes HTML entities', () => {
    assert.equal(esc('<b>hi</b>'), '&lt;b&gt;hi&lt;/b&gt;');
    assert.equal(esc('a & b'), 'a &amp; b');
  });
});

describe('deckSide', () => {
  it('maps a Fate card to the FATE bucket', () => {
    assert.equal(deckSide({ decks: ['Fate'] }), 'FATE');
  });

  it('maps a Dynasty card to the DYNASTY bucket', () => {
    assert.equal(deckSide({ decks: ['Dynasty'] }), 'DYNASTY');
  });

  it('maps anything else (Pre-Game, Other, missing) to PRE_GAME', () => {
    assert.equal(deckSide({ decks: ['Pre-Game'] }), 'PRE_GAME');
    assert.equal(deckSide({ decks: ['Other'] }), 'PRE_GAME');
    assert.equal(deckSide({}), 'PRE_GAME');
  });

  it('prefers Fate when a card is in both decks', () => {
    assert.equal(deckSide({ decks: ['Dynasty', 'Fate'] }), 'FATE');
  });
});

describe('primaryDeck', () => {
  it('returns the first deck', () => {
    assert.equal(primaryDeck({ decks: ['Dynasty'] }), 'Dynasty');
  });

  it('returns empty string when there are no decks', () => {
    assert.equal(primaryDeck({}), '');
  });
});

describe('concurrencyLimit', () => {
  it('runs tasks in the order given, no more at once than its limit, and resolves each as its task does', async () => {
    const run = concurrencyLimit(2);
    const releases = [];
    let running = 0;
    let most = 0;
    const started = [];
    const task = (value) => async () => {
      started.push(value);
      most = Math.max(most, ++running);
      await new Promise((resolve) => releases.push(resolve));
      running--;
      return value;
    };

    const results = Promise.all([1, 2, 3, 4, 5].map((value) => run(task(value))));
    while (releases.length) {
      releases.shift()();
      await new Promise((resolve) => setImmediate(resolve));
    }

    assert.deepEqual(await results, [1, 2, 3, 4, 5]);
    assert.deepEqual(started, [1, 2, 3, 4, 5]);
    assert.equal(most, 2);
  });

  it('starts the next task after one fails', async () => {
    const run = concurrencyLimit(1);

    const failed = run(async () => {
      throw new Error('no');
    });
    const next = run(async () => 'ran');

    await assert.rejects(failed, { message: 'no' });
    assert.equal(await next, 'ran');
  });
});
