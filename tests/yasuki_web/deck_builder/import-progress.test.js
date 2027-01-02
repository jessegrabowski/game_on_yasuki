import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import './dom-shim.js';
import { openImportProgress } from '../../../src/yasuki_web/static/deck_builder/js/import-progress.js';

function opened() {
  const container = document.createElement('div');
  let cancelled = 0;
  const progress = openImportProgress({ container, onCancel: () => cancelled++ });
  const [modal] = container.children[0].children;
  const [, body, actions] = modal.children;
  const [whole, step, label] = body.children;
  return { container, progress, whole, step, label, cancel: actions.children[0], cancelled: () => cancelled };
}

describe('openImportProgress', () => {
  it('shows the step bar only while a step reports how far along it is', () => {
    const { progress, whole, step, label } = opened();
    assert.equal(step.classList.contains('hidden'), true);

    progress.update(0.25, 'Reading page 1 of 2', 0.5);
    assert.deepEqual([whole.value, step.value, label.textContent], [0.25, 0.5, 'Reading page 1 of 2']);
    assert.equal(step.classList.contains('hidden'), false);

    progress.update(0.85, 'Adding cards to the deck');
    assert.equal(step.classList.contains('hidden'), true);
  });

  it('cancels from its button until cancelling is disabled, and closes', () => {
    const { container, progress, cancel, cancelled } = opened();

    cancel._emit('click');
    assert.equal(cancelled(), 1);

    progress.disableCancel();
    assert.equal(cancel.disabled, true);

    progress.close();
    assert.deepEqual(container.children, []);
  });
});
