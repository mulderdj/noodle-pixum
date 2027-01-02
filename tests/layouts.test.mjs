import assert from 'node:assert/strict';
import { test } from 'node:test';
import { combine, curves, matrix } from '../static/adjust.js';
import { arrangements, chapters, divide, focus, share } from '../static/layouts.js';

const photos = (...ratios) => ratios.map((ratio) => ({ ratio, w: 4000 * ratio, h: 4000 }));
const inside = ({ x, y, w, h }, W, H) => x > -0.01 && y > -0.01 && x + w < W + 0.01 && y + h < H + 0.01;

test('arrangements stay on the page and hardly crop', () => {
  const some = photos(1.5, 1.5, 0.67, 1);
  for (const { boxes } of arrangements(some, 180, 250)) {
    assert.equal(boxes.length, 4);
    boxes.forEach((b, i) => {
      assert.ok(inside(b, 180, 250));
      assert.ok(Math.abs(Math.log(b.w / b.h / some[i].ratio)) < Math.log(1.16));
    });
  }
});
test('divide uses every photo once, in order, and starts a page after a pause', () => {
  const day = 24 * 3600e3, some = photos(...Array(8).fill(1.5)).map((p, i) => ({ ...p, n: i, time: 1e12 + (i > 2 ? 3 * day : 0) + i * 1000 }));
  const pages = divide(some, 2, 180, 250);
  assert.deepEqual(pages.flat().map((c) => c.photo.n), [0, 1, 2, 3, 4, 5, 6, 7]);
  assert.equal(pages[0].length, 3);
  assert.deepEqual(divide([], 3, 180, 250), []);
});
test('focus keeps a face in view', () => {
  const { fx, fy } = focus([[0.05, 0.4, 0.15, 0.55]], 0.5, 1);
  assert.ok(fx * 0.5 <= 0.05 && fy === 0.5);
});
test('chapters follow places and pauses', () => {
  const at = (day, city) => ({ day, city });
  const trip = [...Array(5).fill(at('2026-05-01', 'Rome')), ...Array(5).fill(at('2026-05-02', 'Naples')), ...Array(5).fill(at('2026-05-09', 'Naples'))];
  assert.deepEqual(chapters(trip, 5).map((c) => c.name), ['Rome', 'Naples', 'Naples']);
  assert.equal(chapters(trip.slice(0, 5), 5), null);
});
test('share gives every chapter a page and none more than it can fill', () => {
  assert.deepEqual(share([1, 30, 9], 10), [1, 7, 2]);
  assert.deepEqual(share([1, 1], 10), [1, 1]);
});
test('adjustments add up, and no change is null', () => {
  assert.equal(combine(null, { exposure: 0 }), null);
  const sum = combine({ exposure: 80, bw: true }, { exposure: 80 });
  assert.equal(sum.exposure, 100);
  for (const line of matrix(sum)) assert.ok(Math.abs(line.reduce((a, b) => a + b) - 1) < 1e-9);
  for (const curve of curves(sum)) assert.ok(curve.every((v, i) => !i || v >= curve[i - 1]));
});
