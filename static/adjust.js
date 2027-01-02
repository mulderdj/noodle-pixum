/* Photo adjustments as an SVG filter. adjust.py does the same sums for the print file: keep the two in step. */
export const SLIDERS = ['exposure', 'contrast', 'shadows', 'highlights', 'warmth', 'saturation', 'sharpness'];
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

export function combine(...parts) {
  parts = parts.filter(Boolean);
  const total = Object.fromEntries(SLIDERS.map((n) => [n, clamp(parts.reduce((t, p) => t + (p[n] || 0), 0), -100, 100)]));
  total.bw = parts.some((p) => p.bw);
  return Object.values(total).some(Boolean) ? total : null;
}
const lift = (x, amount) => x + amount * (amount > 0 ? 2 : 1) * x * (1 - x) ** 3;
function tone(x, a) {
  let light = x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
  const gain = 2 ** (a.exposure / 50);
  light = gain > 1 ? 1 - (1 - light) ** gain : light * gain;
  x = light <= 0.0031308 ? light * 12.92 : 1.055 * light ** (1 / 2.4) - 0.055;
  x = lift(x, a.shadows / 100);
  x = 1 - lift(1 - x, -a.highlights / 100);
  return x + a.contrast / 100 * x * (1 - x) * (2 * x - 1);
}
export function curves(a) {
  const levels = Array.from({ length: 256 }, (_, n) => clamp(tone(n / 255, a), 0, 1));
  const bend = 2 ** (0.35 * a.warmth / 100);
  return [levels.map((v) => v ** (1 / bend)), levels, levels.map((v) => v ** bend)];
}
export function matrix(a) {
  const keep = a.bw ? 0 : 1 + a.saturation / 100;
  return [0, 1, 2].map((row) => [0.213, 0.715, 0.072].map((g, col) => (1 - keep) * g + (row === col ? keep : 0)));
}

const made = new Map();
let store, count = 0;
const svg = (tag, props = {}, ...kids) => {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(props)) node.setAttribute(k, v);
  node.append(...kids);
  return node;
};
/* The CSS filter for an adjusted photo whose long side is `long` pixels on screen. */
export function filter(a, long) {
  if (!a) return '';
  const blur = a.sharpness > 0 && long > 300 ? Math.round(long / 16) / 100 : 0;
  const name = JSON.stringify([a, blur]);
  if (!made.has(name)) {
    if (!store) document.body.append(store = svg('svg', { width: 0, height: 0, 'aria-hidden': 'true', style: 'position:absolute' }));
    const id = `adjust-${count++}`, colours = a.bw || a.saturation;
    const light = (change) => svg('feComponentTransfer', {}, ...curves(change).map((v, n) => svg(`feFunc${'RGB'[n]}`, { type: 'table', tableValues: v.map((x) => x.toFixed(4)).join(' ') })));
    const node = svg('filter', { id, x: 0, y: 0, width: '100%', height: '100%', 'color-interpolation-filters': 'sRGB' }, light(colours ? { ...a, warmth: 0 } : a));
    if (colours) { // first the light: stronger colours could be too bright for highlights to save
      node.append(svg('feColorMatrix', { type: 'matrix', values: [...matrix(a).flatMap((row) => [...row, 0, 0]), 0, 0, 0, 1, 0].join(' ') }),
        light({ ...Object.fromEntries(SLIDERS.map((n) => [n, 0])), warmth: a.warmth }));
    }
    node.lastChild.setAttribute('result', 'toned');
    if (blur) {
      const much = Math.round(a.sharpness * 1.5) / 100;
      node.append(svg('feGaussianBlur', { stdDeviation: blur, result: 'blur' }),
        // A blur fades out at the edge of the photo, which would leave a bright rim. Not every browser has edgeMode.
        svg('feComposite', { in: 'blur', in2: 'toned', operator: 'over', result: 'blur' }),
        svg('feComposite', { in: 'toned', operator: 'arithmetic', k1: 0, k2: 1 + much, k3: -much, k4: 0, in2: 'blur' }));
    }
    store.append(node);
    made.set(name, id);
  }
  return `url(#${made.get(name)})`;
}
/* Dragging a slider makes many filters. This drops those that no picture on the page has. */
let enough = 200;
export function tidy() {
  if (made.size < enough) return;
  const used = new Set(Array.from(document.images, (n) => n.style.filter.match(/adjust-\d+/)?.[0]));
  for (const [name, id] of made) if (!used.has(id)) { made.delete(name); document.getElementById(id).remove(); }
  enough = made.size + 200;
}
