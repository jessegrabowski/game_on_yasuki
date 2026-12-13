// The online-play lobby and in-room client, served at /play.

import { esc, fetchConfig } from './card-common.js';
import { listRooms, createRoom, deleteRoom } from './rooms-api.js';
import { connectRoom } from './ws-client.js';
import { fetchMyDecks, fetchDeckYaml, openDeckPicker } from './saved-decks.js';
import {
  renderBoard,
  renderTableau,
  renderHand,
  renderPanel,
  initPanelHonor,
  renderForceCounter,
  initForceCounter,
  forceCounterOpenIntent,
  initBoardInteractions,
  highlightCard,
  deckAnchor,
  pregameAnchor,
  placeUnplacedCards,
  layoutAttachments,
  setBackArt,
  backArtBySide,
  setCardSize,
} from './board.js';
import { openDeckDialog } from './deck-dialog.js';
import { openPlayersDialog } from './players-dialog.js';
import { openTokenSearch } from './token-search.js';
import { predictSnapshot } from './optimistic.js';
import { buildAvatarElement } from './avatar.js';
import { mountTargetArrows } from './target-arrows.js';
import {
  CARD_WIDTH,
  PREVIEW_WIDTH,
  FORCE_COUNTER_SIZE,
  previewWidthMax,
  loadPlaySettings,
  savePlaySettings,
} from './play-settings.js';

// How long a chat toast stays up, and how many stack at once before the oldest is dropped.
const CHAT_TOAST_MS = 5000;
const CHAT_TOAST_LIMIT = 3;

function buildChatToast(line) {
  const toast = document.createElement('div');
  toast.className = 'chat-toast';
  const sender = document.createElement('span');
  sender.className = 'chat-sender';
  sender.textContent = line.from;
  const text = document.createElement('span');
  text.className = 'chat-toast-text';
  text.textContent = line.text;
  toast.append(sender, text);
  return toast;
}

// What the room tells a member when the server closes their socket with a code from websocket.py.
const CLOSE_MESSAGES = {
  4030: 'The host removed you from the room.', // REMOVED_BY_HOST
  4401: 'Your session ended. Sign in again to play.', // AUTH_REQUIRED
  4408: 'Your connection fell too far behind the room.', // SLOW_CONSUMER
  4410: 'The host closed the room.', // ROOM_CLOSED
};

export function roomItemHTML(room) {
  const players = (room.players || []).length;
  // A seat held for you (you left a dealt game) is yours to rejoin whatever the room's state.
  const canSit = room.you_seated || (room.state === 'waiting' && room.open_seats > 0);
  const joinDisabled = canSit ? '' : ' disabled';
  const closeButton = room.you_host
    ? `<button class="close-btn" data-close-id="${esc(room.id)}">Close</button>`
    : '';
  return (
    `<li>` +
    `<span class="room-name">${esc(room.name)}</span>` +
    `<span class="room-meta">${players}/${room.max_players} · ${esc(room.id)}</span>` +
    `<span class="room-buttons">` +
    `<button class="join-btn" data-room-id="${esc(room.id)}"${joinDisabled}>Join</button>` +
    `<button class="observe-btn" data-observe-id="${esc(room.id)}">Observe</button>` +
    closeButton +
    `</span>` +
    `</li>`
  );
}

export function renderRooms(listEl, rooms) {
  listEl.innerHTML = rooms.length
    ? rooms.map((room) => roomItemHTML(room)).join('')
    : '<li class="empty">No rooms yet — create one.</li>';
}

// The present-players roster, each a chip with a small avatar left of the name. A player may be a
// bare name (the HELLO roster) or a {name, avatar} object (from the snapshot's seats); avatarless
// entries fall back to initials.
export function renderPlayers(listEl, players, you, imgBase) {
  listEl.replaceChildren(
    ...players.map((player) => {
      const entry = typeof player === 'string' ? { name: player } : player;
      const li = document.createElement('li');
      const name = document.createElement('span');
      name.className = 'seat-chip-name';
      name.textContent = entry.name;
      li.append(buildAvatarElement(entry, imgBase, { className: 'roster-avatar', name: entry.name }), name);
      if (entry.name === you) {
        const mark = document.createElement('span');
        mark.className = 'you';
        mark.textContent = '(you)';
        li.append(mark);
      }
      if (entry.ready) {
        const mark = document.createElement('span');
        mark.className = 'ready-mark';
        mark.textContent = 'ready';
        li.append(mark);
      }
      return li;
    }),
  );
}

// A judge's ruling arrives as parts, runs of prose and links to the rules and cards it cites, each
// link opened in a new tab. A player's line is its text alone.
export function appendChatMessage(logEl, sender, text, parts = null) {
  const body = parts
    ? parts
        .map((part) =>
          part.url
            ? `<a class="chat-link" href="${esc(part.url)}" target="_blank" rel="noopener">${esc(part.text)}</a>`
            : esc(part.text),
        )
        .join('')
    : esc(text);
  logEl.innerHTML += `<li><span class="chat-sender">${esc(sender)}</span> ${body}</li>`;
  logEl.scrollTop = logEl.scrollHeight;
}

// Render a game-log line from its segments: prose as plain spans, each referenced card as a link
// (data-card-id) the room wires up to highlight the card on the board. A count also carries `rows`,
// drawn under the line as an indented tree, each row a label and a value; a row whose value does
// not count is struck through.
export function appendLogMessage(logEl, parts, rows = null) {
  const li = document.createElement('li');
  appendLogParts(li, parts);
  if (rows?.length) {
    const tree = document.createElement('ul');
    tree.className = 'log-tree';
    for (const row of rows) tree.appendChild(logTreeRow(row));
    li.appendChild(tree);
  }
  logEl.appendChild(li);
  logEl.scrollTop = logEl.scrollHeight;
}

function appendLogParts(el, parts) {
  for (const part of parts) {
    const span = document.createElement('span');
    if (part.card_id) {
      span.className = 'log-card-link';
      span.dataset.cardId = part.card_id;
      span.textContent = part.name;
    } else {
      span.textContent = part.text;
    }
    el.appendChild(span);
  }
}

function logTreeRow({ depth, parts, value, counts }) {
  const row = document.createElement('li');
  row.className = `log-tree-row${depth === 0 ? ' is-total' : ''}${counts ? '' : ' is-struck'}`;
  row.style.setProperty('--depth', String(depth));
  const label = document.createElement('span');
  label.className = 'log-tree-label';
  appendLogParts(label, parts);
  const amount = document.createElement('span');
  amount.className = 'log-tree-value';
  amount.textContent = String(value);
  row.append(label, amount);
  return row;
}

export function chatFrame(room, text) {
  return { type: 'CHAT', room, chat: { text } };
}

// `filename` is a fallback human label only — the server prefers the deck name inside the YAML.
export function loadDeckFrame(room, yaml, filename = null) {
  const load_deck = { yaml };
  if (filename) load_deck.filename = filename;
  return { type: 'LOAD_DECK', room, load_deck };
}

// `seq` is the snapshot the player acted from, so the server never deals from a stale view.
export function readyFrame(room, ready, seq) {
  return { type: 'READY', room, ready: { ready, seq } };
}

// What the seat controls in the room header offer the viewer, read off the snapshot. Before the deal
// a seated player chooses a deck and readies, and a lone player's ready deals a goldfish table.
// After it the only control is the new-game vote, which needs every seated player to agree. Once the
// opponent leaves, a pending ready or vote can be sent again and carries alone.
export function seatControlState(snapshot) {
  const seats = snapshot.seats ?? {};
  const you = snapshot.your_seat;
  const mine = seats[you] ?? {};
  const opponent = Object.entries(seats).find(([seat, info]) => seat !== you && info.connected)?.[1];
  const waiting = opponent ? `Waiting for ${opponent.name}` : null;
  if (snapshot.dealt) {
    let newGameLabel = 'New game';
    if (mine.wants_new_game && waiting) newGameLabel = waiting;
    else if (opponent?.wants_new_game) newGameLabel = 'Agree to new game';
    return { dealt: true, newGameLabel, newGameDisabled: Boolean(mine.wants_new_game && waiting) };
  }
  const standDown = Boolean(mine.ready && waiting);
  return {
    dealt: false,
    deckLabel: mine.deck ? `Deck: ${mine.deck}` : 'Choose deck',
    readyLabel: standDown ? waiting : opponent ? 'Ready' : 'Start solo',
    readyDisabled: !mine.deck,
    readyTitle: mine.deck ? '' : 'Choose a deck first',
    readySends: !standDown,
    readySeq: snapshot.seq,
  };
}

export function resetFrame(room) {
  return { type: 'RESET', room };
}

// File-picker options for loading a deck. The id lets the browser reopen the picker at the last
// directory used for this same id, across sessions.
const DECK_PICKER_OPTIONS = {
  id: 'yasuki-deck-load',
  types: [{ description: 'Deck YAML', accept: { 'application/yaml': ['.yaml', '.yml'] } }],
};

// Wire a draggable separator: pointer-drag calls onPointer; arrow keys call onKey, which returns
// true when it handled the event (so the default scroll is suppressed).
export function initSeparator(handle, { onPointer, onKey }) {
  let dragging = false;
  handle.addEventListener('pointerdown', (e) => {
    dragging = true;
    handle.setPointerCapture(e.pointerId);
  });
  handle.addEventListener('pointermove', (e) => {
    if (dragging) onPointer(e);
  });
  const stop = () => {
    dragging = false;
  };
  handle.addEventListener('pointerup', stop);
  handle.addEventListener('pointercancel', stop);
  handle.addEventListener('keydown', (e) => {
    if (onKey(e)) e.preventDefault();
  });
}

// The openDeckDialog props for searching a discard or banish pile from a snapshot. The pile
// (`owner:role`, e.g. `P1:fate_discard`) is public, so its cards come straight from the snapshot —
// listed top-first (the snapshot is bottom-first) and pullable only from one's own pile.
export function pileSearchProps(snapshot, owner, role) {
  const cards = snapshot?.zones?.[`${owner}:${role}`] ?? [];
  return {
    kind: role.endsWith('_banish') ? 'banish' : 'discard',
    deck: { owner, side: role.startsWith('fate') ? 'FATE' : 'DYNASTY' },
    cards: [...cards].reverse(),
    canPull: owner === snapshot?.your_seat,
  };
}

export function init() {
  const roomList = document.getElementById('roomList');
  const lobbyStatus = document.getElementById('lobbyStatus');
  const createForm = document.getElementById('createForm');
  const roomName = document.getElementById('roomName');
  const joinForm = document.getElementById('joinForm');
  const joinRoomId = document.getElementById('joinRoomId');
  const observeByIdButton = document.getElementById('observeById');
  const refreshButton = document.getElementById('refreshRooms');
  const lobbyView = document.getElementById('lobbyView');
  const roomView = document.getElementById('roomView');
  const roomIdLabel = document.getElementById('roomIdLabel');
  const playerList = document.getElementById('playerList');
  const leaveButton = document.getElementById('leaveRoom');
  const chatLog = document.getElementById('chatLog');
  const judgeStatus = document.getElementById('judgeStatus');
  const chatForm = document.getElementById('chatForm');
  const chatInput = document.getElementById('chatInput');
  const actionLog = document.getElementById('actionLog');
  // Surface a system notice (connection drop, a rejected action) as a line in the game log.
  const logSystem = (text) => actionLog && appendLogMessage(actionLog, [{ text }]);
  const battlefield = document.getElementById('battlefield');
  // The latest snapshot, kept so a discard-pile search can list that public pile without a round-trip.
  let lastSnapshot = null;
  const opponentTableau = document.getElementById('opponentTableau');
  const selfTableau = document.getElementById('selfTableau');
  const opponentHand = document.getElementById('opponentHand');
  const selfHand = document.getElementById('selfHand');
  const opponentPanel = document.getElementById('opponentPanel');
  const selfPanel = document.getElementById('selfPanel');
  const forceCounter = document.getElementById('forceCounter');
  const deckButton = document.getElementById('deckButton');
  const deckFileInput = document.getElementById('deckFileInput');
  const readyButton = document.getElementById('readyButton');
  const newGameButton = document.getElementById('newGameButton');
  const playersButton = document.getElementById('playersButton');
  // The seat controls as the latest snapshot drew them, which decide what a Ready click sends.
  let seatState = null;

  let client = null;
  let myName = null;
  // The viewer's member id in the current room, the room's latest MEMBERS roster, the open Players
  // dialog, if any, and the members whose chat this viewer has muted. Every chat line is kept so
  // that muting or unmuting someone redraws the chat with their lines hidden or shown.
  let myMember = null;
  let roster = null;
  let playersDialog = null;
  let mutedMembers = new Set();
  let chatLines = [];
  let currentRoom = null;
  // SEARCH_DECK carries its "top N" inside the intent as `value`; mirror it here between the request
  // and the DECK_CONTENTS reply so it can cap the dialog (null = whole deck).
  let pendingDeckLimit = null;
  let targetArrows = null;
  let imgBase = '/images';
  let debug = false;
  fetchConfig().then((config) => {
    imgBase = config.imageBase;
    debug = config.debug;
    loadCardBacks(imgBase);
  });

  // Seating uses the signed-in account name (the nav widget shows who you are and offers sign-in);
  // play is login-required, so create/join check that a session resolved before connecting.
  fetch('/api/me')
    .then((res) => res.json())
    .then(({ user }) => {
      myName = user?.display_name ?? null;
    })
    .catch(() => {});

  // Load the generic per-side card backs so face-down cards render a real back, not a flat gradient.
  let cardBacks = {};
  async function loadCardBacks(base) {
    try {
      const { backs } = await (await fetch('/api/card-backs')).json();
      cardBacks = backArtBySide(backs, base);
      setBackArt(cardBacks);
    } catch (_) {
      // Leave the gradient fallback in place when the backs can't be fetched.
    }
  }

  const setStatus = (msg) => {
    if (lobbyStatus) lobbyStatus.textContent = msg;
  };

  async function loadRooms() {
    try {
      const { rooms } = await listRooms();
      renderRooms(roomList, rooms);
      setStatus('');
    } catch (_) {
      setStatus('Could not load rooms.');
    }
  }

  async function closeRoom(roomId) {
    try {
      await deleteRoom(roomId);
      loadRooms();
    } catch (_) {
      setStatus('Could not close the room.');
    }
  }

  function showRoom(roomId) {
    if (roomIdLabel) roomIdLabel.textContent = roomId;
    if (lobbyView) lobbyView.hidden = true;
    if (roomView) roomView.hidden = false;
  }

  function leaveRoom() {
    client?.close();
    client = null;
    currentRoom = null;
    resetPlayers();
    if (roomView) roomView.hidden = true;
    if (lobbyView) lobbyView.hidden = false;
    loadRooms();
  }

  // Show the seat controls `state` calls for, or none for an observer (a null state).
  function renderSeatControls(state) {
    seatState = state;
    if (deckButton) deckButton.hidden = !state || state.dealt;
    if (readyButton) readyButton.hidden = !state || state.dealt;
    if (newGameButton) newGameButton.hidden = !state?.dealt;
    if (!state) return;
    if (state.dealt) {
      newGameButton.textContent = state.newGameLabel;
      newGameButton.disabled = state.newGameDisabled;
      return;
    }
    deckButton.textContent = state.deckLabel;
    readyButton.textContent = state.readyLabel;
    readyButton.disabled = state.readyDisabled;
    readyButton.title = state.readyTitle;
    readyButton.classList.toggle('btn-gold', !state.readyDisabled && state.readySends);
  }

  // Draw a snapshot into every board zone. Whether to apply a snapshot at all is the caller's
  // decision (the seq gate); this only draws.
  function renderSnapshot(snapshot) {
    const seats = snapshot.seats ?? {};
    const present = Object.values(seats)
      .filter((seat) => seat.connected)
      .map((seat) => ({ name: seat.name, avatar: seat.avatar, ready: seat.ready && !snapshot.dealt }));
    renderPlayers(playerList, present, myName, imgBase);
    const you = snapshot.your_seat;
    // The context menu reads the viewer's seat off the board root to gate "Send to…"/deck/province
    // actions to the cards and zones this player owns.
    if (boardStage) boardStage.dataset.viewerSeat = you ?? '';
    renderSeatControls(you ? seatControlState(snapshot) : null);
    // An observer holds no seat, so P1 takes the near side of the table.
    const near = you ?? 'P1';
    const opponent = near === 'P1' ? 'P2' : 'P1';
    const handOf = (seat) => snapshot.zones?.[`${seat}:hand`] ?? [];
    // Render every seat-bar and tableau zone first, so the board's battlefield-relative anchors are
    // measured against fully settled layout. A hand fills its seat bar and can resize the battlefield;
    // measuring before that lands would anchor the loose pre-game cards to a stale position, so the
    // stronghold would jump on the next render.
    renderTableau(selfTableau, near, snapshot, imgBase);
    renderTableau(opponentTableau, opponent, snapshot, imgBase);
    renderHand(selfHand, handOf(near), imgBase);
    renderHand(opponentHand, handOf(opponent), imgBase);
    if (selfHand) selfHand.dataset.owner = near;
    if (opponentHand) opponentHand.dataset.owner = opponent;
    renderPanel(selfPanel, seats[near] ?? {}, { editable: Boolean(you), imgBase });
    renderPanel(opponentPanel, seats[opponent] ?? {}, { editable: false, imgBase });
    const forceCounterShown = Boolean(snapshot.force_counter_shown);
    if (boardStage) boardStage.dataset.forceCounterShown = forceCounterShown ? '1' : '';
    if (forceCounter) {
      renderForceCounter(forceCounter, {
        shown: forceCounterShown,
        seats,
        near,
        far: opponent,
        viewer: you,
      });
    }
    const anchorFor = (owner, isViewer, group) => {
      const tableau = isViewer ? selfTableau : opponentTableau;
      if (group === 'PREGAME') return pregameAnchor(tableau, battlefield, isViewer);
      return deckAnchor(tableau, battlefield, isViewer, group);
    };
    const onTable = placeUnplacedCards(
      snapshot.battlefield ?? [],
      near,
      anchorFor,
      battlefield.clientWidth,
      battlefield.clientHeight,
    );
    // A province-attached card anchors on its province slot: measure the slot's battlefield-local
    // top-left and give the inboard sign (your provinces line the bottom and fan up; the opponent's
    // line the top and fan down), so the fortification/region reads clear of the slot it hangs on.
    const provinceAnchorFor = (key) => {
      const [owner, , idx] = key.split(':');
      const tableau = owner === near ? selfTableau : opponentTableau;
      const slot = tableau?.querySelector?.(`.province[data-idx="${idx}"]`);
      if (!slot) return null;
      const p = slot.getBoundingClientRect();
      const b = battlefield.getBoundingClientRect();
      return { x: p.left - b.left, y: p.top - b.top, dir: owner === near ? -1 : 1 };
    };
    // Restack attached cards behind their parents (a card or province) so each rides behind with its
    // title showing, and flag them for the Detach menu item.
    renderBoard(
      battlefield,
      layoutAttachments(onTable, snapshot.attachments, provinceAnchorFor),
      imgBase,
    );
  }

  function joinRoom(roomId, { observe = false } = {}) {
    const id = (roomId || '').trim();
    if (!id) return;
    if (!myName) {
      setStatus('Sign in to play.');
      return;
    }
    currentRoom = id;
    if (chatLog) chatLog.innerHTML = '';
    if (actionLog) actionLog.innerHTML = '';
    setStatus(`Joining ${id}…`);
    let lastSeq = -1; // highest applied snapshot seq this room
    // Close any socket from a previous room before opening a new one — otherwise the old connection
    // leaks open until page unload, and the churn feeds the browser's per-host WebSocket throttle.
    client?.close();
    resetPlayers();
    client = connectRoom(id, myName, { observe });
    client.events.addEventListener('HELLO', (e) => {
      myMember = e.detail.your_member;
      showRoom(e.detail.room);
      renderPlayers(playerList, e.detail.players, myName, imgBase);
    });
    client.events.addEventListener('MEMBERS', (e) => {
      roster = e.detail;
      const me = roster.members.find((member) => member.id === myMember);
      client.setObserve(!me?.seated);
      if (playersButton) playersButton.hidden = false;
      playersDialog?.update(roster);
    });
    client.events.addEventListener('SNAPSHOT', (e) => {
      const snapshot = e.detail.snapshot ?? {};
      // The server stamps a monotonic seq per accepted intent; drop a snapshot that arrives strictly
      // older than the last applied one. Equal seq still applies — some broadcasts (seat metadata)
      // reuse the seq without bumping it, and reconcile is idempotent so re-applying is harmless.
      const seq = snapshot.seq;
      if (typeof seq === 'number') {
        if (seq < lastSeq) return;
        lastSeq = seq;
      }
      lastSnapshot = snapshot;
      renderSnapshot(snapshot);
      syncForceCounterOpen();
    });
    client.events.addEventListener('CHAT', (e) => {
      chatLines.push(e.detail);
      showChatLine(e.detail);
      noticeChatLine(e.detail);
    });
    client.events.addEventListener('JUDGING', (e) => {
      if (!judgeStatus) return;
      judgeStatus.hidden = !e.detail.working;
      if (e.detail.working) judgeStatus.textContent = `Waiting for response from ${e.detail.model}...`;
    });
    client.events.addEventListener('LOG', (e) => {
      appendLogMessage(actionLog, e.detail.parts, e.detail.rows);
    });
    client.events.addEventListener('TARGET', (e) => {
      // The viewer's own seat sits at the near edge. An observer's board is drawn from P1's side.
      const nearSeat = boardStage?.dataset.viewerSeat === 'P2' ? 'P2' : 'P1';
      targetArrows?.add(e.detail.sources, e.detail.target, e.detail.seat === nearSeat);
    });
    client.events.addEventListener('DECK_CONTENTS', (e) => {
      openDeckDialog({
        deck: e.detail.deck,
        cards: e.detail.cards ?? [],
        imgBase,
        limit: pendingDeckLimit,
        send: (frame) => sendToRoom({ ...frame, room: currentRoom }),
      });
    });
    client.events.addEventListener('ERROR', (e) => {
      const msg = e.detail?.message ?? 'Something went wrong.';
      // A debug-level error (a rejected intent) is silent in prod — the SNAPSHOT revert is the
      // player's feedback — and tagged when the debug flag is on. Other errors always show.
      if (e.detail?.debug) {
        if (debug) logSystem(`[debug] ${msg}`);
        return;
      }
      logSystem(msg);
    });
    client.events.addEventListener('disconnected', (e) => {
      logSystem(CLOSE_MESSAGES[e.detail?.code] ?? 'Disconnected from the room.');
    });
  }

  leaveButton?.addEventListener('click', leaveRoom);

  function resetPlayers() {
    playersDialog?.close();
    myMember = null;
    roster = null;
    mutedMembers = new Set();
    chatLines = [];
    clearChatNotices();
    if (judgeStatus) judgeStatus.hidden = true;
    if (playersButton) playersButton.hidden = true;
  }

  function showChatLine(line) {
    if (chatLog && !mutedMembers.has(line.member)) appendChatMessage(chatLog, line.from, line.text, line.parts);
  }

  function toggleMute(memberId) {
    if (!mutedMembers.delete(memberId)) mutedMembers.add(memberId);
    if (chatLog) chatLog.innerHTML = '';
    chatLines.forEach(showChatLine);
    playersDialog?.update();
  }

  playersButton?.addEventListener('click', () => {
    if (!roster || playersDialog) return;
    playersDialog = openPlayersDialog({
      roster,
      you: myMember,
      muted: mutedMembers,
      send: (frame) => sendToRoom({ ...frame, room: currentRoom }),
      onToggleMute: toggleMute,
      onClose: () => {
        playersDialog = null;
      },
    });
  });

  chatForm?.addEventListener('submit', (e) => {
    e.preventDefault();
    const text = chatInput?.value.trim();
    if (!text || !client || !currentRoom) return;
    client.send(chatFrame(currentRoom, text));
    chatInput.value = '';
  });

  const sendToRoom = (frame) => {
    if (client && currentRoom) client.send(frame);
  };

  // Keep the viewer's seat open or closed to the other seat's Force counter steps, as the setting
  // says. A new game deals a fresh table, so every snapshot is checked, and a request already in
  // flight is not repeated.
  let requestedForceCounterOpen = null;
  function syncForceCounterOpen() {
    const seat = lastSnapshot?.seats?.[lastSnapshot.your_seat];
    if (!seat) return;
    const wanted = settings.opponentsAdjustForce;
    if (seat.force_counter_open === wanted) {
      requestedForceCounterOpen = null;
      return;
    }
    if (requestedForceCounterOpen === wanted) return;
    requestedForceCounterOpen = wanted;
    sendToRoom({ ...forceCounterOpenIntent(wanted), room: currentRoom });
  }

  const submitDeck = (yaml, filename = null) => {
    const text = yaml?.trim();
    if (!text) return;
    sendToRoom(loadDeckFrame(currentRoom, text, filename));
  };

  // Strip the extension off a chosen file's name to use as the fallback deck label.
  const deckLabel = (name) => name?.replace(/\.[^./]+$/, '') || null;

  // Prefer the File System Access picker (it remembers the last directory via DECK_PICKER_OPTIONS.id);
  // fall back to a hidden file input where it is unsupported, mirroring the deck builder's import.
  const loadDeckFile = async () => {
    if (typeof globalThis.showOpenFilePicker === 'function') {
      try {
        const [handle] = await globalThis.showOpenFilePicker(DECK_PICKER_OPTIONS);
        const file = await handle.getFile();
        submitDeck(await file.text(), deckLabel(file.name));
      } catch (e) {
        if (e?.name !== 'AbortError') logSystem('Could not load the deck file.');
      }
    } else {
      deckFileInput?.click();
    }
  };

  deckFileInput?.addEventListener('change', (e) => {
    const file = e.target.files?.[0];
    if (file) file.text().then((text) => submitDeck(text, deckLabel(file.name)));
    e.target.value = '';
  });

  // One picker for both sources: a deck saved to the account, fetched as YAML and submitted exactly
  // as a file load would be, or a file from disk.
  deckButton?.addEventListener('click', async () => {
    openDeckPicker({
      ...(await fetchMyDecks()),
      onPick: async (slug) => {
        const yaml = await fetchDeckYaml(slug);
        if (yaml) submitDeck(yaml);
        else logSystem('Could not load that deck.');
      },
      onFile: loadDeckFile,
    });
  });

  readyButton?.addEventListener('click', () =>
    sendToRoom(readyFrame(currentRoom, seatState.readySends, seatState.readySeq)),
  );
  newGameButton?.addEventListener('click', () => sendToRoom(resetFrame(currentRoom)));

  // Open the search dialog over a discard or banish pile, fed from the latest snapshot (the pile is
  // public, so no server reveal is needed). The server also rejects a move of an opponent's card,
  // backing the per-pile Pull gate.
  const openPileSearch = (owner, role) => {
    openDeckDialog({
      ...pileSearchProps(lastSnapshot, owner, role),
      imgBase,
      send: (frame) => sendToRoom({ ...frame, room: currentRoom }),
    });
  };

  // Open the card search and spawn the chosen card as a token at the right-click point.
  const onCreateToken = (position) => {
    openTokenSearch({
      imgBase,
      position,
      send: (frame) => sendToRoom({ ...frame, room: currentRoom }),
    });
  };

  const boardStage = document.getElementById('boardStage');
  if (boardStage && battlefield) {
    targetArrows = mountTargetArrows(boardStage);
    // A SEARCH_DECK intent carries its top-N as `intent.value`; mirror it into pendingDeckLimit to
    // cap the DECK_CONTENTS dialog, but pass the message through untouched so the server logs it.
    initBoardInteractions(
      boardStage,
      battlefield,
      (message) => {
        if (message.intent?.op === 'SEARCH_DECK') pendingDeckLimit = message.intent.value ?? null;
        // Optimism: a toggle whose outcome we can compute draws immediately. The confirming snapshot
        // reconciles to identical DOM; a rejected one is re-sent at the same seq and reverts it.
        const predicted = predictSnapshot(lastSnapshot, message.intent);
        if (predicted) {
          lastSnapshot = predicted;
          renderSnapshot(predicted);
        }
        sendToRoom({ ...message, room: currentRoom });
      },
      { onSearchPile: openPileSearch, onCreateToken, arrows: targetArrows },
    );
  }

  // Only the local panel is wired, so the opponent's honor stays read-only.
  if (selfPanel) {
    initPanelHonor(selfPanel, (message) => sendToRoom({ ...message, room: currentRoom }));
  }
  if (forceCounter) {
    initForceCounter(forceCounter, (message) => sendToRoom({ ...message, room: currentRoom }));
  }

  actionLog?.addEventListener('click', (e) => {
    const link = e.target?.closest?.('.log-card-link');
    // Search the whole stage, not just the battlefield: a named card may be in a province or discard.
    if (link && boardStage) highlightCard(boardStage, link.dataset.cardId);
  });

  const rail = document.getElementById('rail');
  const roomBody = document.querySelector('.room-body');
  const railResizer = document.getElementById('railResizer');
  const railToggle = document.getElementById('railToggle');
  let railCollapsed = false;
  if (roomBody && railResizer) {
    const setRailWidth = (width) => {
      if (railCollapsed) return;
      const rect = roomBody.getBoundingClientRect();
      const clamped = Math.max(240, Math.min(rect.width - 360, width));
      roomBody.style.setProperty('--rail-width', `${clamped}px`);
    };
    initSeparator(railResizer, {
      onPointer: (e) => setRailWidth(roomBody.getBoundingClientRect().right - e.clientX),
      onKey: (e) => {
        const width = rail?.getBoundingClientRect().width ?? 340;
        if (e.key === 'ArrowLeft') setRailWidth(width + 24);
        else if (e.key === 'ArrowRight') setRailWidth(width - 24);
        else return false;
        return true;
      },
    });
  }

  // Card anchors are measured against the battlefield at render time, so a size change (the rail
  // folding or resizing, the window resizing) re-renders before paint instead of on the next snapshot.
  if (battlefield) {
    new ResizeObserver(() => {
      if (lastSnapshot) renderSnapshot(lastSnapshot);
    }).observe(battlefield);
  }

  const railUnread = document.getElementById('railUnread');
  const chatToasts = document.getElementById('chatToasts');
  let unreadChats = 0;
  const labelRailToggle = () => {
    if (!railToggle) return;
    let label = railCollapsed ? 'Show the side panel' : 'Hide the side panel';
    if (unreadChats) label += ` (${unreadChats} unread)`;
    railToggle.ariaExpanded = String(!railCollapsed);
    railToggle.ariaLabel = label;
    railToggle.title = label;
    if (railUnread) {
      railUnread.hidden = !unreadChats;
      railUnread.textContent = unreadChats > 9 ? '9+' : String(unreadChats);
    }
  };
  function clearChatNotices() {
    unreadChats = 0;
    chatToasts?.replaceChildren();
    labelRailToggle();
  }
  const setRailCollapsed = (collapsed) => {
    railCollapsed = collapsed;
    roomBody?.classList.toggle('rail-collapsed', collapsed);
    if (!collapsed) clearChatNotices();
    labelRailToggle();
  };

  // A line someone else says while the rail is folded counts as unread on the fold tab, and shows
  // briefly as a toast in the board's corner unless toasts are muted or a drag is under way there.
  function noticeChatLine(line) {
    if (!railCollapsed || line.member === myMember || mutedMembers.has(line.member)) return;
    unreadChats += 1;
    labelRailToggle();
    if (!chatToasts || settings.muteChatToasts || boardStage?.querySelector?.('.is-dragging')) return;
    const toast = buildChatToast(line);
    let timer = null;
    const dismissLater = () => {
      timer = setTimeout(() => toast.remove(), CHAT_TOAST_MS);
    };
    toast.addEventListener('mouseenter', () => clearTimeout(timer));
    toast.addEventListener('mouseleave', dismissLater);
    toast.addEventListener('click', () => setRailCollapsed(false));
    chatToasts.appendChild(toast);
    while (chatToasts.children.length > CHAT_TOAST_LIMIT) chatToasts.children[0].remove();
    dismissLater();
  }
  if (railToggle) {
    // The tab sits on the resizer: keep a press on it from starting a drag.
    railToggle.addEventListener('pointerdown', (e) => e.stopPropagation());
    railToggle.addEventListener('click', () => setRailCollapsed(!railCollapsed));
  }

  const settings = loadPlaySettings();
  const applyCardSize = () => {
    if (!boardStage) return;
    setCardSize(boardStage, settings.cardWidth);
    if (lastSnapshot) renderSnapshot(lastSnapshot);
  };
  const applyPreviewSize = () => {
    roomView?.style.setProperty('--preview-w', `${settings.previewWidth}px`);
  };
  const applyForceCounterSize = () => {
    forceCounter?.style.setProperty('--force-counter-size', `${settings.forceCounterSize}px`);
  };
  applyCardSize();
  applyPreviewSize();
  applyForceCounterSize();
  setRailCollapsed(settings.startRailCollapsed);

  const settingsButton = document.getElementById('settingsButton');
  const settingsPanel = document.getElementById('settingsPanel');

  // While the preview size slider has focus, a preview floats beside the panel at the chosen size,
  // showing a card in play or in hand, else the dynasty back.
  let sizePreview = null;
  const showSizePreview = () => {
    const face = boardStage?.querySelector?.('.board-card img, .hand-strip img')?.src;
    const src = face ?? cardBacks.DYNASTY;
    if (!src || !settingsPanel) return;
    if (!sizePreview) {
      sizePreview = document.createElement('img');
      sizePreview.className = 'card-view settings-preview';
      sizePreview.alt = '';
      settingsPanel.parentNode?.appendChild(sizePreview);
    }
    sizePreview.src = src;
  };
  const hideSizePreview = () => {
    sizePreview?.remove();
    sizePreview = null;
  };

  const bindSlider = (prefix, range, key, apply) => {
    const input = document.getElementById(`${prefix}Input`);
    if (!input) return null;
    input.min = String(range.min);
    input.max = String(range.max);
    input.value = String(settings[key]);
    document.getElementById(`${prefix}Min`).textContent = `${range.min}px`;
    document.getElementById(`${prefix}Max`).textContent = `${range.max}px`;
    input.addEventListener('input', () => {
      settings[key] = Number(input.value);
      apply();
      savePlaySettings(settings);
    });
    return input;
  };
  bindSlider('cardSize', CARD_WIDTH, 'cardWidth', applyCardSize);
  const previewSizeInput = bindSlider('previewSize', PREVIEW_WIDTH, 'previewWidth', () => {
    applyPreviewSize();
    showSizePreview();
  });
  previewSizeInput?.addEventListener('blur', hideSizePreview);
  bindSlider('forceCounterSize', FORCE_COUNTER_SIZE, 'forceCounterSize', applyForceCounterSize);
  // Stop the preview slider at the widest preview this window can show. The saved width is kept, so
  // a taller window gives the larger preview back.
  const fitPreviewSlider = () => {
    if (!previewSizeInput) return;
    const max = previewWidthMax(globalThis.innerHeight);
    previewSizeInput.max = String(max);
    previewSizeInput.value = String(Math.min(settings.previewWidth, max));
    document.getElementById('previewSizeMax').textContent = `${max}px`;
  };
  fitPreviewSlider();
  globalThis.addEventListener?.('resize', fitPreviewSlider);

  const bindCheckbox = (id, key, apply = () => {}) => {
    const input = document.getElementById(id);
    if (!input) return;
    input.checked = settings[key];
    input.addEventListener('change', () => {
      settings[key] = input.checked;
      apply();
      savePlaySettings(settings);
    });
  };
  bindCheckbox('startRailCollapsedInput', 'startRailCollapsed');
  bindCheckbox('muteChatToastsInput', 'muteChatToasts');
  bindCheckbox('opponentsAdjustForceInput', 'opponentsAdjustForce', syncForceCounterOpen);

  if (settingsButton && settingsPanel) {
    const setSettingsOpen = (open) => {
      settingsPanel.hidden = !open;
      settingsButton.ariaExpanded = String(open);
      if (!open) hideSizePreview();
    };
    settingsButton.addEventListener('click', () => setSettingsOpen(settingsPanel.hidden));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !settingsPanel.hidden) setSettingsOpen(false);
    });
    document.addEventListener('pointerdown', (e) => {
      if (settingsPanel.hidden || e.target?.closest?.('#settingsPanel, #settingsButton')) return;
      setSettingsOpen(false);
    });
  }

  const railSplitter = document.getElementById('railSplitter');
  if (rail && railSplitter) {
    const setLogHeight = (height) => {
      const max = rail.getBoundingClientRect().height - 200;
      const clamped = Math.max(120, Math.min(max, height));
      rail.style.gridTemplateRows = `${clamped}px 10px 1fr`;
    };
    initSeparator(railSplitter, {
      onPointer: (e) => setLogHeight(e.clientY - rail.getBoundingClientRect().top),
      onKey: (e) => {
        const logHeight = rail.querySelector('.pane')?.getBoundingClientRect().height ?? 200;
        if (e.key === 'ArrowUp') setLogHeight(logHeight - 24);
        else if (e.key === 'ArrowDown') setLogHeight(logHeight + 24);
        else return false;
        return true;
      },
    });
  }

  createForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!myName) {
      setStatus('Sign in to play.');
      return;
    }
    try {
      const created = await createRoom({ name: roomName?.value.trim() });
      joinRoom(created.room_id);
    } catch (_) {
      setStatus('Could not create the room.');
    }
  });

  joinForm?.addEventListener('submit', (e) => {
    e.preventDefault();
    joinRoom(joinRoomId?.value || '');
  });

  observeByIdButton?.addEventListener('click', () => {
    joinRoom(joinRoomId?.value || '', { observe: true });
  });

  roomList?.addEventListener('click', (e) => {
    const closeId = e.target?.dataset?.closeId;
    if (closeId) {
      closeRoom(closeId);
      return;
    }
    const observeId = e.target?.dataset?.observeId;
    if (observeId) {
      joinRoom(observeId, { observe: true });
      return;
    }
    const id = e.target?.dataset?.roomId;
    if (id) joinRoom(id);
  });

  refreshButton?.addEventListener('click', loadRooms);

  loadRooms();
}

if (typeof window !== 'undefined') init();
