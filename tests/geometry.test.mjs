import assert from 'node:assert/strict';
import { test } from 'node:test';
import { bledBox, coverZones, faceMetrics, foldOf, pageArea, placeBar, textZones } from '../static/geometry.js';

const BOOK = { pages: 26, width: 280, height: 210, coverWidth: 570, coverHeight: 214 };
const size = (k) => pageArea(BOOK, k, 'both');
/* One face in a square photo of 100 mm, placed by its middle. */
function face(k, x, y, box, r = 0, sheet = size(k)) {
  const photo = { x: x - 50, y: y - 50, w: 100, h: 100, fx: 0.5, fy: 0.5, r };
  return faceMetrics([box], photo, { w: 100, h: 100 }, sheet, foldOf(BOOK, k))[0];
}

test('the spine belongs to neither side of the cover', () => {
  assert.deepEqual(coverZones(BOOK), [[0, 280], [280, 290], [290, 570]]);
  assert.deepEqual(pageArea(BOOK, 'cover', 'left'), { x: 0, y: 0, w: 280, h: 214 });
  assert.deepEqual(pageArea(BOOK, 'cover', 'right'), { x: 290, y: 0, w: 280, h: 214 });
  assert.deepEqual(pageArea(BOOK, '2', 'right'), { x: 280, y: 0, w: 280, h: 210 });
});
test('a face in the part that is cut off does not count as visible', () => {
  const frame = { ...bledBox({ x: 0, y: 0, w: 100, h: 100 }, size('cover'), 10), fx: 0, fy: 0, r: 0 };
  const [out, half, fine] = faceMetrics([[0, 0.5, 0.09, 0.6], [0, 0.5, 0.18, 0.6], [0.5, 0.5, 0.6, 0.6]], frame, { w: 110, h: 110 }, size('cover'), foldOf(BOOK, 'cover'));
  assert.ok(out.seen < 0.01 && Math.abs(half.seen - 0.5) < 0.03 && fine.seen > 0.99);
});
test('the unprinted half hides a face', () => {
  assert.ok(face('0', 280, 100, [0.4, 0.4, 0.6, 0.6], 0, { x: 280, y: 0, w: 280, h: 210 }).seen < 0.51);
});
test('faces on the fold are found when the photo is turned', () => {
  for (const r of [0, 1, 15, 45, 90, 200]) assert.ok(face('2', 280, 100, [0.4, 0.4, 0.6, 0.6], r).fold, r);
  const aside = [0.8, 0.45, 0.9, 0.55]; // right of the middle; a half turn puts it at the left
  assert.ok(!face('2', 280, 100, aside).fold && !face('2', 280, 100, aside, 180).fold);
  assert.ok(!face('2', 245, 100, aside, 90).fold && face('2', 245, 100, aside).fold);
});
test('a face is on the spine anywhere on its width', () => {
  assert.ok(face('cover', 285, 100, [0.48, 0.48, 0.52, 0.52]).fold);
  assert.ok(!face('cover', 300, 100, [0.48, 0.48, 0.52, 0.52]).fold);
  assert.ok(!face('2', 285, 100, [0.48, 0.48, 0.52, 0.52]).fold);
});
test('texts are told about the edge and the fold separately', () => {
  const zones = (k, x, r, y = 50) => textZones({ x, r, y, b: y + 20 }, size(k), foldOf(BOOK, k), 5);
  assert.deepEqual(zones('2', 20, 200), []);
  assert.deepEqual(zones('2', 200, 279), ['near']);
  assert.deepEqual(zones('2', 200, 300), ['across']);
  assert.deepEqual(zones('2', 200, 300, 2), ['edge', 'across']);
  assert.deepEqual(zones('cover', 200, 277), ['near']);
  assert.deepEqual(zones('cover', 200, 283), ['across']);
  assert.deepEqual(zones('cover', 281, 289), []); // the title on the spine
  assert.deepEqual(zones('cover', 300, 500), []);
});
test('the toolbar stays beside the selection and in view', () => {
  const view = { x: 0, y: 0, r: 800, b: 600 }, bar = { w: 200, h: 40 }, at = (x, y, r, b, v = view) => placeBar({ x, y, r, b }, bar, v);
  assert.deepEqual(at(300, 200, 500, 400), { x: 300, y: 120 });
  assert.deepEqual(at(300, 20, 500, 200), { x: 300, y: 212 }); // no room above
  assert.deepEqual(at(0, 200, 50, 300), { x: 4, y: 120 }); // left edge
  assert.deepEqual(at(750, 200, 800, 300), { x: 596, y: 120 }); // right edge
  assert.deepEqual(at(-100, -100, 900, 700), { x: 300, y: 4 }); // larger than the window
  // A photo that fills the page: inside it, clear of the handles at its top edge.
  assert.deepEqual(at(0, 0, 400, 528, { x: -36, y: -36, r: 764, b: 564 }), { x: 100, y: 12 });
  assert.deepEqual(at(300, 590, 500, 900), { x: 300, y: 510 }); // mostly below the window
});
