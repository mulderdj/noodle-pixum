/* Automatic layouts: arrangements that fit the shape of the photos. Sizes in mm.
   A photo is { ratio, w, h, time }: width / height, pixels if known, milliseconds if known. */
export const MARGIN = 12, GAP = 4;
const MOST = 9, HOUR = 3600e3;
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
