import { describe, it, beforeEach, afterEach, mock } from 'node:test';
import assert from 'node:assert/strict';

import { resetDOM } from '../deck_builder/dom-shim.js';
import { arrowGeometry, mountTargetArrows } from '../../../src/yasuki_web/static/site/target-arrows.js';

const box = (x, y, w = 80, h = 120) => ({ x, y, w, h });

describe('arrowGeometry', () => {
  it('leaves the source edge and lands its tip on the target edge', () => {
    const { start, tip } = arrowGeometry(box(0, 0), box(400, 0), 0);
    assert.deepEqual(start, { x: 80, y: 60 });
    assert.deepEqual(tip, { x: 400, y: 60 });
  });

  it('bows the two directions between a pair of cards to opposite sides', () => {
    const there = arrowGeometry(box(0, 0), box(400, 0));
    const back = arrowGeometry(box(400, 0), box(0, 0));
    assert.ok(there.control.y < 60 && back.control.y > 60);
  });

  it('runs center to center between overlapping cards, such as an attachment and its host', () => {
    const { start, tip } = arrowGeometry(box(0, 0), box(20, -30), 0);
    assert.deepEqual(start, { x: 40, y: 60 });
    assert.deepEqual(tip, { x: 60, y: 30 });
  });

  it('ends the shaft inside the head, short of the tip', () => {
    const { path, head, tip } = arrowGeometry(box(0, 0), box(400, 0), 0);
    const shaftEnd = Number(path.split(' ').at(-1).split(',')[0]);
    assert.ok(shaftEnd < tip.x);
    assert.equal(head.split(' ')[0], '400.0,60.0', 'the head polygon starts at the tip');
  });

  it('meets a zero-size box, the pointer while aiming, at its point', () => {
    const { tip } = arrowGeometry(box(0, 0), { x: 300, y: 200, w: 0, h: 0 });
    assert.deepEqual(tip, { x: 300, y: 200 });
  });
});

describe('mountTargetArrows', () => {
  let stage;

  beforeEach(() => {
    resetDOM();
    mock.timers.enable({ apis: ['setTimeout'] });
    globalThis.requestAnimationFrame = () => 0;
    stage = document.createElement('main');
  });

  afterEach(() => {
    mock.timers.reset();
    delete globalThis.requestAnimationFrame;
  });

  const overlay = () => stage.children[0];
  const arrowClasses = () => overlay().children.map((group) => group.getAttribute('class'));

  it('draws one arrow per source, colored by the near or far seat', () => {
    const arrows = mountTargetArrows(stage, { lifetime: 5000 });
    arrows.add(['a', 'b'], 't', true);
    arrows.add(['c'], 't', false);
    assert.deepEqual(arrowClasses(), [
      'target-arrow near',
      'target-arrow near',
      'target-arrow far',
    ]);
  });

  it('fades each arrow out on its own clock', () => {
    const arrows = mountTargetArrows(stage, { lifetime: 5000 });
    arrows.add(['a'], 't', true);
    mock.timers.tick(3000);
    arrows.add(['b'], 't', false);
    mock.timers.tick(2000);
    assert.deepEqual(arrowClasses(), ['target-arrow far'], 'the first is gone, the second stays');
    mock.timers.tick(3000);
    assert.equal(overlay().children.length, 0);
  });

  it('drops the oldest arrows past the limit, and never builds more than it from one targeting', () => {
    const arrows = mountTargetArrows(stage, { lifetime: 5000, limit: 2 });
    arrows.add(['a'], 't', true);
    arrows.add(['b', 'c'], 't', false);
    assert.deepEqual(arrowClasses(), ['target-arrow far', 'target-arrow far']);
    arrows.add(['d', 'e', 'f'], 't', true);
    assert.deepEqual(arrowClasses(), ['target-arrow near', 'target-arrow near']);
    const gradients = overlay().children.map((group) => group.children[0].getAttribute('id'));
    assert.deepEqual(gradients, ['target-arrow-gradient-4', 'target-arrow-gradient-5']);
  });

  it('keeps one preview arrow per source while aiming, and clears them', () => {
    const arrows = mountTargetArrows(stage);
    arrows.aim(['a', 'b'], 10, 10);
    arrows.aim(['a', 'b'], 20, 20);
    assert.deepEqual(arrowClasses(), ['target-arrow near aiming', 'target-arrow near aiming']);
    arrows.stopAiming();
    assert.equal(overlay().children.length, 0);
  });
});
