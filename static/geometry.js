/* Where things are on a sheet, in mm. geometry.py has the same rules for the export. */
const FLUSH = 0.5; // this close to an edge counts as on it

/* The back, the spine and the front of a cover, from left to right, each as [start, end]. */
export function coverZones(book) {
  const w = Math.min(book.width, book.coverWidth / 2);
  return [[0, w], [w, book.coverWidth - w], [book.coverWidth - w, book.coverWidth]];
}
/* The part that is bound: the spine of the cover, or the fold between two pages, which has no width. */
export const foldOf = (book, k) => (k === 'cover' ? coverZones(book)[1] : [book.width, book.width]);
/* The space for the left page, the right page, or both. On the cover these leave the spine free. */
export function pageArea(book, k, side) {
  const [w, h] = k === 'cover' ? [book.coverWidth, book.coverHeight] : [2 * book.width, book.height];
  if (side === 'both') return { x: 0, y: 0, w, h };
  const [lo, hi] = foldOf(book, k);
  return side === 'left' ? { x: 0, y: 0, w: lo, h } : { x: hi, y: 0, w: w - hi, h };
}
/* What lies on the edge of the sheet runs on past it, because the printer cuts there. */
export function bledBox({ x, y, w, h }, size, by) {
  const from = (v) => (v >= -by && v <= FLUSH ? -by : v), to = (v, edge) => (v >= edge - FLUSH && v <= edge + by ? edge + by : v);
  const left = from(x), top = from(y);
  return { x: left, y: top, w: to(x + w, size.w) - left, h: to(y + h, size.h) - top };
}
/* The part of a shape (a list of [x, y]) on one side of a line: where sign * point[axis] >= sign * at. */
function cut(shape, axis, at, sign) {
  const inside = (p) => sign * (p[axis] - at) >= 0, kept = [];
  shape.forEach((p, n) => {
    const q = shape[(n + 1) % shape.length];
    if (inside(p)) kept.push(p);
    if (inside(p) !== inside(q)) { const t = (at - p[axis]) / (q[axis] - p[axis]); kept.push([p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])]); }
  });
  return kept;
}
const within = (shape, { x, y, w, h }) => cut(cut(cut(cut(shape, 0, x, 1), 0, x + w, -1), 1, y, 1), 1, y + h, -1);
const surface = (shape) => Math.abs(shape.reduce((sum, [x, y], n) => { const [a, b] = shape[(n + 1) % shape.length]; return sum + x * b - a * y; }, 0)) / 2;
/* For each face of a photo: `seen`, how much of it is left once the frame and the printer have cut,
   and `fold`, whether it lies across the fold or on the spine. `frame` is the box with its bleed and
   its turn `r`, `full` the whole photo behind it, `sheet` the part of the sheet that stays. */
export function faceMetrics(faces, frame, full, sheet, [lo, hi]) {
  const a = (frame.r || 0) * Math.PI / 180, [cx, cy] = [frame.x + frame.w / 2, frame.y + frame.h / 2];
  const x = frame.x + (frame.w - full.w) * frame.fx, y = frame.y + (frame.h - full.h) * frame.fy;
  return faces.map(([x1, y1, x2, y2]) => {
    const [l, t, r, b] = [x + x1 * full.w, y + y1 * full.h, x + x2 * full.w, y + y2 * full.h];
    const shape = within(within([[l, t], [r, t], [r, b], [l, b]], frame)
      .map(([px, py]) => [cx + (px - cx) * Math.cos(a) - (py - cy) * Math.sin(a), cy + (px - cx) * Math.sin(a) + (py - cy) * Math.cos(a)]), sheet);
    const seen = surface(shape) / ((r - l) * (b - t)), xs = shape.map((p) => p[0]);
    return { seen, fold: seen > 0.5 && Math.min(...xs) < hi - 1 && Math.max(...xs) > lo + 1 };
  });
}
/* What is wrong with the place of a text: 'edge', and 'near' the fold or right 'across' it.
   A text that is meant for the spine is fine there. */
export function textZones({ x, y, r, b }, size, [lo, hi], safe) {
  const edge = safe - 0.1, found = [];
  if (x < edge || y < edge || r > size.w - edge || b > size.h - edge) found.push('edge');
  if (hi > lo && x > lo - 0.1 && r < hi + 0.1) return found;
  if (x < (hi > lo ? hi : lo) - 0.1 && r > (hi > lo ? lo : hi) + 0.1) found.push('across');
  else if (x < hi + edge && r > lo - edge) found.push('near');
  return found;
}
/* Where a toolbar goes: above what is selected, clear of the handle that turns it, else below, else inside.
   `box` and `view`, the part in sight, are { x, y, r, b }; `bar` is { w, h }. All in pixels. */
export function placeBar(box, bar, view) {
  const low = view.y + 4, high = view.b - 4 - bar.h, fits = (y) => y >= low && y <= high;
  const y = [box.y - 40 - bar.h, box.b + 12].find(fits) ?? Math.max(low, Math.min(high, box.y + 12));
  return { x: Math.max(view.x + 4, Math.min(view.r - 4 - bar.w, (box.x + box.r - bar.w) / 2)), y };
}
