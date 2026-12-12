// Targeting arrows. A seat points one or more cards at another, and every client draws a curved arrow
// from each source to the target. An arrow follows its cards as they move or re-render, and fades out
// on its own once its lifetime runs out, independently of any arrow drawn before or after it.

import { canTarget } from './board.js';

export const ARROW_MS = 5000;
export const MAX_ARROWS = 32;

// How far the curve bows off the straight line between the cards, as a share of that line's length.
// Every arrow bows to the same side of its direction of travel, so A -> B and B -> A never overlap.
const ARROW_BEND = 0.2;
const HEAD_LENGTH = 21;
const HEAD_HALF_WIDTH = 11;
// Where the shaft stops inside the head, as a share of its length, so it never pokes past the barbs.
const HEAD_NOTCH = 0.55;
const TARGET_RING_PAD = 5;

const SVG_NS = 'http://www.w3.org/2000/svg';

// Distance from a box's center to its edge along the unit vector (ux, uy).
function rimDistance(box, ux, uy) {
  if (!ux && !uy) return 0;
  const reachX = ux ? box.w / 2 / Math.abs(ux) : Infinity;
  const reachY = uy ? box.h / 2 / Math.abs(uy) : Infinity;
  return Math.min(reachX, reachY);
}

function unit(dx, dy) {
  const length = Math.hypot(dx, dy) || 1;
  return { x: dx / length, y: dy / length };
}

const point = (p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`;

// Whether two boxes share any area, as an attachment and the card it rides do.
const overlapping = (a, b, dx, dy) =>
  Math.abs(dx) < (a.w + b.w) / 2 && Math.abs(dy) < (a.h + b.h) / 2;

// The arrow from box `from` to box `to`, each `{x, y, w, h}` with a top-left corner, in one frame. The
// shaft is a quadratic curve leaving the source's edge and ending in a notched head whose tip touches
// the target's edge. Overlapping boxes have no edge between them, so that arrow runs center to center.
// Returns the shaft path, the head polygon's points, and the start, control and tip points.
export function arrowGeometry(from, to, bend = ARROW_BEND) {
  const source = { x: from.x + from.w / 2, y: from.y + from.h / 2 };
  const target = { x: to.x + to.w / 2, y: to.y + to.h / 2 };
  const dx = target.x - source.x;
  const dy = target.y - source.y;
  const control = {
    x: (source.x + target.x) / 2 + dy * bend,
    y: (source.y + target.y) / 2 - dx * bend,
  };

  const clipped = !overlapping(from, to, dx, dy);

  const out = unit(control.x - source.x, control.y - source.y);
  const outReach = clipped ? rimDistance(from, out.x, out.y) : 0;
  const start = { x: source.x + out.x * outReach, y: source.y + out.y * outReach };

  const into = unit(target.x - control.x, target.y - control.y);
  const inReach = clipped ? rimDistance(to, into.x, into.y) : 0;
  const tip = { x: target.x - into.x * inReach, y: target.y - into.y * inReach };

  const back = { x: tip.x - into.x * HEAD_LENGTH, y: tip.y - into.y * HEAD_LENGTH };
  const notch = {
    x: tip.x - into.x * HEAD_LENGTH * HEAD_NOTCH,
    y: tip.y - into.y * HEAD_LENGTH * HEAD_NOTCH,
  };
  const left = { x: back.x - into.y * HEAD_HALF_WIDTH, y: back.y + into.x * HEAD_HALF_WIDTH };
  const right = { x: back.x + into.y * HEAD_HALF_WIDTH, y: back.y - into.x * HEAD_HALF_WIDTH };

  return {
    path: `M${point(start)} Q${point(control)} ${point(notch)}`,
    head: [tip, left, notch, right].map(point).join(' '),
    start,
    control,
    tip,
  };
}

function svgNode(tag, className, attributes = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  if (className) el.setAttribute('class', className);
  for (const [name, value] of Object.entries(attributes)) el.setAttribute(name, value);
  return el;
}

// The layered pieces of one arrow, all inside a group whose class sets its color: a soft halo under
// the shaft, the gradient shaft, a glint that runs along it, a socket at the source, the head, and a
// ring pulsing round the target.
function buildArrow(gradientId, className) {
  const group = svgNode('g', `target-arrow ${className}`);
  const gradient = svgNode('linearGradient', null, {
    id: gradientId,
    gradientUnits: 'userSpaceOnUse',
  });
  gradient.append(
    svgNode('stop', 'arrow-stop-faint', { offset: '0' }),
    svgNode('stop', 'arrow-stop-solid', { offset: '1' }),
  );
  const parts = {
    gradient,
    halo: svgNode('path', 'arrow-halo'),
    shaft: svgNode('path', 'arrow-shaft', { pathLength: '1', stroke: `url(#${gradientId})` }),
    glint: svgNode('path', 'arrow-glint', { pathLength: '1' }),
    socket: svgNode('circle', 'arrow-socket', { r: '4' }),
    ring: svgNode('rect', 'arrow-ring', { rx: '8' }),
    head: svgNode('polygon', 'arrow-head'),
  };
  group.append(...Object.values(parts));
  return { group, parts };
}

function drawArrow({ group, parts }, from, to) {
  if (!from || !to) {
    group.setAttribute('visibility', 'hidden');
    return;
  }
  group.removeAttribute('visibility');
  const { path, head, start, tip } = arrowGeometry(from, to);
  for (const piece of [parts.halo, parts.shaft, parts.glint]) piece.setAttribute('d', path);
  parts.head.setAttribute('points', head);
  parts.socket.setAttribute('cx', start.x.toFixed(1));
  parts.socket.setAttribute('cy', start.y.toFixed(1));
  parts.gradient.setAttribute('x1', start.x.toFixed(1));
  parts.gradient.setAttribute('y1', start.y.toFixed(1));
  parts.gradient.setAttribute('x2', tip.x.toFixed(1));
  parts.gradient.setAttribute('y2', tip.y.toFixed(1));
  parts.ring.setAttribute('x', (to.x - TARGET_RING_PAD).toFixed(1));
  parts.ring.setAttribute('y', (to.y - TARGET_RING_PAD).toFixed(1));
  parts.ring.setAttribute('width', (to.w + 2 * TARGET_RING_PAD).toFixed(1));
  parts.ring.setAttribute('height', (to.h + 2 * TARGET_RING_PAD).toFixed(1));
}

// Mount the arrow overlay on `stage`, the board stage spanning the battlefield and both seats' zones.
// `add` queues the arrows for one targeting, colored for the seat at the near (bottom) or far edge of
// this viewer's board, `aim` draws the preview while a target is being picked, and `stopAiming`
// clears that preview.
export function mountTargetArrows(stage, { lifetime = ARROW_MS, limit = MAX_ARROWS } = {}) {
  const svg = svgNode('svg', 'target-arrows', { 'aria-hidden': 'true' });
  stage.appendChild(svg);

  const live = [];
  let aiming = [];
  let frame = null;
  let made = 0;

  // Card elements by id, kept across frames: the reconciling render reuses a card's element, so a
  // lookup is repeated only once the cached element has left the document or the targetable zones.
  const elements = new Map();
  const elementOf = (cardId) => {
    const cached = elements.get(cardId);
    if (cached?.isConnected && canTarget(cached)) return cached;
    const found = [...stage.querySelectorAll(`[data-card-id="${CSS.escape(cardId)}"]`)].find(canTarget);
    if (found) elements.set(cardId, found);
    else elements.delete(cardId);
    return found;
  };

  // Every box this frame needs, read before any arrow is drawn so layout is computed once per frame.
  const boxesOf = (cardIds) => {
    const origin = svg.getBoundingClientRect();
    const boxes = new Map();
    for (const cardId of cardIds) {
      if (boxes.has(cardId)) continue;
      const rect = elementOf(cardId)?.getBoundingClientRect();
      boxes.set(
        cardId,
        rect && { x: rect.left - origin.left, y: rect.top - origin.top, w: rect.width, h: rect.height },
      );
    }
    return { origin, boxes };
  };

  const newArrow = (className) => {
    made += 1;
    const arrow = buildArrow(`target-arrow-gradient-${made}`, className);
    svg.appendChild(arrow.group);
    return arrow;
  };

  const drop = (arrow) => {
    const index = live.indexOf(arrow);
    if (index < 0) return;
    live.splice(index, 1);
    clearTimeout(arrow.timer);
    arrow.group.remove();
    if (!live.length) elements.clear();
  };

  const tick = () => {
    const { boxes } = boxesOf(live.flatMap((arrow) => [arrow.sourceId, arrow.targetId]));
    for (const arrow of live) drawArrow(arrow, boxes.get(arrow.sourceId), boxes.get(arrow.targetId));
    frame = live.length ? requestAnimationFrame(tick) : null;
  };

  const add = (sourceIds, targetId, near) => {
    for (const sourceId of sourceIds.slice(0, limit)) {
      const arrow = { ...newArrow(near ? 'near' : 'far'), sourceId, targetId };
      arrow.group.style.animationDuration = `${lifetime}ms`;
      arrow.timer = setTimeout(() => drop(arrow), lifetime);
      live.push(arrow);
    }
    while (live.length > limit) drop(live[0]);
    if (frame === null) tick();
  };

  const stopAiming = () => {
    for (const arrow of aiming) arrow.group.remove();
    aiming = [];
  };

  const aim = (sourceIds, clientX, clientY) => {
    if (aiming.length !== sourceIds.length) {
      stopAiming();
      aiming = sourceIds.map(() => newArrow('near aiming'));
    }
    const { origin, boxes } = boxesOf(sourceIds);
    const pointer = { x: clientX - origin.left, y: clientY - origin.top, w: 0, h: 0 };
    sourceIds.forEach((sourceId, i) => drawArrow(aiming[i], boxes.get(sourceId), pointer));
  };

  return { add, aim, stopAiming };
}
