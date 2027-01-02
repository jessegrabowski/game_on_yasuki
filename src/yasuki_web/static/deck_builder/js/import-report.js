import { esc } from './helpers.js';
import { printingName, rgbaPixels } from './pdf-import.js';

// How many of the sheet's card images the import added to the deck.
export function reportSummary(imported, missing) {
  return `Imported ${imported} of ${imported + missing} card images. ${missing} could not be identified.`;
}

// What closing the window does to the rows still awaiting a decision. Empty when none are.
export function pendingReminder(pending) {
  if (pending === 0) return '';
  const images = pending === 1 ? '1 image is' : `${pending} images are`;
  return `${images} undecided. Done leaves them out of the deck.`;
}

// What sets an unidentified image apart, under its suggested card. Empty for a plain mismatch.
export function rowNote({ customArt, ambiguous }) {
  if (customArt) return 'Custom art from a card that could not be identified';
  if (ambiguous) return 'Another card looks almost the same';
  return '';
}

function imageCanvas(image) {
  const canvas = document.createElement('canvas');
  canvas.className = 'import-report-image';
  canvas.width = image.width;
  canvas.height = image.height;
  canvas.getContext('2d').putImageData(new ImageData(rgbaPixels(image), image.width, image.height), 0, 0);
  return canvas;
}

function captioned(image, caption) {
  const figure = document.createElement('figure');
  figure.className = 'import-report-figure';
  const label = document.createElement('figcaption');
  label.textContent = caption;
  figure.append(image, label);
  return figure;
}

// One image of the report. The row opens showing the image beside its nearest printing, with
// Accept and Reject. Deciding collapses it to one line that names the decision and offers Undo,
// which opens it again. `onDecided()` runs after every change. Returns the row's `element` and
// `isPending()`, which says whether the row still awaits a decision.
function reportRow(image, imgBase, onAccept, onDecided) {
  const { guess, count, page } = image;
  const note = rowNote(image);
  const copies = count === 1 ? '1 copy' : `${count} copies`;
  const guessName = guess ? printingName(guess) : '';

  const row = document.createElement('div');
  row.className = 'import-report-row';
  row.innerHTML = `
    <div class="import-report-open">
      <div class="import-report-text">
        <div>${copies}, page ${page}</div>
        ${guess ? `<div class="import-report-guess">${esc(guessName)}</div>` : ''}
        ${note ? `<div class="import-report-guess">${note}</div>` : ''}
        <div class="import-report-buttons">
          ${guess ? '<button class="btn-small" data-action="accept">Accept</button>' : ''}
          <button class="btn-small" data-action="reject">Reject</button>
        </div>
      </div>
    </div>
    <div class="import-report-closed hidden">
      <span class="import-report-decision"></span>
      <span class="import-report-guess">${copies}, page ${page}${guess ? `: ${esc(guessName)}` : ''}</span>
      <button class="btn-small" data-action="undo">Undo</button>
    </div>`;

  const open = row.querySelector('.import-report-open');
  const closed = row.querySelector('.import-report-closed');
  const decision = row.querySelector('.import-report-decision');
  const acceptButton = row.querySelector('[data-action="accept"]');

  if (guess?.image_path) {
    const guessImage = document.createElement('img');
    guessImage.className = 'import-report-image';
    guessImage.alt = guessName;
    guessImage.src = `${imgBase}/${guess.image_path}`;
    open.prepend(captioned(guessImage, 'Nearest card'));
  }
  open.prepend(captioned(imageCanvas(image), 'In the PDF'));

  let undoAccept = null;
  const collapse = (label) => {
    decision.textContent = label;
    open.classList.add('hidden');
    closed.classList.remove('hidden');
    onDecided();
  };

  acceptButton?.addEventListener('click', async () => {
    acceptButton.disabled = true;
    undoAccept = await onAccept(guess, count);
    acceptButton.disabled = false;
    if (undoAccept) collapse('Accepted');
    else acceptButton.textContent = 'Could not add';
  });
  row.querySelector('[data-action="reject"]').addEventListener('click', () => collapse('Rejected'));
  row.querySelector('[data-action="undo"]').addEventListener('click', () => {
    undoAccept?.();
    undoAccept = null;
    closed.classList.add('hidden');
    open.classList.remove('hidden');
    onDecided();
  });

  return { element: row, isPending: () => closed.classList.contains('hidden') };
}

// Window listing the images of an imported PDF that no printing matched. Each row shows the image
// from the PDF beside the nearest printing we hold. Accepting a row calls `onAccept(guess, count)`,
// which adds that printing to the deck and resolves to a function that takes it out again, or to
// null when the card could not be added. A row left undecided when the window closes stays out of
// the deck, which the footer says while any remain. `imported` is the number of card copies the
// import added to the deck.
export function openImportReport({ imported, unidentified, imgBase, onAccept }) {
  const missing = unidentified.reduce((total, image) => total + image.count, 0);

  const overlay = document.createElement('div');
  overlay.className = 'modal-overlay';
  overlay.innerHTML = `
    <div class="modal" role="dialog" aria-label="PDF import report">
      <div class="modal-head">PDF import</div>
      <div class="import-report-summary">${reportSummary(imported, missing)}</div>
      <div class="import-report-rows"></div>
      <div class="modal-actions">
        <span class="import-report-reminder"></span>
        <button class="btn">Done</button>
      </div>
    </div>`;
  const reminder = overlay.querySelector('.import-report-reminder');
  const rowList = overlay.querySelector('.import-report-rows');

  const showPending = () => {
    reminder.textContent = pendingReminder(rows.filter((row) => row.isPending()).length);
  };
  const rows = unidentified.map((image) => reportRow(image, imgBase, onAccept, showPending));
  rowList.append(...rows.map((row) => row.element));
  showPending();
  document.body.appendChild(overlay);

  const onKey = (e) => {
    if (e.key !== 'Escape') return;
    e.stopPropagation();
    close();
  };
  document.addEventListener('keydown', onKey, true);

  function close() {
    document.removeEventListener('keydown', onKey, true);
    overlay.remove();
  }
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) close();
  });
  overlay.querySelector('.modal-actions button').addEventListener('click', close);
}
