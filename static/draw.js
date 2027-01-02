/* Draws the pages of an album, for the editor (app.js) and the shared page (view.js). */
import { combine, filter } from './adjust.js';
import { bledBox, pageArea } from './geometry.js';

export const el = (tag, props = {}, ...kids) => {
  const node = document.createElement(tag);
  const { style, ...rest } = props;
  Object.assign(node, rest);
  Object.assign(node.style, style);
  node.append(...kids);
  return node;
};

/* The free fonts that stand in for these when an album is not for Pixum: a PDF holds its fonts.
   pdf_writer.py has the same list. */
export const PRINTED = {
  Arial: 'Liberation Sans', Calibri: 'Carlito', Cambria: 'Caladea', 'Comic Sans MS': 'Comic Relief', 'Courier New': 'Liberation Mono',
  Georgia: 'Gelasio', Tahoma: 'DejaVu Sans Condensed', 'Times New Roman': 'Liberation Serif', 'Trebuchet MS': 'Fira Sans', Verdana: 'DejaVu Sans' };

/* `album` and `page` return what is open now, `source` gives the address of a picture, and
   `resized` is called when a picture turns out to have another shape than was known. */
export function artist({ album, page = () => '0', source, resized }) {
  const sheetSize = (k = page()) => k === 'cover'
    ? { w: album().book.coverWidth, h: album().book.coverHeight }
    : { w: album().book.width * 2, h: album().book.height };
  /* The inside of the cover is not printed: no left half on the first spread, no right half on the last. */
  const hasSide = (k, side) => k === 'cover' || (side === 'left' ? k !== '0' : Number(k) + 1 <= album().book.pages);

  const area = (k, side) => pageArea(album().book, k, side);
  const order = () => ['cover', ...Object.keys(album().spreads).filter((k) => k !== 'cover').sort((a, b) => a - b)];
  function label(k) {
    if (k === 'cover') return 'Cover';
    const n = Number(k);
    return [n, n + 1].filter((p) => p >= 1 && p <= album().book.pages).join('–');
  }
  const artwork = (asset) => album().art.find((a) => a.id === asset);
  const info = (asset) => album().photos.find((p) => p.id === asset) || artwork(asset);
  /* A photo's own adjustment plus the whole book's, as a CSS filter. Artwork only has its own. */
  const tuned = (i, long) => filter(combine(i.adjust, artwork(i.asset) ? null : album().adjust), long);
  const shapes = new Map(); // of photos whose size Noodle does not know: a small picture only tells the shape
  const aspect = (asset) => { const p = info(asset); return p?.w && p?.h ? p.w / p.h : shapes.get(asset) || 1.5; };
  /* Trust the picture over missing or unrotated metadata. */
  function check(asset, { naturalWidth: w, naturalHeight: h }) {
    const p = info(asset), real = w / h;
    if (!p || !real || Math.abs(aspect(asset) / real - 1) < 0.02) return;
    if (p.w && p.h && Math.abs(p.h / p.w / real - 1) < 0.02) [p.w, p.h] = [p.h, p.w];
    else { p.w = p.h = null; shapes.set(asset, real); }
    resized();
  }
  /* Size of the full photo behind its frame, in mm. */
  const cover = (i) => { const a = aspect(i.asset), w = Math.max(i.w, i.h * a) * i.zoom; return { w, h: w / a }; };

  const bleed = (k) => {
    const print = album().print;
    if (print) return k === 'cover' && print.cover === 'apart' ? print.coverBleed : print.bleed;
    return k === 'cover' ? 10 : 3;
  };
  function bled(i, k = page()) {
    if (i.type === 'text' || i.r % 360 || i.radius) return i;
    return { ...i, ...bledBox(i, sheetSize(k), bleed(k)) };
  }
  /* A background image together with the box it fills. */
  const backdrop = (k, side) => ({ ...bled({ ...area(k, side), r: 0 }, k), ...album().spreads[k].background.images[side] });
  /* A picture of a photo. The large one shows the small one, which is often there already, until it has loaded. */
  const ready = new Set();
  function photo(asset, size, alt, style) {
    const src = source(asset, size), wait = size === 'preview' && !ready.has(src);
    return el('img', { loading: size === 'thumbnail' ? 'lazy' : 'eager', src, alt, draggable: false,
      style: { ...style, ...(wait && { background: `url("${source(asset, 'thumbnail')}") 0 0 / 100% 100%` }) },
      onload() { if (wait) { ready.add(src); this.style.background = ''; } check(asset, this); } });
  }
  function drawItem(item, s, size, k = page()) {
    const i = bled(item, k);
    const node = el('div', { className: 'item', style: {
      left: `${i.x * s}px`, top: `${i.y * s}px`, width: `${i.w * s}px`, height: `${i.h * s}px`, transform: `rotate(${i.r}deg)` } });
    node.dataset.id = i.id;
    if (i.type === 'text') {
      node.append(el('div', { className: 'text', textContent: i.text, style: {
        fontFamily: `${album().print ? '' : `"${i.font}", `}"${PRINTED[i.font] || 'Liberation Sans'}", sans-serif`, fontSize: `${i.size * 25.4 / 72 * s}px`, color: i.color, textAlign: i.align,
        fontWeight: i.bold ? 700 : 400, fontStyle: i.italic ? 'italic' : 'normal',
        justifyContent: { top: 'flex-start', middle: 'center', bottom: 'flex-end' }[i.valign] } }));
      return node;
    }
    const clip = el('div', { className: 'clip', style: { borderRadius: `${i.radius * s}px` } });
    node.style.borderRadius = clip.style.borderRadius;
    node.style.opacity = i.opacity;
    const shadows = [];
    if (i.borderWidth) shadows.push(`0 0 0 ${i.borderWidth * s}px ${i.borderColor}`);
    if (i.shadow) shadows.push(`${s}px ${s}px ${1.5 * s}px ${i.borderWidth * s}px #0005`);
    node.style.boxShadow = shadows.join(',');
    if (i.type === 'shape') clip.style.background = i.color;
    else if (!i.asset) { node.classList.add('empty'); if (size === 'preview') clip.textContent = 'Drop a photo here'; }
    else {
      const full = cover(i);
      clip.append(photo(i.asset, size, info(i.asset)?.name || '', {
        width: `${full.w * s}px`, height: `${full.h * s}px`, left: `${(i.w - full.w) * i.fx * s}px`, top: `${(i.h - full.h) * i.fy * s}px`, filter: tuned(i, Math.max(full.w, full.h) * s) }));
    }
    node.append(clip);
    return node;
  }
  function drawSheet(k, s, size) {
    const { w, h } = sheetSize(k), { background, items: list } = album().spreads[k];
    const sheet = el('div', { className: 'sheet', style: { width: `${w * s}px`, height: `${h * s}px` } });
    for (const side of k === 'cover' ? ['left'] : ['left', 'right']) {
      if (!background[side]) continue;
      const i = bled({ ...area(k, k === 'cover' ? 'both' : side), r: 0 }, k);
      sheet.append(el('div', { className: 'ground', style: { background: background[side], left: `${i.x * s}px`, top: `${i.y * s}px`, width: `${i.w * s}px`, height: `${i.h * s}px` } }));
    }
    for (const side of ['left', 'right', 'both']) {
      if (!background.images[side]) continue;
      const i = backdrop(k, side), full = cover(i);
      sheet.append(el('div', { className: 'ground', style: { left: `${i.x * s}px`, top: `${i.y * s}px`, width: `${i.w * s}px`, height: `${i.h * s}px`, opacity: i.opacity, overflow: 'hidden' } },
        photo(i.asset, size, '', {
          width: `${full.w * s}px`, height: `${full.h * s}px`, left: `${(i.w - full.w) * i.fx * s}px`, top: `${(i.h - full.h) * i.fy * s}px`, filter: tuned(i, Math.max(full.w, full.h) * s) })));
    }
    sheet.append(...list.map((i) => drawItem(i, s, size, k)));
    for (const side of ['left', 'right']) {
      if (!hasSide(k, side)) sheet.append(el('div', { className: 'dead', textContent: size === 'preview' ? 'Inside of the cover\n(not printed)' : '', style: { [side]: 0, width: '50%', whiteSpace: 'pre' } }));
    }
    return sheet;
  }
  /* A comment belongs to the items that were on its page, so it follows them when pages move. */
  const pageOf = (note) => order().find((k) => album().spreads[k].items.some((i) => note.near.includes(i.id))) ?? note.page;
  return { sheetSize, hasSide, area, order, label, artwork, info, aspect, cover, bleed, bled, backdrop, drawItem, drawSheet, pageOf };
}
