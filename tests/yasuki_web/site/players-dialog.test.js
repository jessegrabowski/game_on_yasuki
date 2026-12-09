import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import { resetDOM } from '../deck_builder/dom-shim.js';
import {
  memberActions,
  memberTags,
  openPlayersDialog,
} from '../../../src/yasuki_web/static/site/players-dialog.js';

beforeEach(() => {
  resetDOM();
});

const member = (id, name, overrides = {}) => ({
  id,
  name,
  seated: false,
  held: false,
  admin: false,
  ...overrides,
});

const offered = (actions) => actions.map(({ label, enabled }) => [label, enabled]);
const viewer = (overrides = {}) => ({
  you: 'm1',
  moderates: false,
  openSeats: 0,
  muted: new Set(),
  ...overrides,
});
const moderator = viewer({ moderates: true });

describe('memberActions', () => {
  it('offers the host Unseat, Kick and Mute on a seated player', () => {
    const actions = memberActions(member('m2', 'Kenji', { seated: true }), moderator);
    assert.deepEqual(offered(actions), [
      ['Unseat', true],
      ['Kick', true],
      ['Mute', true],
    ]);
  });

  it('greys out Seat for an observer while every seat is taken', () => {
    const [seat] = memberActions(member('m3', 'Mallory'), moderator);
    assert.deepEqual([seat.label, seat.enabled], ['Seat', false]);
  });

  it('offers a member who is not the host only Mute, or Unmute once muted', () => {
    const kenji = member('m2', 'Kenji', { seated: true });
    assert.deepEqual(offered(memberActions(kenji, viewer())), [['Mute', true]]);
    const muting = viewer({ muted: new Set(['m2']) });
    assert.deepEqual(offered(memberActions(kenji, muting)), [['Unmute', true]]);
  });

  it("offers Leave seat on the viewer's own row, Take seat while one is held, else nothing", () => {
    const seatedSelf = member('m1', 'Ada', { seated: true });
    const heldSelf = member('m1', 'Ada', { held: true });
    assert.deepEqual(offered(memberActions(seatedSelf, moderator)), [['Leave seat', true]]);
    assert.deepEqual(offered(memberActions(heldSelf, viewer())), [['Take seat', true]]);
    assert.deepEqual(memberActions(member('m1', 'Ada'), viewer()), []);
  });

  it('offers neither Kick nor Mute on an admin, and Unseat only to another admin', () => {
    const shiro = member('m4', 'Shiro', { seated: true, admin: true });
    const admin = viewer({ moderates: true, viewerIsAdmin: true });
    assert.deepEqual(memberActions(shiro, moderator), []);
    assert.deepEqual(offered(memberActions(shiro, admin)), [['Unseat', true]]);
  });

  it('offers the host Unseat on a member whose seat is held', () => {
    const [release] = memberActions(member('m2', 'Kenji', { held: true }), moderator);
    assert.equal(release.label, 'Unseat');
  });
});

describe('memberTags', () => {
  it('marks the viewer, the host, a seated player, and a held seat', () => {
    const context = { you: 'm1', host: 'm1' };
    const ada = member('m1', 'Ada', { seated: true });
    assert.deepEqual(memberTags(ada, context), ['you', 'host', 'seated']);
    assert.deepEqual(memberTags(member('m2', 'Kenji', { held: true }), context), ['seat held']);
    assert.deepEqual(memberTags(member('m3', 'Mallory'), context), []);
  });
});

describe('openPlayersDialog', () => {
  const roster = (members, openSeats = 0) => ({ host: 'm1', open_seats: openSeats, members });
  const rowsOf = (handle) => handle.el.children[0].children[1].children; // modal -> [header, list]
  const button = (row, label) => row.children.find((c) => c.textContent === label);

  it('sends a MODERATE frame for a seating action and keeps Mute local', () => {
    const sent = [];
    const toggled = [];
    const handle = openPlayersDialog({
      roster: roster([
        member('m1', 'Ada', { seated: true }),
        member('m2', 'Kenji', { seated: true }),
      ]),
      you: 'm1',
      muted: new Set(),
      send: (frame) => sent.push(frame),
      onToggleMute: (id) => toggled.push(id),
    });

    button(rowsOf(handle)[1], 'Kick')._emit('click', {});
    button(rowsOf(handle)[1], 'Mute')._emit('click', {});
    assert.deepEqual(sent, [{ type: 'MODERATE', moderate: { action: 'KICK', member: 'm2' } }]);
    assert.deepEqual(toggled, ['m2']);
  });

  it('gives an admin viewer the host tools in a room they do not host', () => {
    const handle = openPlayersDialog({
      roster: roster([
        member('m2', 'Kenji', { seated: true }),
        member('m4', 'Shiro', { admin: true }),
      ]),
      you: 'm4',
      muted: new Set(),
      send: () => {},
      onToggleMute: () => {},
    });
    assert.ok(button(rowsOf(handle)[0], 'Kick'));
  });

  it('redraws its rows from a newer roster, or from the current one after a mute', () => {
    const muted = new Set();
    const handle = openPlayersDialog({
      roster: roster([member('m1', 'Ada', { seated: true }), member('m3', 'Mallory')]),
      you: 'm1',
      muted,
      send: () => {},
      onToggleMute: () => {},
    });
    assert.equal(button(rowsOf(handle)[1], 'Seat').disabled, true);

    handle.update(roster([member('m1', 'Ada', { seated: true }), member('m3', 'Mallory')], 1));
    assert.equal(button(rowsOf(handle)[1], 'Seat').disabled, false);

    muted.add('m3');
    handle.update();
    assert.ok(button(rowsOf(handle)[1], 'Unmute'));
  });
});
