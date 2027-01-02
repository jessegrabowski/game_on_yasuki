import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  pendingReminder,
  reportSummary,
  rowNote,
} from '../../../src/yasuki_web/static/deck_builder/js/import-report.js';

describe('reportSummary', () => {
  it('counts the copies imported against every card image on the sheet', () => {
    assert.equal(reportSummary(10, 8), 'Imported 10 of 18 card images. 8 could not be identified.');
  });
});

describe('pendingReminder', () => {
  it('says what Done does while rows are undecided, and nothing once none are', () => {
    assert.equal(pendingReminder(2), '2 images are undecided. Done leaves them out of the deck.');
    assert.equal(pendingReminder(1), '1 image is undecided. Done leaves them out of the deck.');
    assert.equal(pendingReminder(0), '');
  });
});

describe('rowNote', () => {
  it('names custom art and a look-alike card, and says nothing of a plain mismatch', () => {
    assert.match(rowNote({ customArt: true }), /Custom art/);
    assert.match(rowNote({ ambiguous: true }), /Another card/);
    assert.equal(rowNote({}), '');
  });
});
