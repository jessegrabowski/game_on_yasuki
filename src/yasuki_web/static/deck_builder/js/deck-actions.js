import { deckSide } from './helpers.js';
import { addCard, addCustomPrint } from './deck-state.js';
import { getSelectedCard } from './card-list.js';
import {
  previewLoaded,
  getCurrentPrint,
  getCurrentPrintId,
  getCurrentSetName,
} from './preview.js';

// Adds one copy of the selected card, in the print the preview settles on, and reports whether a
// card was added. The wait matters for the dblclick that follows a selecting click: it arrives
// while the preview is still loading, when the current print is empty or the oldest printing. If
// the selection moves during the wait, the preview's print belongs to another card, so nothing is
// added.
export async function addSelectedToDeck() {
  const card = getSelectedCard();
  await previewLoaded();
  if (!card || getSelectedCard()?.card_id !== card.card_id) return false;

  const side = deckSide(card);
  const active = getCurrentPrint();
  if (active?.isCustom) {
    addCustomPrint(side, card, active.print_id, {
      set_name: active.set_name || '',
      isCustom: true,
      art: active.art,
      recipe: active.recipe,
      dataUrl: active.dataUrl,
    });
  } else {
    addCard(card.card_id, side, card, getCurrentPrintId() || 0, getCurrentSetName());
  }
  return true;
}
