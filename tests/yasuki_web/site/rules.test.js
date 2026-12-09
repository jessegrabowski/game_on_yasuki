import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import '../deck_builder/dom-shim.js';
import { showVersion, toggleRevisions } from '../../../src/yasuki_web/static/site/rules.js';

function fakeElement(fields = {}) {
  return {
    hidden: false,
    textContent: '',
    dataset: {},
    attributes: {},
    setAttribute(name, value) {
      this.attributes[name] = value;
    },
    ...fields,
  };
}

function fakeSection() {
  const parts = {
    '.rule-text': fakeElement(),
    '.revision-view': fakeElement({ hidden: true }),
    '.revisions-toggle': fakeElement({ textContent: 'See revisions' }),
  };
  return { parts, querySelector: (selector) => parts[selector] };
}

describe('toggleRevisions', () => {
  it('swaps the text for the revision view and back', () => {
    const section = fakeSection();
    const { '.rule-text': text, '.revision-view': view, '.revisions-toggle': button } =
      section.parts;

    toggleRevisions(section);
    assert.deepEqual([text.hidden, view.hidden, button.textContent], [true, false, 'Hide revisions']);
    assert.equal(button.attributes['aria-expanded'], 'true');

    toggleRevisions(section);
    assert.deepEqual([text.hidden, view.hidden, button.textContent], [false, true, 'See revisions']);
    assert.equal(button.attributes['aria-expanded'], 'false');
  });
});

describe('showVersion', () => {
  it('shows only the diff against the chosen version', () => {
    const diffs = ['0.7', '0.6'].map((version) => fakeElement({ dataset: { version } }));
    const view = { querySelectorAll: () => diffs };

    showVersion(view, '0.6');

    assert.deepEqual(
      diffs.map((diff) => diff.hidden),
      [true, false],
    );
  });
});
