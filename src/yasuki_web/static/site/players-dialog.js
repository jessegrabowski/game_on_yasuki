// The room's Players dialog: one row per member, as the server's MEMBERS roster lists them. Every
// member may leave their own seat, take back a seat held for them, and mute anyone else's chat for
// themself. The host and admins may also seat, unseat and kick other members. No one may kick or
// mute an admin, and only an admin may unseat one. The server checks every seating action again,
// so the buttons only spare the viewer a refusal. Built with createElement (no innerHTML, no inline
// styles) so it stays CSP-safe under the page's style-src 'self'.

import { node } from './board.js';

// The actions offered on one member's row. MUTE and UNMUTE act only for the viewer, and every other
// action is sent to the server. Seat needs an open seat.
export function memberActions(member, { you, moderates, viewerIsAdmin, openSeats, muted }) {
  if (member.id === you) {
    if (member.seated) return [{ action: 'UNSEAT', label: 'Leave seat', enabled: true }];
    if (member.held) return [{ action: 'SEAT', label: 'Take seat', enabled: true }];
    return [];
  }
  const actions = [];
  if (moderates) {
    if (!(member.seated || member.held)) {
      actions.push({ action: 'SEAT', label: 'Seat', enabled: openSeats > 0 });
    } else if (viewerIsAdmin || !member.admin) {
      actions.push({ action: 'UNSEAT', label: 'Unseat', enabled: true });
    }
    if (!member.admin) actions.push({ action: 'KICK', label: 'Kick', enabled: true });
  }
  if (!member.admin) {
    actions.push(
      muted.has(member.id)
        ? { action: 'UNMUTE', label: 'Unmute', enabled: true }
        : { action: 'MUTE', label: 'Mute', enabled: true },
    );
  }
  return actions;
}

// The tags after a member's name: you, host, admin, and seated or seat held.
export function memberTags(member, { you, host }) {
  const tags = [];
  if (member.id === you) tags.push('you');
  if (member.id === host) tags.push('host');
  if (member.admin) tags.push('admin');
  if (member.seated) tags.push('seated');
  if (member.held) tags.push('seat held');
  return tags;
}

// Open the dialog over the room. `roster` is a MEMBERS payload, `you` the viewer's member id and
// `muted` the set of member ids the viewer has muted. `send` receives a room-less MODERATE frame
// and `onToggleMute` a member id. Returns { el, close, update }, where `update` redraws the rows
// from a newer roster, or from the current one when called with none.
export function openPlayersDialog({ roster, you, muted, send, onToggleMute, onClose }) {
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
  header.append(node('h2', 'deck-dialog-title', 'Players'), closeBtn);

  const list = node('ul', 'deck-dialog-list players-list');

  let current = roster;
  const act = (action, memberId) => {
    if (action === 'MUTE' || action === 'UNMUTE') onToggleMute(memberId);
    else send({ type: 'MODERATE', moderate: { action, member: memberId } });
  };
  const update = (next = current) => {
    current = next;
    const viewerIsAdmin = next.members.some((member) => member.id === you && member.admin);
    const moderates = next.host === you || viewerIsAdmin;
    const context = { you, moderates, viewerIsAdmin, openSeats: next.open_seats, muted };
    list.replaceChildren(
      ...next.members.map((member) => {
        const row = node('li', 'players-row');
        row.dataset.member = member.id;
        const label = node('span', 'players-name', member.name);
        for (const tag of memberTags(member, { you, host: next.host })) {
          label.append(node('span', 'players-tag', ` (${tag})`));
        }
        row.append(label);
        for (const { action, label: text, enabled } of memberActions(member, context)) {
          const button = node('button', 'deck-dialog-btn players-action', text);
          button.type = 'button';
          button.disabled = !enabled;
          button.addEventListener('click', () => act(action, member.id));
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
