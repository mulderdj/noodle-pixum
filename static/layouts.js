/* Automatic layouts: arrangements that fit the shape of the photos. Sizes in mm.
   A photo is { ratio, w, h, time }: width / height, pixels if known, milliseconds if known. */
export const MARGIN = 12, GAP = 4;
const MOST = 9, HOUR = 3600e3;
const round = (v) => Math.round(v * 100) / 100;
const STRETCH = 1.15; // cropped by at most this much if that fills the page; otherwise not at all

/* Every way to divide n photos, in order, into at most 5 groups of at most 5. */
function splits(n, groups = 5) {
  if (!n) return [[]];
  if (!groups) return [];
  const all = [];
  for (let first = 1; first <= Math.min(n, 5); first++) for (const rest of splits(n - first, groups - 1)) all.push([first, ...rest]);
  return all;
}
/* Rows over the full width, each as high as its photos ask for, together fitted to the height. */
function rows(ratios, W, H, groups) {
  let at = 0;
  const lines = groups.map((n) => {
    const own = ratios.slice(at, at += n);
    return { own, h: (W - GAP * (n - 1)) / own.reduce((a, b) => a + b, 0) };
  });
  const room = H - GAP * (groups.length - 1), wish = room / lines.reduce((a, l) => a + l.h, 0);
  const stretch = wish > STRETCH || wish < 1 / STRETCH ? 1 : wish, shrink = Math.min(1, wish / stretch);
  const boxes = [];
  let y = (room - lines.reduce((a, l) => a + l.h * stretch * shrink, 0)) / 2;
  for (const { own, h } of lines) {
    const widths = own.map((r) => r * h * shrink);
    let x = (W - GAP * (own.length - 1) - widths.reduce((a, b) => a + b, 0)) / 2;
    for (const w of widths) { boxes.push({ x, y, w, h: h * stretch * shrink }); x += w + GAP; }
    y += h * stretch * shrink + GAP;
  }
  return { boxes, crop: 1 - Math.min(stretch, 1 / stretch) };
}
/* Lower is better: white space, cropping, tiny photos and blurry prints all count against it. */
function price({ boxes, crop }, photos, W, H) {
  const sizes = boxes.map((b) => b.w * b.h), sum = sizes.reduce((a, b) => a + b, 0);
  const blurry = boxes.filter((b, n) => photos[n].w && 25.4 * Math.min(photos[n].w / b.w, photos[n].h / b.h) < 150).length;
  return 1 - sum / (W * H) + crop + Math.max(0, 0.45 - Math.min(...sizes) * sizes.length / sum) + 0.5 * blurry / boxes.length;
}
/* All arrangements of these photos in a space of W by H, the best first. */
export function arrangements(photos, W, H) {
  const ratios = photos.map((p) => p.ratio), found = new Map();
  for (const groups of splits(photos.length)) {
    const flat = rows(ratios, W, H, groups), tall = rows(ratios.map((r) => 1 / r), H, W, groups);
    tall.boxes = tall.boxes.map((b) => ({ x: b.y, y: b.x, w: b.h, h: b.w }));
    for (const one of [flat, tall]) {
      if (one.boxes.some((b) => b.w < 10 || b.h < 10)) continue;
      const name = one.boxes.map((b) => [b.x, b.y, b.w, b.h].map(Math.round)).join();
      if (!found.has(name)) found.set(name, { boxes: one.boxes, price: price(one, photos, W, H) });
    }
  }
  return [...found.values()].sort((a, b) => a.price - b.price);
}
/* Divide photos, in order, over pages: good layouts, about as many on each page, and a new
   page after a pause. Returns one list of { photo, box } for each page that is used. */
export function divide(photos, pages, W, H) {
  const count = Math.min(pages, photos.length), n = Math.min(photos.length, count * MOST);
  if (!count) return [];
  const mean = n / count, low = Math.max(1, Math.floor(mean / 2)), high = Math.min(MOST, Math.ceil(mean * 2));
  const pause = photos.map((p, i) => {
    const hours = i && p.time && photos[i - 1].time ? (p.time - photos[i - 1].time) / HOUR : 0;
    return hours > 6 ? 0.5 : hours > 1.5 ? 0.2 : 0;
  });
  const known = new Map();
  const page = (from, size) => {
    const name = from * 10 + size;
    if (!known.has(name)) {
      const best = arrangements(photos.slice(from, from + size), W, H)[0];
      let cost = best ? best.price + 0.3 * ((size - mean) / mean) ** 2 : Infinity;
      for (let i = from + 1; i < from + size; i++) cost += pause[i];
      known.set(name, { boxes: best?.boxes, cost });
    }
    return known.get(name);
  };
  let costs = Array(n + 1).fill(Infinity);
  costs[0] = 0;
  const sizes = [];
  for (let p = 0; p < count; p++) {
    const next = Array(n + 1).fill(Infinity), chosen = [];
    for (let from = 0; from < n; from++) {
      if (costs[from] === Infinity) continue;
      for (let size = low; size <= high && from + size <= n; size++) {
        const cost = costs[from] + page(from, size).cost;
        if (cost < next[from + size]) { next[from + size] = cost; chosen[from + size] = size; }
      }
    }
    costs = next;
    sizes.push(chosen);
  }
  const result = [];
  for (let p = count - 1, to = n; p >= 0; p--) {
    const size = sizes[p][to];
    if (!size) return [];
    to -= size;
    result.unshift(page(to, size).boxes.map((box, i) => ({ photo: photos[to + i], box })));
  }
  return result;
}

/* Where to put a photo in its frame so that the faces stay in view. Faces are [x1, y1, x2, y2] as
   parts of the photo; `w` and `h` are the parts of it that the frame shows. It stays as close to the
   middle as it can. */
export function focus(faces, w, h) {
  const weights = faces.map(([a, b, c, d]) => (c - a) * (d - b));
  const along = (spans, seen) => {
    if (seen > 0.999) return 0.5;
    const last = 1 - seen, middle = last / 2;
    const score = (at) => spans.reduce((sum, [a, b], n) => {
      const part = (Math.min(b, at + seen) - Math.max(a, at)) / (b - a);
      return sum + weights[n] * (part > 0.999 ? 1 : 0.3 * Math.max(0, part));
    }, 0);
    let best = middle, most = score(middle);
    for (const [a, b] of spans) for (const wish of [a, b - seen, (a + b - seen) / 2]) {
      const at = Math.min(last, Math.max(0, wish)), now = score(at);
      if (now > most + 1e-9 || (now > most - 1e-9 && Math.abs(at - middle) < Math.abs(best - middle))) { best = at; most = now; }
    }
    return best / last;
  };
  // Some room around a face, and more above it for the hair.
  const room = (a, b, before, after) => [Math.max(0, a - (b - a) * before), Math.min(1, b + (b - a) * after)];
  return { fx: along(faces.map(([a, , c]) => room(a, c, 0.15, 0.15)), w), fy: along(faces.map(([, b, , d]) => room(b, d, 0.35, 0.1)), h) };
}

const days = (from, to) => (Date.parse(to) - Date.parse(from)) / (24 * HOUR);
/* Divide photos, in order, into chapters: a new one when most photos of a day are from another place,
   or after more than three days. Tries cities, then regions, then countries, until there are at most
   `most`. A photo is { day, city, state, country }. Returns null if there is nothing to divide. */
export function chapters(photos, most) {
  for (const level of ['city', 'state', 'country']) {
    let list = [];
    for (const photo of photos) {
      if (list.at(-1)?.to !== photo.day) list.push({ from: photo.day, to: photo.day, photos: [] });
      list.at(-1).photos.push(photo);
    }
    for (const c of list) {
      const counts = new Map();
      for (const p of c.photos) if (p[level]) counts.set(p[level], (counts.get(p[level]) || 0) + 1);
      c.name = [...counts].sort((a, b) => b[1] - a[1])[0]?.[0] || '';
    }
    const join = (test) => {
      const kept = [];
      for (const c of list) {
        const last = kept.at(-1);
        if (last && test(last, c)) kept[kept.length - 1] = { from: last.from || c.from, to: c.to, name: last.name || c.name, photos: [...last.photos, ...c.photos] };
        else kept.push(c);
      }
      list = kept;
    };
    const near = (a, b) => !(days(a.to, b.from) > 3);
    const same = (a, b) => near(a, b) && (a.name === b.name || !a.name || !b.name);
    join(same);
    join((a, b) => near(a, b) && Math.min(a.photos.length, b.photos.length) < 4); // a stop on the way
    join(same);
    if (list.length > 1 && list.length <= most) return list;
  }
  return null;
}
/* Divide pages over chapters by their number of photos, at least one and not more than can be filled. */
export function share(counts, pages) {
  const got = counts.map(() => 1);
  for (let left = pages - counts.length; left > 0; left--) {
    let to = -1;
    counts.forEach((n, i) => { if (got[i] < n && (to < 0 || n / got[i] > counts[to] / got[to])) to = i; });
    if (to < 0) break;
    got[to]++;
  }
  return got;
}

/* Each layout is a list of [x, y, w, h] as parts of the area inside the margin. */
const halves = (n, v) => Array.from({ length: n }, (_, k) => (v ? [0, k / n, 1, 1 / n] : [k / n, 0, 1 / n, 1]));
const grid = (c, r) => Array.from({ length: c * r }, (_, k) => [(k % c) / c, Math.floor(k / c) / r, 1 / c, 1 / r]);
export const LAYOUTS = {
  'Full page': { bleed: true, cells: [[0, 0, 1, 1]] },
  '1 photo': { cells: [[0, 0, 1, 1]] },
  '1 photo and caption': { cells: [[0, 0, 1, 0.85]], text: [0, 0.87, 1, 0.13] },
  '2 stacked': { cells: halves(2, true) },
  '2 side by side': { cells: halves(2) },
  '3: one large on top': { cells: [[0, 0, 1, 0.6], [0, 0.6, 0.5, 0.4], [0.5, 0.6, 0.5, 0.4]] },
  '3: one large at left': { cells: [[0, 0, 0.6, 1], [0.6, 0, 0.4, 0.5], [0.6, 0.5, 0.4, 0.5]] },
  '4 grid': { cells: grid(2, 2) },
  '6 grid': { cells: grid(2, 3) },
  '9 grid': { cells: grid(3, 3) },
};
/* Where the photos and the caption of a layout go in a space, in mm. */
export function cells(layout, space) {
  const margin = layout.bleed ? 0 : MARGIN, gap = layout.bleed ? 0 : GAP;
  const fit = ([x, y, w, h]) => ({
    x: round(space.x + margin + x * (space.w - 2 * margin) + (x > 0 ? gap / 2 : 0)),
    y: round(space.y + margin + y * (space.h - 2 * margin) + (y > 0 ? gap / 2 : 0)),
    w: round(w * (space.w - 2 * margin) - (x > 0 ? gap / 2 : 0) - (x + w < 0.999 ? gap / 2 : 0)),
    h: round(h * (space.h - 2 * margin) - (y > 0 ? gap / 2 : 0) - (y + h < 0.999 ? gap / 2 : 0)) });
  return { photos: layout.cells.map(fit), text: layout.text && fit(layout.text) };
}
