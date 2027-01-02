function element(tag, className, parent) {
  const node = document.createElement(tag);
  node.className = className;
  parent.appendChild(node);
  return node;
}

// Progress window for a PDF import, opened in `container`: one bar for the whole import and one
// status line. While a step that counts items is running, a second bar shows how far that step is.
// `update(fraction, label, stepFraction)` moves the main bar and sets the status line, and shows
// the second bar at `stepFraction`, or hides it when that is omitted. The Cancel button calls
// `onCancel` until `disableCancel()`. `close()` removes the window.
export function openImportProgress({ container, onCancel }) {
  const overlay = element('div', 'modal-overlay', container);
  const modal = element('div', 'modal import-progress', overlay);
  modal.setAttribute('role', 'dialog');
  modal.setAttribute('aria-label', 'Importing PDF');
  element('div', 'modal-head', modal).textContent = 'Importing PDF';

  const body = element('div', 'import-progress-body', modal);
  const whole = element('progress', 'import-progress-whole', body);
  const step = element('progress', 'import-progress-step', body);
  const label = element('div', 'import-progress-label', body);
  for (const bar of [whole, step]) {
    bar.max = 1;
    bar.value = 0;
  }
  step.classList.add('hidden');

  const cancel = element('button', 'btn', element('div', 'modal-actions', modal));
  cancel.textContent = 'Cancel';
  cancel.addEventListener('click', onCancel);

  return {
    update(fraction, text, stepFraction) {
      whole.value = fraction;
      label.textContent = text;
      step.classList.toggle('hidden', stepFraction === undefined);
      if (stepFraction !== undefined) step.value = stepFraction;
    },
    disableCancel() {
      cancel.disabled = true;
    },
    close() {
      overlay.remove();
    },
  };
}
