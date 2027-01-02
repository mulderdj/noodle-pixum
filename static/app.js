import { SLIDERS, combine, tidy } from './adjust.js';
import { PRINTED, artist, el } from './draw.js';
import { faceMetrics, foldOf, placeBar, textZones } from './geometry.js';
import { icon } from './icons.js';
import { LAYOUTS, MARGIN, arrangements, cells, chapters, divide, focus, share } from './layouts.js';

const $ = (id) => document.getElementById(id);
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const round = (v) => Math.round(v * 100) / 100;
const uid = () => Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, '0')).join('');
const clone = (v) => JSON.parse(JSON.stringify(v));

const me = uid();
let project, shops = {}, key = '0', selected = new Set(), cropping = null, clipboard = [];
const { sheetSize, hasSide, area, order, label, artwork, info, aspect, cover, bleed, bled, backdrop, drawItem, drawSheet, pageOf } = artist({
  album: () => project, page: () => key, source: (asset, size) => source(asset, size),
  resized: () => { learned(); draw(); },
});
let past = [], future = [], snapshot = '', dirty = false, saving = null, saveTimer, scale = 1;

async function api(path, options) {
  const reply = await fetch(`api/${path}`, options).catch(() => { throw new Error('No connection to the album app'); });
  if (!reply.ok) {
    const body = await reply.json().catch(() => ({}));
    const error = new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${reply.status})`);
    error.status = reply.status;
    throw error;
  }
  return reply.json();
}
let toastTimer;
function toast(text) {
  $('toast').textContent = text;
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 5000);
}
for (const n of document.querySelectorAll('[data-icon]')) n.prepend(icon(n.dataset.icon));
const guarded = (fn) => async (...args) => { try { await fn(...args); } catch (e) { toast(e.message); } };

/* ---------- Home ---------- */
const showHome = guarded(async () => {
  $('editor').hidden = true;
  $('home').hidden = false;
  const list = await api('projects');
  $('projects').replaceChildren(...list.map((p) => el('div', { className: 'project' },
    el('div', {}, el('strong', { textContent: p.name }), ...(p.product ? [el('small', { textContent: p.product }), el('br')] : []),
      el('small', { textContent: `${p.book.pages} pages, ${p.book.width} × ${p.book.height} mm, saved ${new Date(p.saved * 1000).toLocaleString()}` })),
    el('button', { textContent: 'Open', onclick: () => open(p.id) }),
    el('button', { textContent: 'Change product', onclick: () => changeProduct(p.id) }),
    el('button', { textContent: 'Versions', onclick: () => showVersions(p.id) }),
    el('button', { textContent: 'Delete', onclick: guarded(async () => {
      if (!confirm(`Move “${p.name}” to the trash? You can restore it for 30 days.`)) return;
      await api(`projects/${p.id}`, { method: 'DELETE' });
      showHome();
    }) }))));
  if (!list.length) $('projects').append(el('p', { textContent: 'No albums yet. Create one below.' }));
  const gone = await api('trash');
  $('trash').hidden = !gone.length;
  $('trash').firstElementChild.textContent = `Trash (${gone.length})`;
  $('trashed').replaceChildren(...gone.map((p) => el('div', { className: 'project' },
    el('div', {}, el('strong', { textContent: p.name }), el('small', { textContent: `Deleted ${new Date(p.deleted * 1000).toLocaleString()}, kept for 30 days` })),
    el('button', { textContent: 'Restore', onclick: guarded(async () => { await api(`trash/${p.id}/restore`, { method: 'POST' }); showHome(); }) }),
    el('button', { textContent: 'Delete for good', onclick: guarded(async () => {
      if (!confirm(`Delete “${p.name}” for good? This cannot be undone.`)) return;
      await api(`trash/${p.id}`, { method: 'DELETE' });
      showHome();
    }) }))));
});
const showVersions = guarded(async (id) => {
  const list = await api(`projects/${id}/versions`);
  $('versions').replaceChildren(...list.map((v) => el('div', { className: 'project' },
    el('div', {}, el('strong', { textContent: new Date(v.at * 1000).toLocaleString() }), el('small', { textContent: `${v.name}, ${v.items} item${v.items === 1 ? '' : 's'}` })),
    el('button', { textContent: 'Go back to this', onclick: guarded(async () => {
      await api(`projects/${id}/versions/${v.at}`, { method: 'POST' });
      $('history').close();
      await open(id);
    }) }))));
  if (!list.length) $('versions').append(el('p', { textContent: 'None yet. The first one is kept after you start working on the album.' }));
  if (!$('history').open) $('history').showModal();
});
$('history-close').onclick = () => $('history').close();
$('restore').onchange = guarded(async () => {
  const file = $('restore').files[0];
  $('restore').value = '';
  if (!file) return;
  toast('Restoring…');
  const { count } = await api('backup', { method: 'POST', body: file });
  await showHome();
  toast(`Restored ${count} album${count === 1 ? '' : 's'}`);
});
$('create').onsubmit = guarded(async (event) => {
  event.preventDefault();
  const form = event.target, button = form.querySelector('button');
  button.disabled = true;
  try {
    const made = await api(`projects?name=${encodeURIComponent(form.name.value)}`, { method: 'POST', body: form.file.files[0] });
    form.reset();
    await open(made.id);
  } finally { button.disabled = false; }
});
const open = guarded(async (id) => {
  const [found, settings] = await Promise.all([api(`projects/${id}`), api('settings')]);
  project = found; shops = settings.shops;
  key = '0'; selected.clear(); cropping = null; past = []; future = []; dirty = false;
  // Wait a moment for Noodle's latest versions, so that pictures are not loaded twice.
  await Promise.race([checkPhotos(), new Promise((done) => setTimeout(done, 1500))]);
  project.guides ||= { pages: { x: [], y: [] }, cover: { x: [], y: [] } };
  project.styles ||= clone(STYLES);
  notes = []; loadNotes();
  snapshot = state();
  aim();
  loadFonts();
  $('home').hidden = true;
  $('editor').hidden = false;
  $('title').value = project.name;
  $('product').textContent = project.product;
  $('product').title = `${project.product}: change product`;
  $('product').hidden = !project.product;
  $('status').textContent = 'Saved';
  drawAll();
});
$('back').onclick = guarded(async () => { await flush(); showHome(); });

/* ---------- State, undo, autosave ---------- */
const state = () => JSON.stringify({ name: project.name, photos: project.photos, spreads: project.spreads, adjust: project.adjust || null, guides: project.guides, styles: project.styles, print: project.print || null });
const spread = () => project.spreads[key];
const items = () => spread().items;
const chosen = () => items().filter((i) => selected.has(i.id));
const lastKey = () => String(Math.max(...Object.keys(project.spreads).filter((k) => k !== 'cover').map(Number)));
/* Sizes of photos that were looked up are no change to undo, and no reason to save. */
function learned() { snapshot = JSON.stringify({ ...JSON.parse(snapshot), photos: project.photos }); }
function commit() {
  const now = state();
  if (now !== snapshot) {
    past.push(snapshot);
    if (past.length > 200) past.shift();
    future.length = 0;
    snapshot = now;
    touch();
  }
  drawAll();
}
function touch() {
  dirty = true;
  $('status').textContent = 'Saving…';
  clearTimeout(saveTimer);
  saveTimer = setTimeout(autosave, 800);
}
let failing = false;
const autosave = () => flush().catch((e) => { if (!failing && e.status !== 409) toast(e.message); failing = true; });
window.addEventListener('online', () => { if (dirty) autosave(); });
function travel(from, to) {
  settle();
  if (!from.length) return;
  to.push(snapshot);
  snapshot = from.pop();
  Object.assign(project, JSON.parse(snapshot));
  $('title').value = project.name;
  selected.clear(); cropping = null;
  touch(); drawAll();
}
async function flush() {
  clearTimeout(saveTimer);
  while (saving || dirty) {
    if (saving) { await saving; continue; }
    dirty = false;
    saving = api(`projects/${project.id}`, {
      method: 'PUT', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ rev: project.rev, by: me, ...JSON.parse(state()) }),
    });
    try {
      project.rev = (await saving).rev;
      failing = false;
      if (!dirty) $('status').textContent = 'Saved';
    } catch (error) {
      dirty = true;
      $('status').textContent = 'Not saved';
      if (error.status === 409) { if (!$('conflict').open) $('conflict').showModal(); }
      else if (!error.status || error.status >= 500) {
        $('status').textContent = 'Not saved, trying again…';
        clearTimeout(saveTimer);
        saveTimer = setTimeout(autosave, 5000);
      }
      throw error;
    } finally { saving = null; }
  }
}
window.addEventListener('beforeunload', (e) => { if (dirty || saving) e.preventDefault(); });
$('keep-mine').onclick = guarded(async () => {
  const made = await api(`projects/${project.id}/copy`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ rev: project.rev, ...JSON.parse(state()) }) });
  $('conflict').close();
  await open(made.id);
  toast('This is the copy with your changes.');
});
$('take-theirs').onclick = () => { $('conflict').close(); open(project.id); };
$('conflict').addEventListener('cancel', (e) => e.preventDefault()); // one of the two has to be chosen
$('conflict').addEventListener('keydown', (e) => { if (e.key === 'Escape') e.preventDefault(); });
$('undo').onclick = () => travel(past, future);
$('redo').onclick = () => travel(future, past);
$('title').onchange = () => { project.name = $('title').value.trim() || project.name; $('title').value = project.name; commit(); };

/* ---------- Items ---------- */
const look = { borderWidth: 0, borderColor: '#ffffff', radius: 0, opacity: 1, shadow: false };
const makePhoto = (asset, box) => ({ id: uid(), type: 'photo', asset, fx: 0.5, fy: 0.5, zoom: 1, r: 0, ...look, ...box });
const makeText = (box) => ({ id: uid(), type: 'text', text: 'Your text', font: 'Arial', size: 18, color: '#000000', align: 'left', valign: 'top', bold: false, italic: false, r: 0, ...box });
const makeShape = (box) => ({ id: uid(), type: 'shape', color: '#c9d8d2', r: 0, ...look, ...box });
const source = (asset, size) => (artwork(asset) ? `api/projects/${project.id}/art/${asset}?size=${size}` : `api/image/${asset}?size=${size}&v=${versions.get(asset) || ''}`);
/* Changes made in Noodle give a photo a new version, and so a new address. */
const versions = new Map();
let lost = new Set(); // photos that are no longer in Noodle
const details = new Map(); // faces, place and description of each photo, as Noodle has them now
let checking = null, checked = 0;
const checkPhotos = (only) => (checking ||= readPhotos(only).finally(() => { checking = null; }));
async function readPhotos(only) {
  const mine = project;
  const list = mine.photos.filter((p) => !only || only.includes(p.id));
  if (!only) checked = Date.now();
  if (!list.length) return;
  try {
    const { facts, missing } = await api('photos/check', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(list.map((p) => p.id)) });
    let changed = false, resized = false;
    if (mine !== project) return;
    lost = new Set([...missing, ...[...lost].filter((id) => !facts[id])]);
    for (const p of mine.photos) {
      const now = facts[p.id];
      if (!now) continue;
      const { faces, city, state, country, description } = now, was = JSON.stringify(details.get(p.id));
      details.set(p.id, { faces, city, state, country, description });
      if (was !== JSON.stringify(details.get(p.id))) changed = true;
      if (versions.get(p.id) !== now.version) { versions.set(p.id, now.version); changed = true; }
      if (now.w && now.h && (now.w !== p.w || now.h !== p.h)) { p.w = now.w; p.h = now.h; resized = true; }
    }
    if ($('editor').hidden || !(changed || resized)) return;
    if (resized) learned();
    drawAll();
  } catch { /* Noodle is unreachable: keep showing what we have. */ }
}
/* Wait until the details of all photos are known, or cannot be had. */
async function knowPhotos() {
  for (let n = 0; n < 3 && project.photos.some((p) => !details.has(p.id) && !lost.has(p.id)); n++) { toast('Looking up the photos…'); await checkPhotos(); }
}

/* ---------- Faces ---------- */
const facesOf = (i) => (i.asset && details.get(i.asset)?.faces) || [];
/* The part of a sheet that stays when it is cut. The inside of the cover is not printed. */
function kept(k) {
  const { w, h } = sheetSize(k), x = hasSide(k, 'left') ? 0 : w / 2;
  return { x, y: 0, w: (hasSide(k, 'right') ? w : w / 2) - x, h };
}
function facesIn(i, k) {
  const f = bled(i, k);
  return faceMetrics(facesOf(i), f, cover(f), kept(k), foldOf(project.book, k));
}
/* A better place for a photo of which faces are cut off, if there is one. */
function better(i, k) {
  if (facesIn(i, k).every((f) => f.seen > 0.98)) return null;
  const f = bled(i, k), full = cover(f), stays = kept(k), to = {};
  const window = i.r % 360 ? f : { x: Math.max(f.x, stays.x), y: Math.max(f.y, stays.y), r: Math.min(f.x + f.w, stays.x + stays.w), b: Math.min(f.y + f.h, stays.y + stays.h) };
  const w = (window.r ?? f.x + f.w) - window.x, h = (window.b ?? f.y + f.h) - window.y;
  const wish = focus(facesOf(i), w / full.w, h / full.h); // for what is left after cutting; the frame itself is larger
  for (const [name, side, at, size] of [['fx', 'w', 'x', w], ['fy', 'h', 'y', h]]) {
    const play = full[side] - f[side];
    to[name] = play < 0.01 ? 0.5 : clamp((wish[name] * (full[side] - size) - (window[at] - f[at])) / play, 0, 1);
  }
  const total = (n) => facesIn(n, k).reduce((sum, x) => sum + x.seen, 0);
  return total({ ...i, ...to }) > total(i) + 0.02 ? to : null;
}
const keepFaces = (i, k = key) => Object.assign(i, better(i, k));
const onFold = (i, k) => facesIn(i, k).some((f) => f.fold);
const allPhotos = () => order().flatMap((k) => project.spreads[k].items.filter((i) => i.type === 'photo' && i.asset).map((i) => [i, k]));

/* ---------- Words from the photos ---------- */
const STYLE = { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' };
const dayOf = (asset) => (info(asset)?.taken || '').slice(0, 10);
function dates(from, to = from) {
  const [a, b] = [Date.parse(from), Date.parse(to)];
  return a && b ? new Intl.DateTimeFormat(undefined, STYLE).formatRange(a, b) : '';
}
function wordsFor(asset) {
  const d = details.get(asset), place = [d?.city || d?.state, d?.country].filter(Boolean).join(', '), date = dates(dayOf(asset));
  return Object.fromEntries(Object.entries({ Description: d?.description, Place: place, Date: date, 'Place and date': place && date && `${place}, ${date}` }).filter(([, v]) => v));
}
const styled = (id) => { const s = project.styles.find((n) => n.id === id) || STYLES.find((n) => n.id === id); return { ...lookOf(s), style: project.styles.includes(s) ? id : null }; };
/* Put a caption under a photo. Where there is no room, the photo gets a little lower. */
function caption(i, text) {
  const { w, h } = sheetSize(), [lo, hi] = foldOf(project.book, key), left = lo - i.x, right = i.x + i.w - hi;
  let from = Math.max(i.x, 5), to = Math.min(i.x + i.w, w - 5);
  if (left > 1 && right > 1) { if (left > right) to = Math.min(to, lo - 5); else from = Math.max(from, hi + 5); }
  const t = { ...makeText({ x: round(from), y: 0, w: round(to - from), h: 1 }), ...styled('caption'), text };
  const line = t.size * 25.4 / 72 * 1.2;
  for (let n = 1; n <= 4; n++) { t.h = round(line * n + 0.5); if (!overflows(t)) break; }
  const end = Math.min(i.y + i.h, h - 5), clear = (y) => y + t.h <= h - 5 && !items().some((o) => { const b = bounds(o); return o !== i && b.x < to && b.r > from && b.y < y + t.h && b.b > y; });
  t.y = round(i.y + i.h + 1);
  if (!clear(t.y)) {
    const height = round(end - t.h - 1 - i.y);
    if (height < 20) return false;
    i.h = height; t.y = round(i.y + height + 1);
    keepFaces(i);
  }
  items().push(t);
  return true;
}
function captionPanel(photos) {
  const words = photos.map((i) => wordsFor(i.asset)), kinds = ['Description', 'Place', 'Date', 'Place and date'].filter((n) => words.some((w) => w[n]));
  if (!kinds.length) return [];
  const select = el('select', { onchange: () => {
    let full = 0;
    photos.forEach((i, n) => { const text = words[n][select.value]; if (text && (i.r % 360 || !caption(i, text))) full++; });
    commit();
    if (full) toast(`No room for ${full} caption${full === 1 ? '' : 's'}: the photo is too low or turned`);
  } }, el('option', { value: '', textContent: 'Choose…' }), ...kinds.map((n) => el('option', { value: n, textContent: photos.length === 1 ? `${n}: ${words[0][n].slice(0, 40)}` : n })));
  return [el('label', {}, 'Add caption', select)];
}
document.addEventListener('visibilitychange', () => {
  if (document.hidden || !project || $('editor').hidden) return;
  // Maybe a photo on these pages was just edited in Noodle. Asking for the whole book takes longer.
  checkPhotos(Date.now() - checked > 5 * 60e3 ? undefined : [...items(), ...Object.values(spread().background.images)].map((i) => i.asset));
  loadNotes();
});
const dpi = (i) => { const p = info(i.asset); return p?.w ? 25.4 * Math.min(p.w / i.w, p.h / i.h) / i.zoom : null; };
function setBackdrop(i, side) {
  const { images } = spread().background;
  if (side === 'both') { delete images.left; delete images.right; } else delete images.both;
  images[side] = { asset: i.asset, fx: i.fx, fy: i.fy, zoom: 1, opacity: i.opacity, adjust: i.adjust };
  spread().items = items().filter((n) => n !== i);
  selected.clear(); cropping = null;
  commit();
}

/* ---------- Canvas ---------- */
let sheet, overlay, busy = false;
function draw() {
  tidy();
  const stage = $('stage'), { w, h } = sheetSize();
  const fit = Math.min((stage.clientWidth - 76) / w, (stage.clientHeight - 76) / h);
  scale = Math.max(0.5, fit) * Number($('zoom').value);
  sheet = drawSheet(key, scale, 'preview');
  const [lo, hi] = foldOf(project.book, key);
  sheet.append(el('div', { className: hi - lo > 0.5 ? 'spine' : 'fold', style: { left: `${lo * scale}px`, width: `${(hi - lo) * scale}px` } }));
  sheet.append(el('div', { className: 'trim', style: { boxShadow: `0 0 0 ${bleed(key) * scale}px var(--cut)` } }));
  const m = safe() * scale;
  for (const side of ['left', 'right']) {
    const space = area(key, side);
    if (hasSide(key, side)) sheet.append(el('div', { className: 'safe', style: {
      left: `${space.x * scale + m}px`, width: `${space.w * scale - 2 * m}px`, top: `${m}px`, bottom: `${m}px` } }));
  }
  overlay = el('div');
  sheet.append(overlay, ruler('x'), ruler('y'));
  sheet.onpointerdown = press;
  sheet.ondblclick = (e) => {
    const item = hit(e);
    if (item?.type === 'photo' && item.asset) crop(item);
    if (item?.type === 'text') $('panel').querySelector('textarea')?.select();
  };
  sheet.ondragover = (e) => { e.preventDefault(); mark(hit(e)); };
  sheet.ondragleave = () => mark();
  sheet.ondrop = (e) => {
    e.preventDefault();
    const asset = e.dataTransfer.getData('text/plain');
    if (info(asset)) placePhoto(asset, point(e), hit(e));
  };
  // Pointers select in press(); focus is for the keyboard.
  sheet.onmousedown = (e) => e.preventDefault();
  for (const n of sheet.querySelectorAll('.item')) reach(n, items().find((i) => i.id === n.dataset.id));
  const was = document.activeElement?.closest('#canvas .item')?.dataset.id, at = barFocus();
  $('canvas').replaceChildren(sheet);
  drawOverlay([], at);
  if (was) (sheet.querySelector(`[data-id="${was}"]`) || $('stage')).focus({ preventScroll: true });
}
/* Let the Tab key select an item. */
function reach(node, i) {
  node.tabIndex = 0;
  node.setAttribute('role', 'button');
  node.ariaLabel = i.type === 'text' ? `Text: ${i.text.slice(0, 60)}` : i.type === 'shape' ? 'Colour block' : i.asset ? `Photo ${info(i.asset)?.name || ''}` : 'Empty frame';
  node.onfocus = () => {
    if (selected.has(i.id)) return;
    selected = new Set([i.id]); cropping = null;
    drawOverlay(); drawPanel();
  };
  return node;
}
function mark(item) {
  for (const n of sheet.querySelectorAll('.item')) n.classList.toggle('drop', item?.type === 'photo' && n.dataset.id === item.id);
}
const guides = () => project.guides[key === 'cover' ? 'cover' : 'pages'];
/* Drag a guide, or a new one out of a ruler. Dropped outside the page it is gone. */
function pullGuide(e, axis, n = guides()[axis].length) {
  if (e.button) return;
  const list = guides()[axis], end = sheetSize()[axis === 'x' ? 'w' : 'h'], lines = snapLines(new Set(), false)[axis];
  track(e, (dx, dy, ev, p) => {
    const snapped = ev.altKey ? null : snapTo([p[axis]], lines);
    list[n] = snapped ? snapped.at : Math.round(p[axis] * 2) / 2;
    drawOverlay();
  }, (moved) => {
    if (!moved) return;
    if (!(list[n] >= 0 && list[n] <= end)) list.splice(n, 1);
    else if (list.length > 50) { list.pop(); toast('There is room for 50 guides'); }
    commit();
  });
}
function ruler(axis) {
  const size = sheetSize()[axis === 'x' ? 'w' : 'h'], turn = axis === 'x' ? '90deg' : '180deg';
  const node = el('div', { className: `ruler ${axis}`, title: 'Drag a guide from here onto the page', style: { backgroundImage: `repeating-linear-gradient(${turn}, currentColor 0 1px, transparent 1px ${10 * scale}px)` } });
  const step = scale < 1.2 ? 100 : 50;
  for (let at = step; at < size; at += step) node.append(el('span', { textContent: at, style: { [axis === 'x' ? 'left' : 'top']: `${at * scale}px` } }));
  // The top ruler gives lines that lie flat, the left one gives upright lines.
  node.onpointerdown = (e) => pullGuide(e, axis === 'x' ? 'y' : 'x');
  return node;
}
/* The small toolbar beside what is selected. */
function barTools(list) {
  const [i] = list, end = [tool('duplicate', 'Duplicate', () => paste(list), 'Ctrl+D'), tool('delete', 'Delete', remove, 'Del')], gap = () => el('span', { className: 'gap' });
  if (list.length > 1) return [...alignTools(list).flat(), gap(), ...end];
  if (cropping === i.id) return [tool('done', 'Done moving', uncrop, 'Esc')];
  if (i.type === 'text') return [...lookTools(i), gap(), ...end];
  return [...(i.asset ? [tool('crop', 'Move in the frame', () => crop(i)), tool('whole', 'Show whole photo', () => showWhole(i)), gap()] : []),
    tool('forward', 'Bring forward', () => restack('up')), tool('backward', 'Send backward', () => restack('down')), gap(), ...end];
}
const barFocus = () => (document.activeElement?.closest('#canvas .bar') ? document.activeElement.ariaLabel : null);
function drawBar(focus) {
  const list = chosen();
  if (!list.length || busy) { if (focus) $('stage').focus({ preventScroll: true }); return; }
  const bar = el('div', { className: 'bar', role: 'toolbar', ariaLabel: 'Selection' }, ...barTools(list));
  // Not for the page below it.
  bar.onpointerdown = bar.ondblclick = (e) => e.stopPropagation();
  overlay.append(bar);
  moveBar();
  const all = [...bar.querySelectorAll('button')];
  if (focus) (all.find((n) => n.ariaLabel === focus) || all[0]).focus({ preventScroll: true });
}
function moveBar() {
  const bar = overlay?.querySelector('.bar'), list = chosen();
  if (!bar || !list.length) return;
  const stage = $('stage'), s = stage.getBoundingClientRect(), p = sheet.getBoundingClientRect(), b = union(list);
  const view = { x: s.left - p.left, y: s.top - p.top, r: s.left - p.left + stage.clientWidth, b: s.top - p.top + stage.clientHeight };
  const box = { x: b.x * scale, y: b.y * scale, r: b.r * scale, b: b.b * scale };
  bar.style.visibility = box.r < view.x || box.x > view.r || box.b < view.y || box.y > view.b ? 'hidden' : '';
  bar.style.maxWidth = `${stage.clientWidth - 8}px`;
  if (list.length === 1 && list[0].r) box.b += 28; // the handle that turns it can be below
  const { x, y } = placeBar(box, { w: bar.offsetWidth, h: bar.offsetHeight }, view);
  Object.assign(bar.style, { left: `${x}px`, top: `${y}px` });
}
$('stage').addEventListener('scroll', moveBar);
function drawOverlay(snaps = [], focus = barFocus()) {
  overlay.replaceChildren();
  for (const axis of ['x', 'y']) guides()[axis].forEach((at, n) => {
    const line = el('div', { className: `own ${axis}`, title: 'Drag to move, or off the page to remove', style: { [axis === 'x' ? 'left' : 'top']: `${at * scale}px` } }, el('span', { textContent: `${round(at)} mm` }));
    line.onpointerdown = (e) => pullGuide(e, axis, n);
    overlay.append(line);
  });
  for (const i of chosen()) {
    const box = el('div', { className: `box${cropping === i.id ? ' crop' : ''}`, style: {
      left: `${i.x * scale}px`, top: `${i.y * scale}px`, width: `${i.w * scale}px`, height: `${i.h * scale}px`, transform: `rotate(${i.r}deg)` } });
    if (selected.size === 1 && cropping !== i.id) {
      for (const [dx, dy] of [[-1, -1], [0, -1], [1, -1], [1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0]]) {
        const grip = el('div', { className: 'grip', style: { left: `${(dx + 1) * 50}%`, top: `${(dy + 1) * 50}%`, cursor: dx * dy > 0 ? 'nwse-resize' : dx * dy < 0 ? 'nesw-resize' : dx ? 'ew-resize' : 'ns-resize' } });
        grip.onpointerdown = (e) => resize(e, i, dx, dy);
        box.append(grip);
      }
      const turn = el('div', { className: 'grip turn', title: 'Rotate', style: { left: '50%', top: '-26px' } });
      turn.onpointerdown = (e) => rotate(e, i);
      box.append(turn);
    }
    overlay.append(box);
  }
  for (const g of snaps) {
    overlay.append(el('div', { className: 'guide', style: g.axis === 'x'
      ? { left: `${g.at * scale}px`, top: 0, width: '1px', height: '100%' }
      : { top: `${g.at * scale}px`, left: 0, height: '1px', width: '100%' } }));
  }
  drawBar(focus);
}
function refresh(list, snaps) {
  for (const i of list) sheet.querySelector(`[data-id="${i.id}"]`)?.replaceWith(reach(drawItem(i, scale, 'preview'), i));
  drawOverlay(snaps);
}
const point = (e) => { const r = sheet.getBoundingClientRect(); return { x: (e.clientX - r.left) / scale, y: (e.clientY - r.top) / scale }; };
const turned = (x, y, deg) => { const a = deg * Math.PI / 180; return { x: x * Math.cos(a) - y * Math.sin(a), y: x * Math.sin(a) + y * Math.cos(a) }; };
function hit(e) {
  const p = point(e);
  return items().findLast((i) => {
    const q = turned(p.x - i.x - i.w / 2, p.y - i.y - i.h / 2, -i.r);
    return Math.abs(q.x) <= i.w / 2 && Math.abs(q.y) <= i.h / 2;
  });
}
/* Follow one pointer until it is released. `done` tells whether anything moved. */
function track(event, move, done) {
  event.preventDefault(); event.stopPropagation();
  $('stage').focus({ preventScroll: true });
  const from = point(event), id = event.pointerId;
  // The sheet stays while the items on it are drawn again.
  try { sheet.setPointerCapture(id); } catch { /* This pointer is gone already. */ }
  let moved = false;
  const onMove = (e) => {
    if (e.pointerId !== id) return;
    const p = point(e);
    if (!moved && Math.hypot(p.x - from.x, p.y - from.y) * scale < 3) return;
    moved = busy = true;
    move(p.x - from.x, p.y - from.y, e, p);
  };
  const onEnd = (e) => {
    if (e.pointerId !== id) return;
    for (const [n, f] of [['pointermove', onMove], ['pointerup', onEnd], ['pointercancel', onEnd]]) window.removeEventListener(n, f);
    busy = false;
    done(moved);
    if (moved) drawOverlay();
  };
  for (const [n, f] of [['pointermove', onMove], ['pointerup', onEnd], ['pointercancel', onEnd]]) window.addEventListener(n, f);
}
function bounds(i) {
  const a = i.r * Math.PI / 180, c = Math.abs(Math.cos(a)), s = Math.abs(Math.sin(a));
  const w = i.w * c + i.h * s, h = i.w * s + i.h * c, x = i.x + (i.w - w) / 2, y = i.y + (i.h - h) / 2;
  return { x, y, r: x + w, b: y + h };
}
function union(list) {
  const all = list.map(bounds);
  return { x: Math.min(...all.map((b) => b.x)), y: Math.min(...all.map((b) => b.y)), r: Math.max(...all.map((b) => b.r)), b: Math.max(...all.map((b) => b.b)) };
}
function snapLines(except, own = true) {
  const { w, h } = sheetSize(), [lo, hi] = foldOf(project.book, key);
  const x = [0, 5, lo / 2, lo - 5, lo, w / 2, hi, hi + 5, (hi + w) / 2, w - 5, w], y = [0, 5, h / 2, h - 5, h];
  if (own) { x.push(...guides().x); y.push(...guides().y); }
  for (const i of items()) {
    if (except.has(i.id)) continue;
    const b = bounds(i);
    x.push(b.x, (b.x + b.r) / 2, b.r); y.push(b.y, (b.y + b.b) / 2, b.b);
  }
  return { x, y };
}
function snapTo(values, lines) {
  let best = null;
  if (!$('snap').checked) return null;
  for (const v of values) for (const at of lines) {
    const by = at - v;
    if (Math.abs(by) * scale < 6 && (!best || Math.abs(by) < Math.abs(best.by))) best = { by, at };
  }
  return best;
}
function press(e) {
  if (e.button) return;
  const item = hit(e);
  if (cropping) {
    if (item?.id === cropping) return pan(e, item);
    cropping = null;
  }
  if (!item) return lasso(e);
  const extend = e.shiftKey || e.ctrlKey || e.metaKey, was = selected.has(item.id);
  if (extend) was ? selected.delete(item.id) : selected.add(item.id);
  else if (!was) selected = new Set([item.id]);
  drawOverlay(); drawPanel();
  if (!selected.has(item.id)) return;
  const list = chosen(), start = clone(list), box = union(list), lines = snapLines(selected);
  track(e, (dx, dy, ev) => {
    if (ev.shiftKey) Math.abs(dx) > Math.abs(dy) ? dy = 0 : dx = 0;
    const sx = ev.altKey ? null : snapTo([box.x + dx, (box.x + box.r) / 2 + dx, box.r + dx], lines.x);
    const sy = ev.altKey ? null : snapTo([box.y + dy, (box.y + box.b) / 2 + dy, box.b + dy], lines.y);
    list.forEach((i, n) => { i.x = round(start[n].x + dx + (sx?.by || 0)); i.y = round(start[n].y + dy + (sy?.by || 0)); });
    refresh(list, [sx && { axis: 'x', at: sx.at }, sy && { axis: 'y', at: sy.at }].filter(Boolean));
  }, (moved) => {
    if (moved) return commit();
    if (!extend && selected.size > 1) { selected = new Set([item.id]); drawOverlay(); drawPanel(); }
  });
}
function lasso(e) {
  const from = point(e), frame = el('div', { className: 'lasso' });
  if (!e.shiftKey) selected.clear();
  const keep = new Set(selected);
  drawOverlay(); drawPanel();
  track(e, (dx, dy) => {
    const x = Math.min(from.x, from.x + dx), y = Math.min(from.y, from.y + dy), r = x + Math.abs(dx), b = y + Math.abs(dy);
    selected = new Set(keep);
    for (const i of items()) { const q = bounds(i); if (q.x < r && q.r > x && q.y < b && q.b > y) selected.add(i.id); }
    drawOverlay();
    Object.assign(frame.style, { left: `${x * scale}px`, top: `${y * scale}px`, width: `${(r - x) * scale}px`, height: `${(b - y) * scale}px` });
    overlay.append(frame);
  }, () => { drawOverlay(); drawPanel(); });
}
function resize(e, i, dx, dy) {
  const start = clone(i), lines = snapLines(selected), ratio = start.w / start.h;
  const locked = i.type === 'photo' && i.asset && dx && dy;
  track(e, (mx, my, ev) => {
    let guides = [];
    if (!i.r && !ev.altKey) {
      const sx = dx && snapTo([(dx > 0 ? start.x + start.w : start.x) + mx], lines.x);
      const sy = dy && snapTo([(dy > 0 ? start.y + start.h : start.y) + my], lines.y);
      if (sx) { mx += sx.by; guides.push({ axis: 'x', at: sx.at }); }
      if (sy && !(locked !== ev.shiftKey && sx)) { my += sy.by; guides.push({ axis: 'y', at: sy.at }); }
    }
    const q = turned(mx, my, -start.r);
    let w = Math.max(3, start.w + q.x * dx), h = Math.max(3, start.h + q.y * dy);
    if (dx && dy && locked !== ev.shiftKey) { // corners keep a photo's shape; Shift does the opposite
      if (w / start.w > h / start.h) h = w / ratio; else w = h * ratio;
      guides = [];
    }
    const shift = turned((w - start.w) * dx / 2, (h - start.h) * dy / 2, start.r);
    i.w = round(w); i.h = round(h);
    i.x = round(start.x + start.w / 2 + shift.x - w / 2);
    i.y = round(start.y + start.h / 2 + shift.y - h / 2);
    refresh([i], guides);
  }, (moved) => moved && commit());
}
function rotate(e, i) {
  const cx = i.x + i.w / 2, cy = i.y + i.h / 2;
  track(e, (_x, _y, ev, p) => {
    let a = Math.atan2(p.y - cy, p.x - cx) * 180 / Math.PI + 90;
    if (ev.shiftKey) a = Math.round(a / 15) * 15;
    else if (Math.abs(a / 90 - Math.round(a / 90)) < 0.025) a = Math.round(a / 90) * 90;
    i.r = round(((a % 360) + 360) % 360);
    refresh([i]);
  }, (moved) => moved && commit());
}
function pan(e, i) {
  const start = clone(i), frame = bled(i), full = cover(frame);
  track(e, (dx, dy) => {
    const q = turned(dx, dy, -i.r), sx = frame.w - full.w, sy = frame.h - full.h;
    if (sx < -0.01) i.fx = clamp(start.fx + q.x / sx, 0, 1);
    if (sy < -0.01) i.fy = clamp(start.fy + q.y / sy, 0, 1);
    refresh([i]);
  }, (moved) => moved && commit());
}
function crop(i) {
  cropping = i.id; selected = new Set([i.id]);
  draw(); drawPanel();
  toast('Drag to move the photo in its frame, scroll to zoom. Press Esc when done.');
}
function uncrop() { settle(); cropping = null; drawOverlay(); drawPanel(); }
function showWhole(i) { const h = round(i.w / aspect(i.asset)); i.y = round(i.y + (i.h - h) / 2); i.h = h; i.zoom = 1; commit(); }
let wheelTimer = 0;
/* Zooming with the wheel is one change, made when the wheel stops or something else happens. */
function settle() {
  if (!wheelTimer) return;
  clearTimeout(wheelTimer); wheelTimer = 0;
  commit();
}
$('stage').addEventListener('wheel', (e) => {
  const i = cropping && items().find((n) => n.id === cropping);
  if (!i) return;
  e.preventDefault();
  i.zoom = round(clamp(i.zoom * Math.exp(-e.deltaY / 800), 1, 10));
  refresh([i]);
  clearTimeout(wheelTimer);
  wheelTimer = setTimeout(settle, 300);
}, { passive: false });

/* ---------- Adding ---------- */
const freeSide = () => (hasSide(key, 'left') && key !== 'cover' ? 'left' : 'right');
function centre(w, h) {
  const space = area(key, freeSide());
  return { x: round(space.x + (space.w - w) / 2), y: round((space.h - h) / 2), w: round(w), h: round(h) };
}
function add(item) { items().push(item); selected = new Set([item.id]); cropping = null; commit(); }
function placePhoto(asset, at, target) {
  if (target?.type === 'photo') {
    Object.assign(target, { asset, fx: 0.5, fy: 0.5, zoom: 1, adjust: null });
    keepFaces(target);
    selected = new Set([target.id]);
    return commit();
  }
  const a = aspect(asset), side = Math.min(sheetSize().w / 4, sheetSize().h / 2);
  const w = a > 1 ? side : side * a, h = w / a;
  add(makePhoto(asset, at ? { x: round(at.x - w / 2), y: round(at.y - h / 2), w: round(w), h: round(h) } : centre(w, h)));
}
$('add-text').onclick = () => { add(makeText(centre(100, 25))); $('panel').querySelector('textarea').select(); };
$('add-shape').onclick = () => add(makeShape(centre(60, 60)));
$('add-frame').onclick = () => add(makePhoto(null, centre(90, 60)));

function useLayout(name) {
  const layout = LAYOUTS[name], space = chosenSpace();
  if (!space) return;
  const { photos, text } = cells(layout, space);
  const here = photosIn(space);
  if (here.filter((i) => i.asset).length > photos.length) return toast('There are more photos here than this layout holds. Remove some first.');
  here.sort((a, b) => !a.asset - !b.asset);
  here.splice(photos.length).forEach((i) => items().splice(items().indexOf(i), 1));
  photos.forEach((box, n) => (here[n] ? keepFaces(Object.assign(here[n], box, { r: 0 })) : items().push(makePhoto(null, box))));
  if (text) items().push({ ...makeText(text), text: 'Caption', align: 'center' });
  selected.clear(); cropping = null;
  commit();
}
const count = (n) => `${n} photo${n === 1 ? '' : 's'}`;
/* The layouts as small pictures of the page they are for. */
function drawLayouts(space) {
  const have = photosIn(space).filter((i) => i.asset).length, s = 72 / Math.max(space.w, space.h);
  const close = () => $('layout-menu').hidePopover();
  const picture = ([name, layout]) => {
    const { photos, text } = cells(layout, { ...space, x: 0, y: 0 }), few = photos.length < have;
    const part = (b, className) => el('i', { className, style: { left: `${b.x * s}px`, top: `${b.y * s}px`, width: `${b.w * s}px`, height: `${b.h * s}px` } });
    return el('button', { ariaDisabled: String(few), title: few ? `Holds ${count(photos.length)}; this page has ${have}` : '', onclick: () => { close(); useLayout(name); } },
      el('span', { className: 'mini', style: { width: `${space.w * s}px`, height: `${space.h * s}px` } }, ...photos.map((b) => part(b, 'photo')), ...(text ? [part(text, 'text')] : [])), name);
  };
  $('layout-menu').replaceChildren(el('div', {}, ...Object.entries(LAYOUTS).map(picture)), button('My layouts…', () => { close(); showLayouts(); }));
}
$('layout-menu').addEventListener('beforetoggle', (e) => {
  if (e.newState !== 'open') return;
  const space = chosenSpace();
  if (!space) return e.preventDefault();
  drawLayouts(space);
  // Under its button, but inside the window.
  const at = $('layouts-open').getBoundingClientRect(), width = Math.min(460, innerWidth - 16), top = Math.max(8, Math.min(at.bottom + 6, innerHeight - 380));
  Object.assign($('layout-menu').style, { width: `${width}px`, left: `${clamp(at.left, 8, innerWidth - width - 8)}px`, top: `${top}px`, maxHeight: `${innerHeight - top - 8}px` });
});
const roomIn = (space) => ({ x: space.x + MARGIN, y: space.y + MARGIN, w: space.w - 2 * MARGIN, h: space.h - 2 * MARGIN });
const within = (i, space) => i.x + i.w / 2 >= space.x && i.x + i.w / 2 < space.x + space.w;
const photosIn = (space) => items().filter((i) => i.type === 'photo' && within(i, space));
const shape = (asset) => { const p = info(asset); return { id: asset, ratio: aspect(asset), w: p?.w, h: p?.h, time: Date.parse(p?.taken) || 0, taken: p?.taken || '' }; };
const moved = (box, room) => ({ x: round(room.x + box.x), y: round(room.y + box.y), w: round(box.w), h: round(box.h) });
/* The space the toolbar points at, or nothing if that is not printed. */
function chosenSpace() {
  const side = $('side').value;
  if (side === 'both' ? hasSide(key, 'left') && hasSide(key, 'right') : hasSide(key, side)) return area(key, side);
  toast('That side is the inside of the cover and is not printed');
}
let tried = { what: '', n: 0 };
$('suggest').onclick = () => {
  const space = chosenSpace();
  if (!space) return;
  const here = items().filter((i) => i.type === 'photo' && within(i, space) && !artwork(i.asset)), full = here.filter((i) => i.asset);
  if (!full.length) return toast('Put some photos on this page first');
  if (full.length > 12) return toast('This works for up to 12 photos');
  const order = full.map((i) => ({ i, ...shape(i.asset) })).sort((a, b) => a.taken.localeCompare(b.taken) || (a.i.id < b.i.id ? -1 : 1));
  const room = roomIn(space), all = arrangements(order, room.w, room.h);
  for (const a of all) a.price += 0.5 * a.boxes.filter((box, n) => onFold(keepFaces({ ...order[n].i, ...moved(box, room), r: 0 }), key)).length;
  all.sort((a, b) => a.price - b.price);
  if (!all.length) return toast('These photos do not fit on this page');
  const good = all.filter((a) => a.price < all[0].price + 0.5).slice(0, 12);
  const what = [project.id, key, $('side').value, ...order.map((o) => o.i.id)].join();
  tried = { what, n: tried.what === what ? (tried.n + 1) % good.length : 0 };
  good[tried.n].boxes.forEach((box, n) => keepFaces(Object.assign(order[n].i, moved(box, room), { r: 0 })));
  spread().items = items().filter((i) => i.asset || !here.includes(i));
  selected.clear(); cropping = null;
  commit();
  toast(good.length > 1 ? `Layout ${tried.n + 1} of ${good.length}. Click again for the next one.` : 'This is the only good layout for these photos');
};
$('autofill').onclick = guarded(async () => {
  const mine = project;
  await knowPhotos();
  if (mine !== project || $('editor').hidden) return; // another album was opened meanwhile
  const used = usage(), queue = project.photos.filter((p) => !used.get(p.id)).sort((a, b) => a.taken.localeCompare(b.taken));
  const pages = [];
  for (let k = 0; k <= Number(lastKey()); k += 2) for (const side of ['left', 'right']) {
    const space = area(String(k), side), { items: list } = project.spreads[k];
    if (hasSide(String(k), side) && !list.some((i) => { const b = bounds(i); return b.x < space.x + space.w - 0.5 && b.r > space.x + 0.5; })) pages.push([String(k), roomIn(space)]);
  }
  if (!queue.length || !pages.length) return toast(queue.length ? 'There are no empty pages left' : 'Add photos from Noodle first; every photo here is already used');
  const all = chapters(queue.map((p) => ({ ...shape(p.id), ...details.get(p.id), id: p.id, day: dayOf(p.id) })), Math.floor(pages.length / 3));
  if (!all) return fillPages(queue, pages);
  $('chapters').replaceChildren(...all.map((c) => el('li', {}, el('strong', { textContent: c.name || dates(c.from, c.to) }), ` ${[c.name && dates(c.from, c.to), `${c.photos.length} photo${c.photos.length === 1 ? '' : 's'}`].filter(Boolean).join(', ')}`)));
  $('fill-chapters').onclick = () => { $('filling').close(); fillPages(queue, pages, all); };
  $('fill-plain').onclick = () => { $('filling').close(); fillPages(queue, pages); };
  $('filling').showModal();
});
$('fill-cancel').onclick = () => $('filling').close();
function fillPages(queue, pages, all) {
  const { w, h } = pages[0][1], plan = [];
  if (all) {
    const got = share(all.map((c) => c.photos.length), pages.length - all.length);
    all.forEach((c, n) => plan.push(c, ...divide(c.photos, got[n], w, h)));
  } else plan.push(...divide(queue.map((p) => shape(p.id)), pages.length, w, h));
  plan.forEach((list, n) => {
    const [k, room] = pages[n], to = project.spreads[k].items;
    if (Array.isArray(list)) return list.forEach(({ photo, box }) => to.push(keepFaces(makePhoto(photo.id, moved(box, room)), k)));
    const when = dates(list.from, list.to), title = { ...makeText({ ...room, y: round(room.y + room.h * 0.3) }), ...styled('title'), align: 'center', valign: 'bottom', text: list.name || when };
    const line = title.size * 25.4 / 72 * 1.2;
    for (let n = 1; n <= 4; n++) { title.h = round(line * n + 1); if (!overflows(title)) break; }
    to.push(title);
    if (list.name && when) to.push({ ...makeText({ ...room, y: round(title.y + title.h + 4), h: 12 }), ...styled('text'), align: 'center', text: when });
  });
  commit();
  const placed = plan.filter(Array.isArray).flat().length, left = queue.length - placed;
  toast(left ? `Placed ${placed} photos; ${left} did not fit` : `Placed ${placed} photos. Change anything you like, or undo.`);
}

/* ---------- Saved layouts ---------- */
const showLayouts = guarded(async () => {
  const list = await api('layouts');
  $('saved').replaceChildren(...list.map((l) => {
    const s = 64 / Math.max(l.w, l.h);
    return el('div', { className: 'project' },
      el('div', { className: 'mini', style: { width: `${l.w * s}px`, height: `${l.h * s}px` } }, ...l.items.map((i) => el('i', { className: i.type, style: {
        left: `${i.x * s}px`, top: `${i.y * s}px`, width: `${i.w * s}px`, height: `${i.h * s}px`, transform: `rotate(${i.r}deg)`, ...(i.type === 'shape' && { background: i.color }) } }))),
      el('div', {}, el('strong', { textContent: l.name }), el('small', { textContent: ((n) => `${n} photo${n === 1 ? '' : 's'}`)(l.items.filter((i) => i.type === 'photo').length) })),
      button('Use', () => applyLayout(l)),
      button('Delete', guarded(async () => {
        if (!confirm(`Delete the layout “${l.name}”? Pages that use it stay as they are.`)) return;
        await api(`layouts/${l.id}`, { method: 'DELETE' });
        showLayouts();
      })));
  }));
  if (!list.length) $('saved').append(el('p', { textContent: 'None yet.' }));
  if (!$('layouts').open) $('layouts').showModal();
});
$('layouts-close').onclick = () => $('layouts').close();
$('keep-layout').onsubmit = guarded(async (e) => {
  e.preventDefault();
  const space = chosenSpace();
  if (!space) return;
  const list = items().filter((i) => within(i, space)).map(({ asset, adjust, style, ...i }) => ({
    ...i, x: round(i.x - space.x), y: round(i.y - space.y), ...(i.type === 'photo' && { fx: 0.5, fy: 0.5, zoom: 1 }), ...(i.type === 'text' && { text: 'Your text' }) }));
  if (!list.length) return toast('This page is empty');
  await api('layouts', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ name: $('layout-name').value.trim(), w: space.w, h: space.h, items: list }) });
  $('layout-name').value = '';
  showLayouts();
});
/* The photos and texts on the page move into the layout; its own frames fill what is left. */
function applyLayout(layout) {
  const space = chosenSpace();
  if (!space) return;
  const here = items().filter((i) => within(i, space)), sx = space.w / layout.w, sy = space.h / layout.h;
  const photos = here.filter((i) => i.type === 'photo' && i.asset), texts = here.filter((i) => i.type === 'text');
  const frames = layout.items.filter((i) => i.type === 'photo').length;
  if (photos.length > frames) return toast('There are more photos here than this layout holds. Remove some first.');
  const made = layout.items.map((i) => {
    const box = { ...i, x: round(space.x + i.x * sx), y: round(space.y + i.y * sy), w: round(i.w * sx), h: round(i.h * sy) };
    const old = i.type === 'photo' ? photos.shift() : i.type === 'text' ? texts.shift() : null;
    if (i.type === 'text') box.size = clamp(Math.round(i.size * Math.min(sx, sy)), 4, 400);
    if (!old) return { ...box, id: uid() };
    return { ...box, id: old.id, ...(i.type === 'photo' ? { asset: old.asset, adjust: old.adjust, fx: old.fx, fy: old.fy, zoom: old.zoom } : { text: old.text }) };
  });
  const gone = new Set(here.filter((i) => (i.type === 'photo' && !i.asset) || made.some((m) => m.id === i.id)));
  for (const i of made) if (i.type === 'photo') keepFaces(i);
  spread().items = [...items().filter((i) => !gone.has(i)), ...made];
  selected.clear(); cropping = null;
  $('layouts').close();
  commit();
}

/* ---------- Sharing and comments ---------- */
let notes = [], secret = null;
const loadNotes = guarded(async () => {
  const mine = project, found = await api(`projects/${mine.id}/share`);
  if (mine !== project) return;
  const changed = JSON.stringify(notes) !== JSON.stringify(found.comments);
  secret = found.secret; notes = found.comments;
  if (changed && !$('editor').hidden) { drawStrip(); if (!selected.size) drawPanel(); }
  if ($('sharing').open) drawSharing();
});
const noteNode = (n, where) => el('div', { className: `note${n.done ? ' done' : ''}` },
  el('strong', { textContent: n.name || 'Someone' }), el('small', { textContent: ` ${new Date(n.at * 1000).toLocaleString()}` }),
  el('p', { textContent: n.text }),
  row(...(where ? [button(where, () => { $('sharing').close(); show(pageOf(n)); })] : []),
    button(n.done ? 'Not done' : 'Done', guarded(async () => { await api(`projects/${project.id}/comments/${n.id}?done=${!n.done}`, { method: 'POST' }); await loadNotes(); })),
    button('Delete', guarded(async () => {
      if (!confirm('Delete this comment?')) return;
      await api(`projects/${project.id}/comments/${n.id}`, { method: 'DELETE' });
      await loadNotes();
    }))));
function drawSharing() {
  $('link-on').hidden = !secret;
  $('link-off').hidden = !!secret;
  $('link').value = secret ? new URL(`share/${project.id}/${secret}/`, document.baseURI).href : '';
  $('link-local').hidden = !/^(localhost|127\.|\[::1)/.test(location.hostname);
  $('notes').replaceChildren(...[...notes].sort((a, b) => a.done - b.done || b.at - a.at).map((n) => noteNode(n, label(pageOf(n)) === 'Cover' ? 'Cover' : `Pages ${label(pageOf(n))}`)));
  if (!notes.length) $('notes').append(el('p', { textContent: 'No comments yet.' }));
}
$('share').onclick = guarded(async () => { await flush(); await loadNotes(); drawSharing(); $('sharing').showModal(); });
$('sharing-close').onclick = () => $('sharing').close();
$('link-make').onclick = guarded(async () => { await api(`projects/${project.id}/share`, { method: 'POST' }); await loadNotes(); });
$('link-stop').onclick = guarded(async () => {
  if (!confirm('Stop sharing? The link stops working for everyone. The comments stay here.')) return;
  await api(`projects/${project.id}/share`, { method: 'DELETE' });
  await loadNotes();
});
async function copyFrom(input, what) {
  let done = false;
  try { await navigator.clipboard.writeText(input.value); done = true; } catch { /* It only works on localhost and https. */ }
  input.focus();
  input.setSelectionRange(0, input.value.length);
  toast(done || document.execCommand('copy') ? `${what} copied` : `Copy the selected ${what.toLowerCase()} yourself`);
}
$('link-copy').onclick = () => copyFrom($('link'), 'Link');

/* ---------- Claude ---------- */
async function drawAssistant(fresh = '') {
  const mine = project, [allowed, { key }] = await Promise.all([api(`projects/${mine.id}/claude`), api('claude')]);
  if (mine !== project) return;
  $('claude-work').checked = allowed.work;
  $('claude-photos').checked = allowed.photos;
  $('claude-photos').disabled = !allowed.work;
  $('key-row').hidden = !fresh;
  $('key').value = fresh;
  $('key-state').textContent = fresh ? 'This is the key. Copy it now, because you cannot see it again.'
    : key ? 'There is a key. Claude can use it for every album that is switched on.' : 'Claude needs a key to reach this app.';
  $('key-make').textContent = key ? 'Make a new key' : 'Make a key';
  $('key-stop').hidden = !key;
  $('extension').href = `api/claude/album-maker.mcpb?at=${encodeURIComponent(new URL('.', document.baseURI).href)}`;
}
$('claude').onclick = guarded(async () => { await flush(); await drawAssistant(); $('assistant').showModal(); });
$('assistant-close').onclick = () => $('assistant').close();
$('claude-work').onchange = $('claude-photos').onchange = guarded(async () => {
  const work = $('claude-work').checked;
  try {
    await api(`projects/${project.id}/claude`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ work, photos: work && $('claude-photos').checked }) });
  } finally { await drawAssistant($('key').value); }
});
$('key-make').onclick = guarded(async () => {
  if (!$('key-stop').hidden && !confirm('Make a new key? The one that Claude has now stops working.')) return;
  await drawAssistant((await api('claude/key', { method: 'POST' })).key);
});
$('key-stop').onclick = guarded(async () => {
  if (!confirm('Withdraw the key? Claude cannot reach any album until you give it a new one.')) return;
  await api('claude/key', { method: 'DELETE' });
  await drawAssistant();
});
$('key-copy').onclick = () => copyFrom($('key'), 'Key');

/* ---------- All pages ---------- */
const movable = (k) => k !== 'cover' && hasSide(k, 'left') && hasSide(k, 'right');
/* Take a spread out and put it in the place of another; those in between shift along. */
function reorder(from, to) {
  const keys = order().filter(movable), list = keys.map((k) => project.spreads[k]);
  list.splice(keys.indexOf(to), 0, ...list.splice(keys.indexOf(from), 1));
  keys.forEach((k, n) => { project.spreads[k] = list[n]; });
  key = to; selected.clear(); cropping = null;
  commit();
  drawOverview();
}
let carried = null;
function drawOverview() {
  const grid = $('overview-pages'), at = grid.scrollTop;
  grid.replaceChildren(...order().map((k) => {
    const node = el('button', { className: k === key ? 'on' : '', draggable: movable(k), onclick: () => { $('overview').close(); show(k); } },
      drawSheet(k, 150 / sheetSize(k).h, 'thumbnail'), label(k));
    if (movable(k)) {
      const over = (on) => node.classList.toggle('over', on && carried && carried !== k);
      node.ondragstart = (e) => { carried = k; e.dataTransfer.setData('text/plain', ''); e.dataTransfer.effectAllowed = 'move'; };
      node.ondragend = () => { carried = null; };
      node.ondragover = (e) => { if (carried) { e.preventDefault(); over(true); } };
      node.ondragleave = () => over(false);
      node.ondrop = (e) => { e.preventDefault(); if (carried && carried !== k) reorder(carried, k); };
    }
    const page = el('div', { className: 'page' }, node);
    if (movable(k)) { // also for fingers, which cannot drag here
      const keys = order().filter(movable), n = keys.indexOf(k);
      const move = (text, name, to) => { const b = button(text, () => reorder(k, to), name); b.ariaLabel = `${name}: ${label(k)}`; b.disabled = !to; return b; };
      page.append(row(move('←', 'Move earlier', keys[n - 1]), move('→', 'Move later', keys[n + 1])));
    }
    return page;
  }));
  grid.scrollTop = at;
}
$('all-pages').onclick = () => { $('overview').showModal(); drawOverview(); $('overview-pages').querySelector('.on')?.scrollIntoView({ block: 'nearest' }); };
$('overview-close').onclick = () => $('overview').close();

/* ---------- Side panel ---------- */
/* Nothing important closer to the edge than this, in mm. */
const safe = () => shops[project.print?.shop]?.safe ?? 5;
const STYLED = ['font', 'size', 'color', 'bold', 'italic', 'align'];
const STYLES = [
  { id: 'title', name: 'Title', font: 'Georgia', size: 32, color: '#202124', bold: true, italic: false, align: 'center' },
  { id: 'text', name: 'Text', font: 'Arial', size: 12, color: '#202124', bold: false, italic: false, align: 'left' },
  { id: 'caption', name: 'Caption', font: 'Arial', size: 10, color: '#5f6368', bold: false, italic: true, align: 'center' },
];
const styleOf = (i) => project.styles.find((s) => s.id === i.style);
const lookOf = (from) => Object.fromEntries(STYLED.map((n) => [n, from[n]]));
function stylePanel(texts) {
  const first = texts[0], style = texts.every((i) => i.style === first.style) ? styleOf(first) : null;
  const select = el('select', { onchange: () => {
    const to = project.styles.find((s) => s.id === select.value);
    for (const i of texts) { i.style = to?.id ?? null; if (to) Object.assign(i, lookOf(to)); }
    commit();
  } }, el('option', { value: '', textContent: 'None' }), ...project.styles.map((s) => el('option', { value: s.id, textContent: s.name })));
  select.value = style?.id || '';
  const parts = [el('label', {}, 'Text style', select)], acts = [];
  const all = () => Object.values(project.spreads).flatMap((s) => s.items).filter((i) => i.type === 'text' && i.style === style.id);
  if (style && STYLED.some((n) => first[n] !== style[n])) acts.push(button(`Update “${style.name}”`, () => {
    Object.assign(style, lookOf(first));
    const list = all();
    for (const i of list) Object.assign(i, lookOf(style));
    commit();
    toast(`Changed ${list.length} text${list.length === 1 ? '' : 's'}`);
  }, 'Give every text with this style the look of this one'));
  acts.push(button('New style', () => {
    const name = prompt('Name of the new text style')?.trim().slice(0, 60);
    if (!name) return;
    if (project.styles.length >= 50) return toast('There is room for 50 text styles');
    const made = { id: uid(), name, ...lookOf(first) };
    project.styles.push(made);
    for (const i of texts) Object.assign(i, lookOf(made), { style: made.id });
    commit();
  }, 'Save the look of this text to use it again'));
  if (style) acts.push(button('Delete style', () => {
    for (const i of all()) i.style = null;
    project.styles.splice(project.styles.indexOf(style), 1);
    commit();
  }, 'The texts keep their look'));
  return [...parts, row(...acts)];
}
const FONTS = ['Arial', 'Calibri', 'Cambria', 'Comic Sans MS', 'Courier New', 'Georgia', 'Tahoma', 'Times New Roman', 'Trebuchet MS', 'Verdana'];
document.body.append(el('datalist', { id: 'fonts' }, ...FONTS.map((f) => el('option', { value: f }))));
function field(label, type, value, set, { list, ...extra } = {}) {
  const input = el('input', { type, ...extra });
  if (type === 'checkbox') input.checked = value; else input.value = value;
  if (list) input.setAttribute('list', list);
  const live = type === 'range' || type === 'color';
  const read = () => {
    if (type === 'checkbox') return input.checked;
    if (type === 'number' || type === 'range') {
      const v = input.valueAsNumber;
      return Number.isFinite(v) ? clamp(v, extra.min ?? -2000, extra.max ?? 2000) : null;
    }
    return input.value;
  };
  if (live) input.oninput = () => { set(read()); draw(); };
  input.onchange = () => { const v = read(); if (v !== null) set(v); commit(); };
  return type === 'checkbox' ? el('label', { className: 'check' }, input, label) : el('label', {}, label, input);
}
const button = (text, onclick, title = '') => el('button', { textContent: text, onclick, title });
/* A button with only an icon; pointing at it tells what it does. */
const tool = (name, label, onclick, keys = '') => el('button', { className: 'tool', ariaLabel: label, title: keys ? `${label} (${keys})` : label, onclick }, icon(name));
/* The same for something that is on or off. */
const toggle = (node, on) => Object.assign(node, { ariaPressed: String(on) });
const row = (...kids) => el('div', { className: 'row' }, ...kids);
const box = (...kids) => el('div', { className: 'grid' }, ...kids);
function choice(label, value, options, set) {
  const select = el('select', { onchange: () => { set(select.value); commit(); } }, ...options.map((o) => el('option', { value: o, textContent: o })));
  select.value = value;
  return el('label', {}, label, select);
}
function restack(where) {
  const list = items(), move = chosen();
  if (where === 'front' || where === 'back') {
    const rest = list.filter((i) => !selected.has(i.id));
    spread().items = where === 'front' ? [...rest, ...move] : [...move, ...rest];
  } else {
    const order = where === 'up' ? move.reverse() : move;
    for (const i of order) {
      const at = list.indexOf(i), to = at + (where === 'up' ? 1 : -1);
      if (list[to] && !selected.has(list[to].id)) { list.splice(at, 1); list.splice(to, 0, i); }
    }
  }
  commit();
}
function align(how) {
  const list = chosen(), all = union(list);
  for (const i of list) {
    const b = bounds(i);
    if (how === 'left') i.x += all.x - b.x;
    if (how === 'centre') i.x += (all.x + all.r - b.x - b.r) / 2;
    if (how === 'right') i.x += all.r - b.r;
    if (how === 'top') i.y += all.y - b.y;
    if (how === 'middle') i.y += (all.y + all.b - b.y - b.b) / 2;
    if (how === 'bottom') i.y += all.b - b.b;
    i.x = round(i.x); i.y = round(i.y);
  }
  commit();
}
function distribute(lo, hi, pos) {
  const list = chosen().map((i) => ({ i, b: bounds(i) })).sort((a, b) => a.b[lo] - b.b[lo]);
  const sum = list.reduce((t, { b }) => t + b[hi] - b[lo], 0);
  const gap = (Math.max(...list.map(({ b }) => b[hi])) - list[0].b[lo] - sum) / (list.length - 1);
  let at = list[0].b[lo];
  for (const { i, b } of list) { i[pos] = round(i[pos] + at - b[lo]); at += b[hi] - b[lo] + gap; }
  commit();
}
function fill(i, side) { Object.assign(i, area(key, side), { r: 0 }); commit(); }
function remove() { spread().items = items().filter((i) => !selected.has(i.id)); selected.clear(); cropping = null; commit(); }
function paste(list, offset = 5) {
  const made = list.map((i) => ({ ...clone(i), id: uid(), x: i.x + offset, y: i.y + offset }));
  items().push(...made);
  selected = new Set(made.map((i) => i.id));
  commit();
}
function drawPanel() {
  const panel = $('panel'), list = chosen();
  const at = panel.contains(document.activeElement) ? controls().indexOf(document.activeElement) : -1;
  panel.replaceChildren(...panelFor(list));
  if (at >= 0) controls()[at]?.focus({ preventScroll: true });
}
/* A part of the panel that opens and closes, and stays as it was left. */
const opened = new Map();
function section(name, title, open, ...kids) {
  const node = el('details', { open: opened.get(name) ?? open }, el('summary', { textContent: title, onclick: () => opened.set(name, !node.open) }), ...kids);
  return node;
}
const alignTools = (list) => [
  [tool('left', 'Align left', () => align('left')), tool('centre', 'Centre across', () => align('centre')), tool('right', 'Align right', () => align('right')),
    ...(list.length > 2 ? [tool('across', 'Space evenly across', () => distribute('x', 'r', 'x'))] : [])],
  [tool('top', 'Align top', () => align('top')), tool('middle', 'Centre down', () => align('middle')), tool('bottom', 'Align bottom', () => align('bottom')),
    ...(list.length > 2 ? [tool('down', 'Space evenly down', () => distribute('y', 'b', 'y'))] : [])]];
function lookTools(i) {
  const set = (name, v) => () => { i[name] = v; commit(); };
  return [toggle(tool('bold', 'Bold', set('bold', !i.bold)), i.bold), toggle(tool('italic', 'Italic', set('italic', !i.italic)), i.italic), el('span', { className: 'gap' }),
    toggle(tool('textLeft', 'Text at the left', set('align', 'left')), i.align === 'left'), toggle(tool('textCenter', 'Text in the centre', set('align', 'center')), i.align === 'center'), toggle(tool('textRight', 'Text at the right', set('align', 'right')), i.align === 'right')];
}
const captions = (photos) => { const parts = captionPanel(photos); return parts.length ? [section('Caption', 'Caption', false, ...parts)] : []; };
function panelFor(list) {
  if (!list.length) return pagePanel();
  const parts = [];
  if (list.length === 1) parts.push(...itemPanel(list[0]));
  else {
    parts.push(el('h3', { textContent: `${list.length} items` }), section('Align', 'Align', true, ...alignTools(list).map((t) => row(...t))));
  }
  const photos = list.filter((i) => i.type === 'photo' && i.asset), texts = list.filter((i) => i.type === 'text');
  if (list.length > 1) {
    if (texts.length) parts.push(section('Texts', 'Text style', false, ...stylePanel(texts)));
    if (photos.length) parts.push(...captions(photos), adjustPanel(`Adjust ${count(photos.length)}`, photos));
  }
  parts.push(section('Order', 'Order', false,
    row(tool('front', 'Bring to front', () => restack('front')), tool('forward', 'Bring forward', () => restack('up')), tool('backward', 'Send backward', () => restack('down')), tool('toBack', 'Send to back', () => restack('back'))),
    row(tool('duplicate', 'Duplicate', () => paste(list), 'Ctrl+D'), tool('delete', 'Delete', remove, 'Del'))));
  return parts;
}
let copied = null;
const SHOWN = { exposure: 'Exposure', contrast: 'Contrast', shadows: 'Shadows', highlights: 'Highlights', warmth: 'Warmth', saturation: 'Saturation', sharpness: 'Sharpness' };
/* Sliders that change `adjust` of every target. They start from the first one. */
function adjustPanel(title, targets, hint) {
  const now = targets[0].adjust || {}, changed = targets.some((t) => t.adjust);
  const set = (name, v) => { for (const t of targets) t.adjust = combine({ ...t.adjust, [name]: v }); };
  const store = (adjust) => { for (const t of targets) t.adjust = combine(clone(adjust)); commit(); };
  const slider = (name) => {
    const shown = el('output', { textContent: now[name] || 0 });
    const input = el('input', { type: 'range', min: name === 'sharpness' ? 0 : -100, max: 100, value: now[name] || 0, title: 'Double-click to reset',
      oninput: () => { shown.textContent = input.value; set(name, input.valueAsNumber); draw(); },
      onchange: () => { set(name, input.valueAsNumber); commit(); },
      ondblclick: () => { set(name, 0); commit(); } });
    return el('label', {}, el('span', {}, SHOWN[name], shown), input);
  };
  const paste = button('Paste', () => store(copied)), reset = button('Reset', () => store(null));
  paste.disabled = !copied; reset.disabled = !changed;
  return section('Adjust', changed ? `${title} (changed)` : title, false,
    ...(hint ? [el('p', { textContent: hint })] : []), ...SLIDERS.map(slider),
    field('Black and white', 'checkbox', !!now.bw, (v) => set('bw', v)),
    row(button('Copy', () => { copied = clone(targets[0].adjust || {}); drawPanel(); }), paste, reset));
}
function about(art) {
  const made = [art.name, art.by && `by ${art.by}`, art.license].filter(Boolean).join(', ');
  const note = el('p', { textContent: `${made}. ` });
  if (/^https?:/.test(art.page)) note.append(el('a', { href: art.page, target: '_blank', rel: 'noopener noreferrer', textContent: 'Source' }));
  if (art.credit) note.append(el('strong', { textContent: ' Name the maker somewhere in the book.' }));
  return note;
}
function itemPanel(i) {
  const num = (label, name, extra) => field(label, 'number', round(i[name]), (v) => { i[name] = v; }, { step: 0.5, ...extra });
  const parts = [];
  if (i.type === 'text') {
    const area = el('textarea', { value: i.text, maxLength: 20000, ariaLabel: 'Text', oninput: () => { i.text = area.value; refresh([i]); }, onchange: commit });
    parts.push(el('h3', { textContent: 'Text' }), area, section('Text style', 'Text style', true, ...stylePanel([i]), row(...lookTools(i)),
      field('Font', 'text', i.font, (v) => { if (/^[\p{L}\p{N}_ .-]{1,60}$/u.test(v)) i.font = v; else toast('That font name cannot be used'); }, { list: 'fonts' }),
      box(field('Size (pt)', 'number', i.size, (v) => { i.size = Math.round(v); }, { min: 4, max: 400 }),
        field('Colour', 'color', i.color, (v) => { i.color = v; }),
        choice('Place in the box', i.valign, ['top', 'middle', 'bottom'], (v) => { i.valign = v; })),
      el('p', { textContent: project.print ? `The file will hold the font ${PRINTED[i.font] || 'Liberation Sans'}.` : 'Use a font that Fotowelt also has. Line breaks can differ slightly, so check them there.' })));
  } else if (i.type === 'photo') {
    const art = artwork(i.asset);
    parts.push(el('h3', { textContent: art ? 'Artwork' : i.asset ? 'Photo' : 'Empty frame' }));
    if (art) parts.push(about(art));
    if (i.asset) {
      const sharp = dpi(bled(i));
      if (sharp) parts.push(el('p', { className: sharp < 150 ? 'warn' : '', textContent: `${Math.round(sharp)} dpi${sharp < 150 ? ': may look blurry in print' : ''}` }));
      if (better(i, key)) parts.push(button('Keep faces in view', () => { keepFaces(i); commit(); }));
      parts.push(section('Frame', 'In the frame', true,
        field('Zoom', 'range', i.zoom, (v) => { i.zoom = v; }, { min: 1, max: 5, step: 0.01 }),
        field('Move across', 'range', i.fx, (v) => { i.fx = v; }, { min: 0, max: 1, step: 0.01 }),
        field('Move down', 'range', i.fy, (v) => { i.fy = v; }, { min: 0, max: 1, step: 0.01 }),
        row(button(cropping === i.id ? 'Done moving' : 'Move in the frame', () => (cropping === i.id ? uncrop() : crop(i)))),
        row(button('Show whole photo', () => showWhole(i)), button('Empty the frame', () => { i.asset = null; i.adjust = null; commit(); }))),
      adjustPanel('Adjust', [i]), ...captions([i]));
    } else parts.push(el('p', { textContent: 'Drop a photo here, or click one at the left.' }));
  } else parts.push(el('h3', { textContent: 'Colour block' }), field('Colour', 'color', i.color, (v) => { i.color = v; }));
  const sides = ['left', 'right'].filter((s) => hasSide(key, s)), flat = i.type !== 'text';
  parts.push(section('Position', 'Position and size', false,
    box(num('Left (mm)', 'x'), num('Top (mm)', 'y'), num('Width (mm)', 'w', { min: 1 }), num('Height (mm)', 'h', { min: 1 }), num('Rotation (°)', 'r', { min: -360, max: 360 })),
    ...(flat ? [row(...sides.map((s) => button(`Fill ${s}`, () => fill(i, s))), ...(sides.length > 1 ? [button('Fill both', () => fill(i, 'both'))] : []))] : [])));
  if (flat) parts.push(section('Style', 'Style', false,
    box(num('Border (mm)', 'borderWidth', { min: 0, max: 50 }), field('Border colour', 'color', i.borderColor, (v) => { i.borderColor = v; }),
      num('Round corners', 'radius', { min: 0, max: 500 }), field('Opacity', 'range', i.opacity, (v) => { i.opacity = v; }, { min: 0, max: 1, step: 0.05 })),
    field('Shadow', 'checkbox', i.shadow, (v) => { i.shadow = v; })));
  if (i.type === 'photo' && i.asset) parts.push(section('Background', 'Use as background', false, row(...(key === 'cover' ? [button('Whole cover', () => setBackdrop(i, 'both'))]
    : [...sides.map((s) => button(s === 'left' ? 'Left page' : 'Right page', () => setBackdrop(i, s))), ...(sides.length > 1 ? [button('Both pages', () => setBackdrop(i, 'both'))] : [])]))));
  return parts;
}
function moveSpread(by) {
  const to = String(Number(key) + by);
  [project.spreads[key], project.spreads[to]] = [project.spreads[to], project.spreads[key]];
  key = to;
  commit();
}
function pagePanel() {
  const parts = [el('h3', { textContent: label(key) }), ...notes.filter((n) => pageOf(n) === key).map((n) => noteNode(n))], ground = spread().background;
  for (const side of key === 'cover' ? ['left'] : ['left', 'right']) {
    if (!hasSide(key, side)) continue;
    const name = key === 'cover' ? 'Cover colour' : `${side === 'left' ? 'Left' : 'Right'} page colour`;
    parts.push(field(name, 'color', ground[side] || '#ffffff', (v) => { ground[side] = v; }));
    if (ground[side]) parts.push(button('Clear colour', () => { ground[side] = null; commit(); }));
  }
  for (const side of ['left', 'right', 'both']) {
    const image = ground.images[side];
    if (!image) continue;
    const art = artwork(image.asset), sharp = dpi(backdrop(key, side));
    const slide = (name, prop, min, max) => field(name, 'range', image[prop], (v) => { image[prop] = v; }, { min, max, step: 0.01 });
    parts.push(el('h3', { textContent: side === 'both' ? 'Background image' : `${side === 'left' ? 'Left' : 'Right'} background image` }));
    if (art) parts.push(about(art));
    if (sharp && sharp < 150) parts.push(el('p', { className: 'warn', textContent: `${Math.round(sharp)} dpi: may look blurry in print` }));
    parts.push(slide('Strength', 'opacity', 0, 1), slide('Zoom', 'zoom', 1, 5), slide('Move across', 'fx', 0, 1), slide('Move down', 'fy', 0, 1), adjustPanel('Adjust', [image]),
      row(button('Make it movable', () => {
        const { x, y, w, h } = area(key, side);
        delete ground.images[side];
        const item = { ...makePhoto(image.asset, { x, y, w, h }), fx: image.fx, fy: image.fy, zoom: image.zoom, opacity: image.opacity, adjust: image.adjust };
        items().unshift(item);
        selected = new Set([item.id]);
        commit();
      }), button('Remove', () => { delete ground.images[side]; commit(); })));
  }
  parts.push(adjustPanel('Adjust all photos', [project], 'For every photo in the book, on top of its own changes. Artwork stays as it is.'));
  const full = (k) => project.spreads[k] && k !== 'cover' && hasSide(k, 'left') && hasSide(k, 'right');
  const before = String(Number(key) - 2), after = String(Number(key) + 2);
  if (full(key)) {
    const a = button('Move earlier', () => moveSpread(-2)), b = button('Move later', () => moveSpread(2));
    a.disabled = !full(before); b.disabled = !full(after);
    parts.push(row(a, b));
  }
  if (guides().x.length + guides().y.length) parts.push(button('Remove all guides', () => { guides().x = []; guides().y = []; commit(); }));
  const cut = allPhotos().filter(([i, k]) => better(i, k));
  if (cut.length) parts.push(button(`Keep faces in view (${cut.length} photo${cut.length === 1 ? '' : 's'})`, () => { for (const [i, k] of cut) keepFaces(i, k); commit(); }, 'Moves these photos in their frames, on all pages'));
  if (details.size && [...details.values()].every((d) => !d.faces)) parts.push(el('p', { textContent: 'To keep faces in view, give the API key in Noodle the permission face.read.' }));
  const wipe = button('Clear these pages', () => { spread().items = []; commit(); });
  wipe.disabled = !items().length;
  parts.push(wipe);
  if (key === 'cover') parts.push(el('p', { textContent: 'Back is at the left, front at the right, with the spine on the dashed line. Edit the spine text in Fotowelt.' }));
  parts.push(el('p', { textContent: 'Keep text and faces inside the dotted line. The page is cut (or the cover folded) on the red line; photos on it run on past it, so that no white edge is left. Drag over empty space to select several items. Hold Alt to ignore snapping. Drag a guide out of a ruler to line things up; guides are the same on all pages and are not printed.' }));
  return parts;
}

/* ---------- Photos, pages ---------- */
function usage() {
  const used = new Map();
  for (const s of Object.values(project.spreads)) for (const i of [...s.items, ...Object.values(s.background.images)]) if (i.asset) used.set(i.asset, (used.get(i.asset) || 0) + 1);
  return used;
}
function thumb(p, onclick, badge) {
  const node = el('button', { className: 'thumb', title: p.name, onclick }, el('img', { src: p.src || source(p.id, 'thumbnail'), alt: p.name, loading: 'lazy', draggable: false }));
  if (badge) node.append(el('b', { textContent: badge }));
  return node;
}
let trayState = '', tab = 'photos';
function showTab(name) {
  tab = name;
  $('tab-photos').ariaPressed = String(name === 'photos');
  $('tab-art').ariaPressed = String(name === 'art');
  $('pick').hidden = name !== 'photos';
  $('find').hidden = name !== 'art';
  drawTray();
}
$('tab-photos').onclick = () => showTab('photos');
$('tab-art').onclick = () => showTab('art');
function drawTray() {
  const used = usage(), only = $('unused').checked;
  const list = tab === 'art' ? project.art : project.photos;
  const now = JSON.stringify([only, tab, project.id, list.map((p) => [p.id, used.get(p.id), versions.get(p.id)])]);
  if (now === trayState) return;
  trayState = now;
  $('photos').replaceChildren(...list.filter((p) => !only || !used.get(p.id)).map((p) => {
    const node = thumb(p, () => { const one = chosen(); placePhoto(p.id, null, one.length === 1 && one[0].type === 'photo' && !one[0].asset ? one[0] : null); }, used.get(p.id));
    node.draggable = true;
    node.ondragstart = (e) => { e.dataTransfer.setData('text/plain', p.id); e.dataTransfer.effectAllowed = 'copy'; };
    if (tab !== 'art' || used.get(p.id)) return node;
    const drop = button('×', guarded(async () => {
      if (!confirm(`Delete “${p.name}” from this album? Undo and earlier versions can then no longer show it.`)) return;
      await flush();
      await api(`projects/${project.id}/art/${p.id}`, { method: 'DELETE' });
      project.art = project.art.filter((a) => a !== p);
      drawTray();
    }), 'Delete this artwork');
    drop.className = 'drop';
    drop.ariaLabel = `Delete ${p.name}`;
    return el('div', { className: 'tile' }, node, drop);
  }));
}
$('unused').onchange = drawTray;
/* Point the layout tools at a page that is printed. */
function aim() { $('side').value = hasSide(key, 'left') ? 'left' : 'right'; }
function show(k) { settle(); key = k; selected.clear(); cropping = null; aim(); drawAll(); }
const stripCache = new Map();
function drawStrip() {
  const nodes = order().map((k) => {
    const spread = project.spreads[k], uses = [...spread.items, ...Object.values(spread.background.images)];
    const open = notes.filter((n) => !n.done && pageOf(n) === k).length;
    const now = JSON.stringify([project.id, spread, k, open, project.adjust, uses.map((i) => versions.get(i.asset))]);
    let node = stripCache.get(k);
    if (node?.now !== now) {
      node = el('button', { onclick: () => show(k) },
        drawSheet(k, 62 / sheetSize(k).h, 'thumbnail'), label(k));
      if (open) node.append(el('b', { textContent: open, title: `${open} comment${open === 1 ? '' : 's'}` }));
      node.now = now;
      stripCache.set(k, node);
    }
    node.classList.toggle('on', k === key);
    return node;
  });
  const strip = $('strip'), at = strip.scrollLeft;
  nodes.forEach((node, n) => { // leave the others alone, so that one change does not lay out all pages
    const old = strip.children[n];
    if (!old) strip.append(node); else if (old !== node) old.replaceWith(node);
  });
  while (strip.children.length > nodes.length) strip.lastChild.remove();
  for (const k of stripCache.keys()) if (!project.spreads[k]) stripCache.delete(k);
  strip.scrollLeft = at;
}
function drawAll() {
  for (const id of selected) if (!items().some((i) => i.id === id)) selected.delete(id);
  draw(); drawPanel(); drawTray(); drawStrip();
  $('undo').disabled = !past.length;
  $('redo').disabled = !future.length;
}
$('zoom').oninput = draw;
new ResizeObserver(() => { if (project && !$('editor').hidden) draw(); }).observe($('stage'));

/* ---------- Keyboard ---------- */
/* The panel is drawn again after each change, so put the focus back, or on with Tab. */
const controls = () => [...$('panel').querySelectorAll('input, select, textarea, button, summary')].filter((n) => !n.disabled && (n.checkVisibility ? n.checkVisibility() : n.offsetParent));
$('panel').addEventListener('keydown', (e) => {
  const at = controls().indexOf(e.target);
  if (e.key === 'Escape' && selected.size === 1) {
    e.stopPropagation();
    e.target.blur();
    sheet.querySelector(`[data-id="${[...selected][0]}"]`)?.focus();
  } else if (e.key === 'Tab' && at >= 0) setTimeout(() => {
    const now = document.activeElement;
    if (now === document.body || (now !== e.target && controls().indexOf(now) === at)) controls()[at + (e.shiftKey ? -1 : 1)]?.focus();
  });
});
document.addEventListener('keydown', (e) => {
  if ($('editor').hidden || document.querySelector('dialog[open], :popover-open') || e.target.closest('input, textarea, select')) return;
  const mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
  const step = { arrowleft: [-1, 0], arrowright: [1, 0], arrowup: [0, -1], arrowdown: [0, 1] }[k];
  if (mod && k === 'z') e.shiftKey ? travel(future, past) : travel(past, future);
  else if (mod && k === 'y') travel(future, past);
  else if (mod && k === 'a') { selected = new Set(items().map((i) => i.id)); drawOverlay(); drawPanel(); }
  else if (mod && k === 'c' && selected.size) clipboard = clone(chosen());
  else if (mod && k === 'x' && selected.size) { clipboard = clone(chosen()); remove(); }
  else if (mod && k === 'v' && clipboard.length) paste(clipboard);
  else if (mod && k === 'd' && selected.size) paste(chosen());
  else if ((k === 'delete' || k === 'backspace') && selected.size) remove();
  else if (k === 'enter' && e.target.closest('#canvas .item')) controls()[0]?.focus();
  else if (k === 'escape') { if (cropping) cropping = null; else selected.clear(); drawOverlay(); drawPanel(); }
  else if (step && selected.size) {
    const by = e.shiftKey ? 10 : 1;
    for (const i of chosen()) { i.x = round(i.x + step[0] * by); i.y = round(i.y + step[1] * by); }
    commit();
  } else return;
  e.preventDefault();
});

/* ---------- Picking photos from Noodle ---------- */
let found = [], marked = new Set(), next = null, turn = 0;
function drawChoices() {
  $('count').textContent = `${marked.size} selected`;
  $('take').disabled = !marked.size;
  $('more').hidden = !next;
}
async function loadPhotos(page) {
  const mine = ++turn, album = $('album').value;
  const reply = await api(`photos?page=${page}${album ? `&album=${album}` : ''}`);
  if (mine !== turn) return;
  next = reply.next;
  for (const p of reply.items) { versions.set(p.id, p.version); delete p.version; }
  found.push(...reply.items);
  $('choices').append(...reply.items.map((p) => {
    const node = thumb(p, () => { marked.delete(p.id) || marked.add(p.id); node.classList.toggle('on', marked.has(p.id)); drawChoices(); }, info(p.id) ? 'added' : '');
    node.dataset.id = p.id;
    return node;
  }));
  if (!found.length) $('choices').textContent = 'No photos here.';
  drawChoices();
}
const resetPhotos = guarded(async () => { found = []; marked.clear(); next = null; $('choices').replaceChildren(); drawChoices(); await loadPhotos(1); });
$('pick').onclick = guarded(async () => {
  const albums = await api('albums');
  $('album').replaceChildren(...albums.map((a) => el('option', { value: a.id, textContent: `${a.name} (${a.count})` })), el('option', { value: '', textContent: 'All photos, newest first' }));
  $('picker').showModal();
  await resetPhotos();
});
$('album').onchange = resetPhotos;
$('more').onclick = guarded(async () => { $('more').hidden = true; await loadPhotos(next); });
$('all').onclick = () => {
  for (const p of found) if (!info(p.id)) marked.add(p.id);
  for (const n of $('choices').children) n.classList.toggle('on', marked.has(n.dataset.id));
  drawChoices();
};
$('cancel').onclick = () => $('picker').close();
$('take').onclick = () => {
  project.photos.push(...found.filter((p) => marked.has(p.id) && !info(p.id)));
  project.photos.sort((a, b) => a.taken.localeCompare(b.taken));
  $('picker').close();
  commit();
  checkPhotos();
};

/* ---------- Artwork ---------- */
let asked = null, askTurn = 0;
const note = (text) => { $('gallery-note').textContent = text; };
async function search(page) {
  const mine = ++askTurn;
  $('found-more').hidden = true;
  note('Searching…');
  try {
    const reply = await api(`artwork?${new URLSearchParams({ ...asked, page })}`);
    if (mine !== askTurn) return;
    $('found').append(...reply.items.map((r) => {
      const tile = thumb({ name: [r.name, r.by && `by ${r.by}`, r.license].filter(Boolean).join(', '), src: `api/artwork/${r.source}/${encodeURIComponent(r.id)}` }, async () => {
        tile.disabled = true;
        tile.classList.add('wait');
        try {
          project.art.push(await api(`projects/${project.id}/art/${r.source}/${encodeURIComponent(r.id)}`, { method: 'POST' }));
          tile.classList.add('on');
          tile.append(el('b', { textContent: 'added' }));
          drawTray();
        } catch (e) { tile.disabled = false; toast(e.message); }
        tile.classList.remove('wait');
      });
      tile.append(el('small', { textContent: [r.license, r.vector ? 'any size' : r.w && `${r.w} × ${r.h}`].filter(Boolean).join(' · ') }));
      return tile;
    }));
    note($('found').children.length ? 'Click an image to add it to this album.' : reply.next ? 'Nothing usable on this page of results.' : 'Nothing found. Try an English word, or another source.');
    $('found-more').hidden = !reply.next;
    $('found-more').onclick = () => search(reply.next);
  } catch (e) { if (mine === askTurn) note(e.message); }
}
$('search').onsubmit = (e) => {
  e.preventDefault();
  const form = e.target;
  asked = { q: form.q.value.trim(), kind: form.kind.value, source: form.source.value, credit: $('credit').checked };
  $('found').replaceChildren();
  if (asked.q) search(1);
};
$('credit').onchange = () => { if (asked) $('search').requestSubmit(); };
$('find').onclick = guarded(async () => {
  const { openverse } = await api('settings'), option = $('search').source.options[1];
  option.disabled = !openverse;
  option.textContent = openverse ? 'Openverse' : 'Openverse (needs a key)';
  $('gallery').showModal();
  if (!asked) note('Searches are sent to the chosen source; your photos never are. You can also upload files, for example from openclipart.org.');
});
$('upload').onchange = guarded(async () => {
  const files = [...$('upload').files];
  $('upload').value = '';
  let added = 0;
  for (const file of files) {
    note(`Adding ${file.name}…`);
    try {
      project.art.push(await api(`projects/${project.id}/art?name=${encodeURIComponent(file.name.replace(/\.\w+$/, '').slice(0, 300))}`, { method: 'POST', body: file }));
      added += 1;
    } catch (e) { toast(`${file.name}: ${e.message}`); }
  }
  note(`Added ${added} of ${files.length}. Find them under Artwork at the left.`);
  drawTray();
});
$('gallery-close').onclick = () => $('gallery').close();

/* ---------- Another product ---------- */
let changeId, changeTurn = 0;
function resetChange(text = '') {
  changeTurn += 1;
  $('change-note').textContent = text;
  $('compare').hidden = $('drop-label').hidden = true;
  $('drop').checked = false;
  $('change').disabled = true;
}
function changeProduct(id) {
  changeId = id;
  $('new-book').value = '';
  resetChange();
  $('changing').showModal();
}
$('product').onclick = guarded(async () => { await flush(); changeProduct(project.id); });
$('new-book').onchange = async () => {
  const file = $('new-book').files[0];
  resetChange(file ? 'Reading the book…' : '');
  if (!file) return;
  const mine = changeTurn;
  try {
    const { old, new: now, lost } = await api(`projects/${changeId}/product?check=true`, { method: 'POST', body: file });
    if (mine !== changeTurn) return;
    const line = (name, show) => el('tr', {}, el('th', { textContent: name }), ...[old, now].map((b) => el('td', { textContent: show(b) })));
    $('compare').replaceChildren(el('tr', {}, el('th'), el('th', { textContent: 'Now' }), el('th', { textContent: 'New' })),
      line('Product', (b) => b.product || 'Unknown'), line('Page size', ({ book }) => `${book.width} × ${book.height} mm`), line('Pages', (b) => b.book.pages));
    $('compare').hidden = false;
    const shape = (b) => b.book.width / b.book.height, same = old.book.width === now.book.width && old.book.height === now.book.height;
    $('change-note').textContent = same ? 'The page size is the same, so the inside pages do not move. Check the cover.'
      : Math.abs(shape(old) / shape(now) - 1) < 0.02 ? 'Everything is scaled to the new size.'
        : 'The pages have another shape, so photos are cropped differently. Check every page.';
    $('drop-label').hidden = !lost.length;
    $('drop-label').lastElementChild.textContent = `Leave out page${lost.length > 1 ? 's' : ''} ${lost.join(', ')}: the new book has only ${now.book.pages} pages`;
    $('change').disabled = lost.length > 0;
  } catch (e) { if (mine === changeTurn) $('change-note').textContent = e.message; }
};
$('drop').onchange = () => { $('change').disabled = !$('drop').checked; };
$('change').onclick = guarded(async () => {
  $('change').disabled = true;
  try {
    const made = await api(`projects/${changeId}/product?drop=${$('drop').checked}`, { method: 'POST', body: $('new-book').files[0] });
    $('changing').close();
    await open(made.id);
    toast('This is the copy for the new product. Check every page and the cover.');
  } catch (e) { $('change').disabled = false; throw e; }
});
$('change-cancel').onclick = () => $('changing').close();

/* ---------- Export ---------- */
$('close').onclick = () => $('exporting').close();
/* Does a text need more room than its box? Measured at 4 pixels per mm, apart from the page,
   which then does not have to be laid out again for each text. */
const meter = document.body.appendChild(el('div', { style: { position: 'fixed', left: 0, top: 0, visibility: 'hidden', pointerEvents: 'none', contain: 'layout style' } }));
function overflows(i) {
  const node = drawItem({ ...i, r: 0 }, 4, 'preview'), text = node.firstElementChild;
  Object.assign(node.style, { left: 0, top: 0 });
  Object.assign(text.style, { position: 'static', overflow: 'visible' });
  meter.append(node);
  const over = text.offsetHeight > i.h * 4 + 4 || text.scrollWidth > i.w * 4 + 4;
  node.remove();
  return over;
}
const title = (k) => (k === 'cover' ? 'Cover' : `Page${label(k).includes('–') ? 's' : ''} ${label(k)}`);
const nameOf = (asset) => (info(asset)?.name ? `“${info(asset).name}”` : 'a photo');
/* `shop` tells how it turns out in another shop: see /preflight. */
function problems(light = [], shop = { texts: [], dpi: [] }) {
  const found = [], blank = [], credits = new Map(), first = new Map(), texts = new Map(shop.texts.map((t) => [t.item, t]));
  for (const k of order()) {
    const { items: list, background } = project.spreads[k], size = sheetSize(k);
    const add = (text, item) => found.push({ text: `${title(k)}: ${text}`, page: k, item });
    const picture = (i, name, item, side) => {
      const sharp = shop.dpi.find((d) => d.page === k && (item ? d.item === item : d.side === side))?.dpi ?? dpi(i), art = artwork(i.asset);
      if (lost.has(i.asset)) add(`${name} is no longer in Noodle`, item);
      else if (sharp && sharp < 150) add(`${name} prints at only ${Math.round(sharp)} dpi and may look blurry`, item);
      if (art?.credit && !credits.has(art.id)) credits.set(art.id, { text: `Name the maker somewhere in the book: “${art.name}” by ${art.by || 'unknown'}, ${art.license}, ${art.page}`, page: k, item });
    };
    const people = (i, name, item) => {
      const faces = facesIn(i, k);
      if (faces.some((f) => f.seen > 0.1 && f.seen < 0.85)) add(`a face in ${name} is cut off`, item);
      if (faces.some((f) => f.fold)) add(`a face in ${name} is on the ${k === 'cover' ? 'spine' : 'fold'}`, item);
    };
    // The cover often repeats a photo from the book, and artwork is meant to be repeated.
    const repeat = (asset, name, item) => {
      if (k === 'cover' || artwork(asset)) return;
      if (first.has(asset)) add(first.get(asset) === k ? `${name} is used twice` : `${name} is also on ${title(first.get(asset)).toLowerCase()}`, item);
      else first.set(asset, k);
    };
    for (const side of Object.keys(background.images)) {
      repeat(background.images[side].asset, nameOf(background.images[side].asset));
      picture(backdrop(k, side), 'the background image', undefined, side);
      people(backdrop(k, side), 'the background image');
    }
    for (const i of list) {
      if (i.type === 'photo' && !i.asset) add('an empty photo frame will be left out', i.id);
      else if (i.type === 'photo') {
        const name = nameOf(i.asset);
        picture(bled(i, k), name, i.id);
        people(i, name, i.id);
        repeat(i.asset, name, i.id);
      }
      else if (i.type === 'text' && i.text.trim()) {
        const name = `the text “${i.text.trim().slice(0, 30)}”`, fold = k === 'cover' ? 'spine' : 'fold', printed = texts.get(i.id);
        if (i.text === 'Your text' || i.text === 'Caption') add(`${name} is still the example`, i.id);
        if (overflows(i) || printed?.full) add(`${name} does not fit in its box`, i.id);
        if (printed?.unknown) add(`${name} has characters that cannot be printed`, i.id);
        if (project.print && !PRINTED[i.font]) add(`${name} is in ${i.font}, which cannot go into the file, so it prints in Liberation Sans`, i.id);
        const wrong = { edge: 'is too close to the edge', near: `is too close to the ${fold}`, across: `runs across the ${fold}` };
        for (const zone of textZones(bounds(i), size, foldOf(project.book, k), safe())) add(`${name} ${wrong[zone]}`, i.id);
      }
    }
    for (const side of k === 'cover' ? ['both'] : ['left', 'right'].filter((n) => hasSide(k, n))) {
      const space = area(k, side), used = list.some((i) => { const b = bounds(i); return b.x < space.x + space.w - 0.5 && b.r > space.x + 0.5; });
      if (!used && !background.images.both && !background.images[side] && !background[side] && !(k === 'cover' && background.left)) {
        if (k === 'cover') add('still empty'); else blank.push([k, Number(k) + (side === 'right' ? 1 : 0)]);
      }
    }
  }
  for (const l of light) {
    const plain = Math.max(l.white, l.black), name = nameOf(l.asset);
    const text = plain >= 0.05 ? `the adjustment makes ${Math.round(plain * 100)}% of ${name} completely ${l.white > l.black ? 'white' : 'black'}`
      : `the adjustment makes a colour too strong in ${Math.round(l.color * 100)}% of ${name}, so detail is lost`;
    found.push({ text: `${title(l.page)}: ${text}`, page: l.page, item: l.item });
  }
  const runs = []; // 1, 2, 3, 5 reads as 1–3, 5
  for (const [, n] of blank) { if (runs.at(-1)?.[1] === n - 1) runs.at(-1)[1] = n; else runs.push([n, n]); }
  if (blank.length) found.push({ text: `Still empty: page${blank.length > 1 ? 's' : ''} ${runs.map(([a, b]) => (a === b ? a : `${a}–${b}`)).join(', ')}`, page: blank[0][0] });
  return [...found, ...credits.values()];
}
/* Show a problem on its page, with the item selected. */
function visit({ page, item, asset }) {
  const uses = (k) => [...project.spreads[k].items, ...Object.values(project.spreads[k].background.images)].some((i) => i.asset === asset);
  const k = page ?? Object.keys(project.spreads).find(uses);
  if (!project.spreads[k]) return;
  $('exporting').close();
  key = k; cropping = null; aim();
  selected = new Set(items().filter((i) => (item ? i.id === item : asset && i.asset === asset)).map((i) => i.id));
  drawAll();
}
const showProblems = (list) => $('warnings').replaceChildren(...list.map((w) => el('li', {}, !w.page && !w.asset ? w.text : el('button', { className: 'link', textContent: w.text, title: 'Show it on the page', onclick: () => visit(w) }))));
/* Who prints it, in which sizes. `project.print` is null for Pixum; shops.py has the presets. */
const ASKED = ['format', 'layout', 'cover', 'inner', 'width', 'height', 'bleed', 'coverWidth', 'coverHeight', 'coverBleed'];
const spine = () => clamp(project.book.coverWidth - 2 * project.book.width, 0, 60);
function choosePrint(shop) {
  if (!shops[shop]) { project.print = null; return; }
  const preset = shops[shop], { width, height } = project.book, shape = Math.log(width / height);
  const far = ([w, h]) => Math.abs(Math.log(w / h) - shape) * 10 + Math.abs(Math.log(w / width));
  const [w, h] = [...preset.sizes].sort((a, b) => far(a) - far(b))[0] || [width, height];
  project.print = { shop, ...Object.fromEntries(ASKED.filter((n) => n in preset).map((n) => [n, preset[n]])) };
  setSize(w, h);
}
function setSize(w, h) { Object.assign(project.print, { width: w, height: h, coverWidth: round(2 * w + spine()), coverHeight: h }); }
function drawSizes() {
  const now = project.print, preset = shops[now?.shop], number = (v) => round(v).toLocaleString('en');
  const set = (change) => { change(); commit(); askExport(); };
  const pick = (text, value, options, change) => {
    const select = el('select', { onchange: () => set(() => change(select.value)) }, ...options.map(([v, t]) => el('option', { value: v, textContent: t })));
    select.value = value;
    return el('label', {}, text, select);
  };
  const size = (text, name, min, max) => {
    const input = el('input', { type: 'number', min, max, step: 'any', value: now[name] });
    input.onchange = () => set(() => { if (Number.isFinite(input.valueAsNumber)) now[name] = clamp(round(input.valueAsNumber), min, max); });
    return el('label', {}, text, input);
  };
  const wide = (node) => { node.classList.add('wide'); return node; };
  const parts = [wide(pick('Order from', now?.shop || 'pixum', [['pixum', 'Pixum (.mcfx for Fotowelt)'], ...Object.entries(shops).map(([k, s]) => [k, `${s.name} (${s.format.toUpperCase()})`])], choosePrint))];
  if (now) {
    const { book } = project, at = preset.sizes.findIndex(([w, h]) => w === now.width && h === now.height);
    if (preset.sizes.length) {
      parts.push(wide(pick('Book size', at, [...preset.sizes.map(([w, h], n) => [n, `${w / 10} × ${h / 10} cm`]), ...(at < 0 ? [[-1, 'Other size']] : [])],
        (n) => { if (preset.sizes[n]) setSize(...preset.sizes[n]); })));
    }
    if (now.shop === 'own') {
      parts.push(pick('File', now.format, [['pdf', 'PDF'], ['jpg', 'One JPG per page']], (v) => { now.format = v; }),
        pick('Each page of the file is', now.layout, [['single', 'One page'], ['double', 'Two facing pages']], (v) => { now.layout = v; }),
        pick('Cover', now.cover, [['apart', 'Separate, with the spine'], ['ends', 'First and last page'], ['none', 'Leave out']], (v) => { now.cover = v; }),
        pick('Bleed at the fold', now.inner ? 'yes' : 'no', [['yes', 'Yes'], ['no', 'No']], (v) => { now.inner = v === 'yes'; }));
    }
    parts.push(size('Page width, mm', 'width', 50, 1500), size('Page height, mm', 'height', 50, 1500), wide(size('Bleed around pages, mm', 'bleed', 0, 30)));
    if (now.cover === 'apart') {
      parts.push(size('Cover width with spine, mm', 'coverWidth', 50, 1500), size('Cover height, mm', 'coverHeight', 50, 1500), wide(size('Bleed around the cover, mm', 'coverBleed', 0, 30)));
    }
    const double = now.layout === 'double', total = (w, h) => `${number(w)} × ${number(h)} mm`;
    let text = `With bleed, each page of the file is ${total((double ? 2 : 1) * now.width + (double || now.inner ? 2 : 1) * now.bleed, now.height + 2 * now.bleed)}`;
    if (now.cover === 'apart') text += ` and the cover ${total(now.coverWidth + 2 * now.coverBleed, now.coverHeight + 2 * now.coverBleed)}`;
    parts.push(wide(el('p', { textContent: `${preset.ask} ${text}.` })));
    if (Math.abs(book.width / book.height / (now.width / now.height) - 1) > 0.02) {
      parts.push(wide(el('p', {}, el('strong', { textContent: `The pages of this album have another shape (${total(book.width, book.height)}), so photos are cropped differently than you see here. Check every page of the file.` }))));
    }
  }
  $('sizes').replaceChildren(...parts);
}
/* Fonts load when they are first used, and a text has no right size before that. */
const loadFonts = () => Promise.all([...project.styles, ...order().flatMap((k) => project.spreads[k].items.filter((i) => i.type === 'text'))]
  .map((i) => document.fonts.load(`${i.italic ? 'italic' : 'normal'} ${i.bold ? 700 : 400} 12px "${PRINTED[i.font] || 'Liberation Sans'}"`).catch(() => {})));
const askExport = guarded(async () => {
  const mine = project;
  drawSizes();
  $('exporting-product').textContent = !project.print && project.product ? `Product: ${project.product}` : '';
  $('progress').textContent = 'Checking the album…';
  $('warnings').replaceChildren();
  $('downloads').replaceChildren();
  $('sizes').disabled = false;
  $('go').hidden = false;
  if (!$('exporting').open) $('exporting').showModal();
  const turn = exportTurn += 1;
  await flush();
  const [light, shop] = await Promise.all([api(`projects/${project.id}/light`).catch(() => []), api(`projects/${project.id}/preflight`).catch(() => undefined), knowPhotos(), loadFonts()]);
  if (mine !== project || turn !== exportTurn || !$('exporting').open) return;
  const found = problems(light, shop);
  $('progress').textContent = found.length ? `${found.length} thing${found.length > 1 ? 's' : ''} to check first. Click one to go to it.` : 'The check found no problems.';
  showProblems(found);
});
let exportTurn = 0;
$('export').onclick = () => askExport();
$('go').onclick = () => runExport();
const READY = {
  pixum: 'Ready. Open the file in Pixum Fotowelt, check every page, and order there.',
  pdf: 'Ready. Look through the file, upload it, and check every page in the preview of the shop before you order.',
  jpg: 'Ready. Unpack the file and place each picture on its page on the site of the shop.' };
const FILES = { '.mcfx': 'Download .mcfx', '.pdf': 'Download PDF', '-cover.pdf': 'Download cover PDF', '.zip': 'Download JPGs' };
const runExport = guarded(async () => {
  const path = `projects/${project.id}/export`, goal = project.print;
  exportTurn += 1;
  $('go').hidden = true;
  $('sizes').disabled = true;
  $('warnings').replaceChildren();
  $('progress').textContent = 'Starting…';
  try {
    await flush();
    await api(path, { method: 'POST' });
    while ($('exporting').open) {
      const job = await api(path).catch((e) => { if (e.status) throw e; return null; });
      if (!job) $('progress').textContent = 'No connection, trying again…';
      else if (job.state === 'none') await api(path, { method: 'POST' }); // the app was restarted: go on
      else
      if (job.state === 'running') $('progress').textContent = job.total && job.done === job.total ? 'Writing the file…' : `Preparing photos: ${job.done} of ${job.total}`;
      else {
        if (job.state !== 'ready') throw new Error(job.error || 'The export stopped');
        $('progress').textContent = READY[goal?.format || 'pixum'];
        showProblems(job.warnings.filter((w) => !w.known));
        $('downloads').replaceChildren(...job.files.map((f) => el('a', { className: 'primary button', href: `api/${path}${f}`, textContent: FILES[f] })));
        $('sizes').disabled = false;
        return;
      }
      await new Promise((done) => setTimeout(done, 700));
    }
  } catch (error) { $('progress').textContent = error.message; $('go').hidden = $('sizes').disabled = false; }
});

showHome();
