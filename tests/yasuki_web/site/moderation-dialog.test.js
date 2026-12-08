import { describe, it, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

import { resetDOM } from '../deck_builder/dom-shim.js';
import {
  memberActions,
  memberTags,
  openModerationDialog,
} from '../../../src/yasuki_web/static/site/moderation-dialog.js';

beforeEach(() => {
  resetDOM();
});

const member = (id, name, overrides = {}) => ({
  id,
  name,
  seated: false,
  connected: true,
  muted: false,
  ...overrides,
});

const offered = (actions) => actions.map(({ label, enabled }) => [label, enabled]);

describe('memberActions', () => {
  it('offers a seated player Unseat, Kick and Mute', () => {
    const actions = memberActions(member('m2', 'Kenji', { seated: true }), { you: 'm1', openSeats: 0 });
    assert.deepEqual(offered(actions), [
      ['Unseat', true],
      ['Kick', true],
      ['Mute', true],
    ]);
  });

  it('greys out Seat for an observer while every seat is taken', () => {
    const [seat] = memberActions(member('m3', 'Mallory'), { you: 'm1', openSeats: 0 });
    assert.deepEqual([seat.label, seat.enabled], ['Seat', false]);
  });

  it('offers Unmute to a muted member', () => {
    const actions = memberActions(member('m3', 'Mallory', { muted: true }), { you: 'm1', openSeats: 1 });
    assert.deepEqual(offered(actions), [
      ['Seat', true],
      ['Kick', true],
      ['Unmute', true],
    ]);
  });

  it("greys out every action on the viewer's own row", () => {
    const actions = memberActions(member('m1', 'Ada', { seated: true }), { you: 'm1', openSeats: 1 });
    assert.ok(actions.every((a) => !a.enabled));
  });
});

describe('memberTags', () => {
  it('marks the host and a seated player, and an absent seated player as away', () => {
    assert.deepEqual(memberTags(member('m1', 'Ada', { seated: true }), { host: 'm1' }), ['host', 'seated']);
    assert.deepEqual(memberTags(member('m2', 'Kenji', { seated: true, connected: false }), { host: 'm1' }), [
      'seated, away',
    ]);
    assert.deepEqual(memberTags(member('m3', 'Mallory'), { host: 'm1' }), []);
  });
});

describe('openModerationDialog', () => {
  const roster = (members, openSeats = 0) => ({ host: 'm1', open_seats: openSeats, members });
  const rowsOf = (handle) => handle.el.children[0].children[1].children; // modal -> [header, list]
  const button = (row, label) => row.children.find((c) => c.textContent === label);

  it('sends a MODERATE frame naming the member when an action is clicked', () => {
    const sent = [];
    const handle = openModerationDialog({
      roster: roster([member('m1', 'Ada', { seated: true }), member('m2', 'Kenji', { seated: true })]),
      you: 'm1',
      send: (frame) => sent.push(frame),
    });

    button(rowsOf(handle)[1], 'Kick')._emit('click', {});
    assert.deepEqual(sent, [{ type: 'MODERATE', moderate: { action: 'KICK', member: 'm2' } }]);
  });

  it('redraws its rows from a newer roster', () => {
    const handle = openModerationDialog({
      roster: roster([member('m1', 'Ada', { seated: true }), member('m3', 'Mallory')]),
      you: 'm1',
      send: () => {},
    });
    assert.equal(button(rowsOf(handle)[1], 'Seat').disabled, true);

    handle.update(roster([member('m1', 'Ada', { seated: true }), member('m3', 'Mallory')], 1));
    assert.equal(button(rowsOf(handle)[1], 'Seat').disabled, false);
  });
});
