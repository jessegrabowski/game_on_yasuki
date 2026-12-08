// The host's moderation dialog: one row per room member, as the server's MEMBERS roster lists them,
// with Seat or Unseat, Kick, and Mute or Unmute. The server checks every action again, so the
// buttons' enabled state only spares the host a refusal. Built with createElement (no innerHTML, no
// inline styles) so it stays CSP-safe under the page's style-src 'self'.

import { node } from './board.js';

// The actions offered on one member's row. Every action on the viewer's own row is disabled, and
// Seat needs an open seat.
export function memberActions(member, { you, openSeats }) {
  const self = member.id === you;
  const seatAction = member.seated
    ? { action: 'UNSEAT', label: 'Unseat', enabled: true }
    : { action: 'SEAT', label: 'Seat', enabled: openSeats > 0 };
  const muteAction = member.muted
    ? { action: 'UNMUTE', label: 'Unmute', enabled: true }
    : { action: 'MUTE', label: 'Mute', enabled: true };
  return [seatAction, { action: 'KICK', label: 'Kick', enabled: true }, muteAction].map((a) => ({
    ...a,
    enabled: a.enabled && !self,
  }));
}

// The tags after a member's name: host, seated, away for a seated player with no connection.
export function memberTags(member, { host }) {
  const tags = [];
  if (member.id === host) tags.push('host');
  if (member.seated) tags.push(member.connected ? 'seated' : 'seated, away');
  return tags;
}

// Open the dialog over the room. `roster` is a MEMBERS payload and `you` the viewer's member id.
// `send` receives a room-less MODERATE frame. Returns { el, close, update }, where `update` redraws
// the rows from a newer roster.
export function openModerationDialog({ roster, you, send, onClose }) {
  const overlay = node('div', 'deck-dialog-overlay');
  const modal = node('div', 'deck-dialog');

  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    document.removeEventListener?.('keydown', onKey);
    overlay.remove();
    onClose?.();
  };
  const onKey = (e) => {
    if (e.key === 'Escape') close();
  };

  const closeBtn = node('button', 'deck-dialog-close', 'x');
  closeBtn.type = 'button';
  closeBtn.title = 'Close';
  closeBtn.ariaLabel = 'Close';
  closeBtn.addEventListener('click', close);
  const header = node('div', 'deck-dialog-header');
  header.append(node('h2', 'deck-dialog-title', 'Moderation'), closeBtn);

  const list = node('ul', 'deck-dialog-list moderation-list');

  const update = (next) => {
    list.replaceChildren(
      ...next.members.map((member) => {
        const row = node('li', 'moderation-row');
        row.dataset.member = member.id;
        const label = node('span', 'moderation-name', member.name);
        for (const tag of memberTags(member, next)) {
          label.append(node('span', 'moderation-tag', ` (${tag})`));
        }
        row.append(label);
        for (const { action, label: text, enabled } of memberActions(member, {
          you,
          openSeats: next.open_seats,
        })) {
          const button = node('button', 'deck-dialog-btn moderation-action', text);
          button.type = 'button';
          button.disabled = !enabled;
          button.addEventListener('click', () =>
            send({ type: 'MODERATE', moderate: { action, member: member.id } }),
          );
          row.append(button);
        }
        return row;
      }),
    );
  };
  update(roster);

  modal.append(header, list);
  overlay.appendChild(modal);
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) close();
  });

  (document.querySelector('.room') ?? document.body).appendChild(overlay);
  document.addEventListener?.('keydown', onKey);
  return { el: overlay, close, update };
}
