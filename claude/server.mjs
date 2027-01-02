#!/usr/bin/env node
/* Lets Claude work on albums: an MCP server that runs on the user's computer and talks to the app.
   It only uses the addresses under /claude, where the app decides what Claude may see and change.
   It needs nothing but Node. Claude starts it with ALBUM_URL and ALBUM_KEY in the environment. */
import { createInterface } from 'node:readline';
import { randomBytes } from 'node:crypto';
import { MARGIN, arrangements, focus } from '../static/layouts.js';
import { bledBox, faceMetrics, foldOf, pageArea, textZones } from '../static/geometry.js';

const FONTS = ['Arial', 'Calibri', 'Cambria', 'Comic Sans MS', 'Courier New', 'Georgia', 'Tahoma', 'Times New Roman', 'Trebuchet MS', 'Verdana'];
const MOST = 12; // photos on one page
const round = (v) => Math.round(v * 10) / 10;

/* ---------- The album app ---------- */
const base = `${(process.env.ALBUM_URL || '').trim().replace(/\/+$/, '')}/`;
async function ask(path, { method = 'GET', body } = {}) {
  let reply;
  try {
    reply = await fetch(new URL(`claude/albums${path}`, base), {
      method, signal: AbortSignal.timeout(120e3),
      headers: { authorization: `Bearer ${(process.env.ALBUM_KEY || '').trim()}`, ...(body && { 'content-type': 'application/json' }) },
      body: body ? JSON.stringify(body) : method === 'POST' ? '' : undefined });
  } catch (error) {
    throw new Error(`Cannot reach the album app at ${base}: ${error.cause?.code || error.message}`);
  }
  if (reply.ok) return reply;
  const text = await reply.text();
  let detail = '';
  try { detail = JSON.parse(text).detail; } catch { /* not from the app itself */ }
  if (Array.isArray(detail)) detail = detail.slice(0, 5).map((d) => `${d.loc?.slice(-2).join(' ')}: ${d.msg}`).join('; ');
  throw new Error(detail || `The album app answered ${reply.status}. Is there a proxy with a login in front of it?`);
}
async function askJson(path, options) {
  const reply = await ask(path, options);
  try { return await reply.json(); } catch { throw new Error(`There is no album app at ${base}, or a proxy with a login is in front of it`); }
}
async function picture(path) {
  const reply = await ask(path);
  return { type: 'image', data: Buffer.from(await reply.arrayBuffer()).toString('base64'), mimeType: reply.headers.get('content-type').split(';')[0] };
}

const known = new Map(); // album id: { at, facts, missing }; places and faces rarely change
async function open(id) {
  const album = await askJson(`/${encodeURIComponent(id)}`);
  let more = known.get(id);
  if (!more || Date.now() - more.at > 600e3) {
    more = { at: Date.now(), ...await askJson(`/${id}/facts`) };
    known.set(id, more);
  }
  const short = new Map(), info = new Map();
  for (const p of album.photos) short.set(p.id.slice(0, 8), (short.get(p.id.slice(0, 8)) || 0) + 1);
  for (const p of album.photos) {
    const now = more.facts[p.id] || {};
    info.set(p.id, { ...p, ...(now.w && now.h && { w: now.w, h: now.h }), faces: now.faces || [], lost: more.missing.includes(p.id),
      place: [now.city, now.country].filter(Boolean).join(', '), name: short.get(p.id.slice(0, 8)) > 1 ? p.id : p.id.slice(0, 8) });
  }
  for (const a of album.art) info.set(a.id, { ...a, faces: [], name: a.id, art: true });
  return { ...album, info };
}

/* ---------- Places in the book ---------- */
const keys = (album) => ['cover', ...Object.keys(album.spreads).filter((k) => k !== 'cover').sort((a, b) => a - b)];
const printed = (album, k, side) => k === 'cover' || (side === 'left' ? k !== '0' : Number(k) + 1 <= album.book.pages);
function label(album, k) {
  if (k === 'cover') return 'cover';
  return [Number(k), Number(k) + 1].filter((p) => p >= 1 && p <= album.book.pages).join('-');
}
/* '12', '12-13', 'front', 'back' or 'cover' -> which spread, and which side of it. */
function place(album, page) {
  const text = String(page).trim().toLowerCase().replace('–', '-').replace(/ ?cover$/, '') || 'cover';
  if (text === 'cover') return { key: 'cover', side: 'both' };
  if (text === 'front' || text === 'back') return { key: 'cover', side: text === 'front' ? 'right' : 'left' };
  const [, from, to] = text.match(/^(\d{1,3})(?:-(\d{1,3}))?$/) || [], n = Number(from);
  if (!from || n < 1 || n > album.book.pages) throw new Error(`There is no page “${page}”. Use 1 to ${album.book.pages}, two facing pages such as 2-3, front, back or cover`);
  if (to && (n % 2 || Number(to) !== n + 1 || n + 1 > album.book.pages)) throw new Error(`Pages ${text} do not face each other. An even page is on the left, with the next page on its right`);
  return { key: String(n - (n % 2)), side: to ? 'both' : n % 2 ? 'right' : 'left' };
}
const sheetOf = (album, k) => { const { w, h } = pageArea(album.book, k, 'both'); return { w, h }; };
const aspect = (p) => (p?.w && p?.h ? p.w / p.h : 1.5);
function frame(album, k, i) {
  return i.r % 360 || i.radius ? i : { ...i, ...bledBox(i, sheetOf(album, k), k === 'cover' ? 10 : 3) };
}
function whole(album, i) { // the full photo behind its frame, in mm
  const a = aspect(album.info.get(i.asset)), w = Math.max(i.w, i.h * a) * (i.zoom || 1);
  return { w, h: w / a };
}
function keepFaces(album, k, i) {
  const faces = album.info.get(i.asset)?.faces || [], f = frame(album, k, i), full = whole(album, f);
  return Object.assign(i, faces.length ? focus(faces, Math.min(1, f.w / full.w), Math.min(1, f.h / full.h)) : { fx: 0.5, fy: 0.5 });
}

/* What is wrong with a spread, as lines of text. `texts` is what the app found out about the texts. */
function problems(album, k, texts) {
  const found = [], size = sheetOf(album, k), fold = foldOf(album.book, k), { items } = album.spreads[k];
  const [x0, x1] = [printed(album, k, 'left') ? 0 : size.w / 2, printed(album, k, 'right') ? size.w : size.w / 2];
  const add = (i, text) => found.push(`${label(album, k)}: ${i.type} ${i.id} ${text}`);
  for (const i of items) {
    if (i.type === 'photo') {
      if (!i.asset) { add(i, 'is an empty frame, which will not be printed'); continue; }
      const p = album.info.get(i.asset);
      if (!p || p.lost) { add(i, 'shows a photo that is no longer in Noodle'); continue; }
      const f = frame(album, k, i), full = whole(album, f), dpi = p.w ? 25.4 * p.w / full.w : 0;
      if (dpi && dpi < 150) add(i, `prints at only ${Math.round(dpi)} dpi and may look blurry; make it smaller`);
      const faces = faceMetrics(p.faces, { ...f, r: i.r || 0, fx: i.fx ?? 0.5, fy: i.fy ?? 0.5 }, full, { x: x0, y: 0, w: x1 - x0, h: size.h }, fold);
      if (faces.some((n) => n.seen > 0.1 && n.seen < 0.85)) add(i, 'cuts off a face');
      if (faces.some((n) => n.fold)) add(i, 'has a face on the fold');
    } else if (i.type === 'text' && i.text.trim()) {
      const note = texts.find((t) => t.item === i.id);
      if (note?.full) add(i, 'does not fit in its box; make the box larger or the text smaller');
      if (note?.unknown) add(i, 'has characters that cannot be printed');
      if (i.r % 360) continue;
      for (const zone of textZones({ x: i.x, y: i.y, r: i.x + i.w, b: i.y + i.h }, size, fold, album.safe)) {
        add(i, { edge: `is less than ${album.safe} mm from the edge`, near: 'is too close to the fold', across: 'lies across the fold' }[zone]);
      }
      if (items.some((o) => o.type === 'photo' && o.asset && o.x < i.x + i.w && i.x < o.x + o.w && o.y < i.y + i.h && i.y < o.y + o.h)) add(i, 'lies on a photo; check that this is meant and readable');
    }
  }
  return found;
}

/* Change one spread of a copy, and tell how it is now. */
async function change(id, page, work) {
  const album = await open(id);
  if (!album.of) throw new Error('This is the user\'s own album, which you cannot change. Use make_copy and work on that');
  const { key, side } = place(album, page), said = work(album, album.spreads[key], key, side);
  await ask(`/${id}`, { method: 'PUT', body: { rev: album.rev, spreads: { [key]: album.spreads[key] } } });
  const wrong = problems(album, key, await askJson(`/${id}/texts`));
  return [said, describe(album, key), wrong.length ? `Problems:\n${wrong.join('\n')}` : 'No problems found on these pages.'].join('\n\n');
}

const PLAIN = { r: 0, zoom: 1, borderWidth: 0, radius: 0, opacity: 1, shadow: false, bold: false, italic: false, adjust: null, style: null, asset: null };
function describe(album, k) {
  const { w, h } = sheetOf(album, k), { items, background } = album.spreads[k], [lo, hi] = foldOf(album.book, k);
  const lines = items.map((i) => {
    const use = { photo: ['zoom', 'fx', 'fy', 'borderWidth', 'borderColor', 'radius', 'opacity', 'shadow'], shape: ['color', 'radius', 'opacity', 'shadow'],
      text: ['text', 'font', 'size', 'color', 'align', 'valign', 'bold', 'italic'] }[i.type];
    const more = Object.fromEntries(['r', ...use].filter((n) => i[n] !== undefined && i[n] !== PLAIN[n] && !(n === 'borderColor' && !i.borderWidth))
      .map((n) => [n, typeof i[n] === 'number' ? Math.round(i[n] * 100) / 100 : i[n]]));
    return `- ${i.type} ${i.id} x=${round(i.x)} y=${round(i.y)} w=${round(i.w)} h=${round(i.h)}${i.type === 'photo' ? ` photo=${album.info.get(i.asset)?.name || i.asset || 'none'}` : ''} ${JSON.stringify(more)}`;
  });
  const fold = k === 'cover' ? `back 0-${round(lo)}, spine ${round(lo)}-${round(hi)}, front ${round(hi)}-${round(w)}` : `fold at x=${round(lo)}${printed(album, k, 'left') ? '' : '; the left half is not printed'}${printed(album, k, 'right') ? '' : '; the right half is not printed'}`;
  const paper = [background.left && `left ${background.left}`, background.right && `right ${background.right}`, Object.keys(background.images || {}).length && 'with a picture'].filter(Boolean).join(', ');
  return [`Pages ${label(album, k)}: ${round(w)} x ${round(h)} mm, ${fold}. Background: ${paper || 'white'}. Items, from back to front:`, ...(lines.length ? lines : ['(empty)'])].join('\n');
}
const usage = (album) => {
  const used = new Map();
  for (const k of keys(album)) for (const i of album.spreads[k].items) if (i.asset) used.set(i.asset, [...(used.get(i.asset) || []), label(album, k)]);
  return used;
};
function find(album, name) {
  const all = album.photos.filter((p) => p.id.startsWith(String(name).toLowerCase()));
  if (String(name).length < 8 || all.length !== 1) throw new Error(`There is no photo “${name}” in this album. list_photos gives their ids`);
  return all[0].id;
}

/* ---------- Tools ---------- */
const album = { type: 'string', description: 'Id of the album, from list_albums or make_copy' };
const page = { type: 'string', description: 'A page number such as "12", two facing pages such as "12-13", or "front", "back" or "cover"' };
const mm = (description) => ({ type: 'number', description });
const BOX = { x: mm('mm from the left edge of the two pages together'), y: mm('mm from the top'), w: mm('Width in mm'), h: mm('Height in mm') };
const TEXT = {
  text: { type: 'string' }, font: { type: 'string', enum: FONTS }, size: { type: 'integer', minimum: 4, maximum: 400, description: 'Points' },
  color: { type: 'string', description: 'Like #1a2b3c' }, align: { type: 'string', enum: ['left', 'center', 'right'] },
  valign: { type: 'string', enum: ['top', 'middle', 'bottom'] }, bold: { type: 'boolean' }, italic: { type: 'boolean' } };
const pick = (from, names) => Object.fromEntries(names.filter((n) => from[n] !== undefined && from[n] !== null).map((n) => [n, from[n]]));

const TOOLS = {
  list_albums: {
    title: 'List albums', about: 'The albums that the user switched on for Claude. Start here.', read: true, input: {},
    async run() {
      const all = await askJson('');
      if (!all.length) return 'No album is switched on. The user can open an album in the app, click Claude and switch on “Let Claude work on this album”.';
      return all.map((a) => `${a.id} “${a.name}”, ${a.pages} pages, ${a.of ? `your copy of ${a.of}: you can change it` : 'the user\'s own: read only'}, ${a.photos ? 'you may see its photos' : 'photos are not shared: you cannot see them'}`).join('\n');
    } },
  read_album: {
    title: 'Read an album', read: true, input: { album, pages: { type: 'array', items: page, maxItems: 10, description: 'Leave out for an overview of the whole book; give pages to get every item on them with its place' } }, needs: ['album'],
    about: 'An overview of a book, or all items on some of its pages.',
    async run(args) {
      const a = await open(args.album);
      if (args.pages?.length) return [...new Set(args.pages.map((p) => place(a, p).key))].map((k) => describe(a, k)).join('\n\n');
      const used = usage(a), unused = a.photos.filter((p) => !used.has(p.id)).length;
      return [`“${a.name}”: ${a.book.pages} pages of ${round(a.book.width)} x ${round(a.book.height)} mm. ${a.photos.length} photos, of which ${unused} not used yet. ${a.of ? 'This is your copy.' : 'This is the user\'s own album: read only.'}`,
        ...keys(a).map((k) => {
          const { items } = a.spreads[k], count = items.filter((i) => i.type === 'photo').length, texts = items.filter((i) => i.type === 'text').map((i) => JSON.stringify(i.text.slice(0, 80)));
          return `${label(a, k)}: ${count} photo${count === 1 ? '' : 's'}${texts.length ? `, texts ${texts.join(', ')}` : ''}${items.length ? '' : ' (empty)'}`;
        })].join('\n');
    } },
  list_photos: {
    title: 'List photos', read: true, needs: ['album'],
    input: { album, unused_only: { type: 'boolean' }, start: { type: 'integer', minimum: 0, description: 'Skip this many; 200 are given at a time' } },
    about: 'The photos that belong to an album, oldest first: id, date, place, size and on which pages they are. You can only use these.',
    async run(args) {
      const a = await open(args.album), used = usage(a), from = args.start || 0;
      const all = a.photos.filter((p) => !args.unused_only || !used.has(p.id)).sort((p, q) => (p.taken || '').localeCompare(q.taken || ''));
      const lines = all.slice(from, from + 200).map(({ id }) => {
        const p = a.info.get(id);
        return [p.name, (p.taken || 'no date').slice(0, 16).replace('T', ' '), p.place || 'no place', p.w ? `${p.w}x${p.h}` : 'size not known', p.lost ? 'NO LONGER IN NOODLE' : used.has(id) ? `on ${used.get(id).join(', ')}` : 'not used'].join(' | ');
      });
      return [`${all.length} photos${all.length > from + 200 ? `; ask again with start=${from + 200} for more` : ''}`, ...lines].join('\n');
    } },
  check_album: {
    title: 'Check an album', read: true, input: { album }, needs: ['album'],
    about: 'Everything that may go wrong in print: cut-off faces, blurry photos, texts that do not fit or are too close to the edge, empty frames and empty pages.',
    async run(args) {
      const a = await open(args.album), texts = await askJson(`/${a.id}/texts`);
      const found = keys(a).flatMap((k) => (a.spreads[k].items.length ? problems(a, k, texts) : [`${label(a, k)}: empty`]));
      return found.length ? found.join('\n') : 'No problems found.';
    } },
  view_page: {
    title: 'Look at a page', read: true, input: { album, page }, needs: ['album', 'page'],
    about: 'A small picture of two facing pages or the cover. Only if the user shares photos of this album. Use it to judge your work.',
    async run(args) {
      const a = await open(args.album), { key } = place(a, args.page);
      return [{ type: 'text', text: `Pages ${label(a, key)}` }, await picture(`/${a.id}/pages/${key}`)];
    } },
  view_photos: {
    title: 'Look at photos', read: true, needs: ['album', 'photos'],
    input: { album, photos: { type: 'array', items: { type: 'string' }, minItems: 1, maxItems: 20, description: 'Ids from list_photos' } },
    about: 'Small versions of up to 20 photos. Only if the user shares photos of this album.',
    async run(args) {
      const a = await open(args.album), content = [];
      for (const id of args.photos.slice(0, 20).map((n) => find(a, n))) content.push({ type: 'text', text: a.info.get(id).name }, await picture(`/${a.id}/photos/${id}`));
      return content;
    } },
  make_copy: {
    title: 'Make a copy to work on', input: { album }, needs: ['album'],
    about: 'Copies the user\'s album. You can only change copies. If list_albums shows a copy that you can go on with, use that one instead.',
    async run(args) { return `Your copy has the id ${(await askJson(`/${encodeURIComponent(args.album)}/copy`, { method: 'POST' })).id}`; } },
  arrange_page: {
    title: 'Arrange photos on a page', needs: ['album', 'page'],
    about: 'Puts photos on a page in a layout that fits their shapes, and keeps faces in view. They replace the photos that are there; texts stay where they are. Without `photos` it arranges the ones already there. Prefer this to placing photos by the millimetre.',
    input: { album, page, photos: { type: 'array', items: { type: 'string' }, minItems: 1, maxItems: MOST, description: 'Ids from list_photos, in reading order' },
      layout: { type: 'integer', minimum: 1, description: '1 is the best layout, 2 the next, and so on' }, space_above: mm('Keep this many mm free at the top, for a title'), space_below: mm('Keep this many mm free at the bottom, for a caption') },
    run: (args) => change(args.album, args.page, (a, spread, key, side) => {
      for (const s of side === 'both' ? ['left', 'right'] : [side]) if (!printed(a, key, s)) throw new Error('That is the inside of the cover, which is not printed');
      const space = pageArea(a.book, key, side), middle = (i) => i.x + i.w / 2;
      const here = spread.items.filter((i) => i.type === 'photo' && !a.info.get(i.asset)?.art && middle(i) >= space.x && middle(i) < space.x + space.w + 0.01);
      const ids = args.photos?.length ? [...new Set(args.photos.map((n) => find(a, n)))] : here.filter((i) => a.info.has(i.asset)).map((i) => i.asset);
      if (!ids.length) throw new Error('There are no photos on this page yet, so name the ones to put here');
      if (ids.length > MOST) throw new Error(`Put at most ${MOST} photos on a page`);
      const top = Math.max(0, args.space_above || 0), room = { w: space.w - 2 * MARGIN, h: space.h - 2 * MARGIN - top - Math.max(0, args.space_below || 0) };
      const all = room.h > 10 ? arrangements(ids.map((id) => { const p = a.info.get(id); return { ratio: aspect(p), w: p.w, h: p.h }; }), room.w, room.h) : [];
      if (!all.length) throw new Error('These photos do not fit in that space. Use fewer photos or leave less space free');
      const n = Math.min(args.layout || 1, all.length), photos = ids.map((id, at) => {
        const box = all[n - 1].boxes[at], old = here.find((i) => i.asset === id);
        return keepFaces(a, key, { ...(old || { id: randomBytes(8).toString('hex'), type: 'photo' }), asset: id, zoom: 1, r: 0,
          x: round(space.x + MARGIN + box.x), y: round(space.y + MARGIN + top + box.y), w: round(box.w), h: round(box.h) });
      });
      const rest = spread.items.filter((i) => !here.includes(i)), at = rest.findIndex((i) => i.type === 'text');
      rest.splice(at < 0 ? rest.length : at, 0, ...photos);
      spread.items = rest;
      const gone = here.filter((i) => i.asset && !ids.includes(i.asset)).map((i) => a.info.get(i.asset)?.name || i.asset);
      return `Done, with layout ${n} of ${all.length}.${gone.length ? ` Taken off this page: ${gone.join(', ')}.` : ''}`;
    }) },
  add_text: {
    title: 'Add a text', input: { album, page, ...BOX, ...TEXT }, needs: ['album', 'page', 'text', 'x', 'y', 'w', 'h'],
    about: 'Adds a text in a box. Keep it away from the edges and the fold.',
    run: (args) => change(args.album, args.page, (a, spread) => {
      const id = randomBytes(8).toString('hex');
      spread.items.push({ id, type: 'text', ...pick(args, [...Object.keys(BOX), ...Object.keys(TEXT)]) });
      return `Added text ${id}.`;
    }) },
  change_item: {
    title: 'Change an item', needs: ['album', 'page', 'item'],
    about: 'Moves, resizes, crops, swaps, rewrites or removes one photo, text or colour block. Give only what changes.',
    input: { album, page, item: { type: 'string', description: 'Id of the item, from read_album' }, remove: { type: 'boolean' }, ...BOX, r: mm('Turn, in degrees'),
      photo: { type: 'string', description: 'Show this photo in the frame instead' }, zoom: { type: 'number', minimum: 1, maximum: 10, description: 'Crop: 1 shows as much as fits' },
      fx: { type: 'number', minimum: 0, maximum: 1, description: 'Crop: 0 shows the left part of the photo, 1 the right' }, fy: { type: 'number', minimum: 0, maximum: 1, description: 'Crop: 0 shows the top, 1 the bottom' }, ...TEXT },
    run: (args) => change(args.album, args.page, (a, spread, key) => {
      const i = spread.items.find((n) => n.id === args.item);
      if (!i) throw new Error(`Item “${args.item}” is not on these pages`);
      if (args.remove) { spread.items = spread.items.filter((n) => n !== i); return `Removed ${i.type} ${i.id}.`; }
      const own = { photo: ['zoom', 'fx', 'fy'], text: Object.keys(TEXT), shape: ['color'] }[i.type], values = pick(args, [...Object.keys(BOX), 'r', ...own]);
      if (args.photo && i.type === 'photo') i.asset = find(a, args.photo);
      else if (!Object.keys(values).length) throw new Error(`Nothing to change. For a ${i.type} you can give: ${['x', 'y', 'w', 'h', 'r', ...own, ...(i.type === 'photo' ? ['photo'] : [])].join(', ')}`);
      Object.assign(i, values);
      if (i.type === 'text' && own.some((n) => n !== 'text' && n !== 'valign' && n in values)) i.style = null; // no longer the shared look
      if (i.type === 'photo' && i.asset && args.fx === undefined && args.fy === undefined && ['photo', 'w', 'h', 'zoom'].some((n) => args[n] !== undefined)) keepFaces(a, key, i);
      return `Changed ${i.type} ${i.id}.`;
    }) },
};

/* ---------- MCP: one JSON message on every line ---------- */
const MODERN = '2026-07-28', OLD = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'];
const SERVER = { name: 'album-maker', version: '1.0.0' }, META = 'io.modelcontextprotocol/';
const INSTRUCTIONS = 'Helps the user design a photo book. Read the album and, if photos are shared, look at the pages and photos before you judge them. '
  + 'Work in a copy (make_copy), prefer arrange_page over exact positions, and look at the result or the listed problems after each change. '
  + 'Do not guess what is in a photo that you have not seen. At the end run check_album and tell the user to open the copy in the app, compare it and check it before they order.';
const list = () => Object.entries(TOOLS).map(([name, t]) => ({ name, title: t.title, description: t.about,
  inputSchema: { type: 'object', properties: t.input, required: t.needs || [], additionalProperties: false },
  annotations: { title: t.title, readOnlyHint: !!t.read, destructiveHint: false, openWorldHint: false } }));

async function call({ name, arguments: args = {} } = {}) {
  const tool = Object.hasOwn(TOOLS, name) && TOOLS[name];
  if (!tool) throw Object.assign(new Error(`Unknown tool: ${name}`), { code: -32602 });
  try {
    const missing = (tool.needs || []).filter((n) => args[n] === undefined), extra = Object.keys(args).filter((n) => !Object.hasOwn(tool.input, n));
    if (missing.length || extra.length) throw new Error([missing.length && `Missing: ${missing.join(', ')}`, extra.length && `Not known: ${extra.join(', ')}`].filter(Boolean).join('. '));
    const made = await tool.run(args);
    return { content: typeof made === 'string' ? [{ type: 'text', text: made }] : made, isError: false };
  } catch (error) {
    return { content: [{ type: 'text', text: error.message }], isError: true };
  }
}
/* Changes wait for each other, because each one reads the album and writes it back. */
let busy = Promise.resolve();
async function answer({ method, params }) {
  const wish = params?._meta?.[`${META}protocolVersion`];
  if (wish && wish !== MODERN) throw Object.assign(new Error('Unsupported protocol version'), { code: -32022, data: { supported: [MODERN], requested: wish } });
  const full = (result, keep) => (wish ? { resultType: 'complete', ...result, ...(keep && { ttlMs: 3600e3, cacheScope: 'public' }), _meta: { [`${META}serverInfo`]: SERVER } } : result);
  if (method === 'initialize') return { protocolVersion: OLD.includes(params?.protocolVersion) ? params.protocolVersion : OLD[0], capabilities: { tools: {} }, serverInfo: SERVER, instructions: INSTRUCTIONS };
  if (method === 'server/discover' && wish) return full({ supportedVersions: [MODERN], capabilities: { tools: {} }, instructions: INSTRUCTIONS }, true);
  if (method === 'ping') return full({});
  if (method === 'tools/list') return full({ tools: list() }, true);
  if (method === 'tools/call') {
    const turn = busy.then(() => call(params));
    busy = turn.catch(() => {});
    return full(await turn);
  }
  throw Object.assign(new Error(`Method not found: ${method}`), { code: -32601 });
}
const send = (message) => process.stdout.write(`${JSON.stringify({ jsonrpc: '2.0', ...message })}\n`);
const stopped = new Set();
createInterface({ input: process.stdin }).on('line', async (line) => {
  if (!line.trim()) return;
  let message;
  try { message = JSON.parse(line); } catch { send({ id: null, error: { code: -32700, message: 'Parse error' } }); return; }
  if (message?.method === 'notifications/cancelled') stopped.add(message.params?.requestId);
  if (message?.id === undefined || message.id === null || !message.method) return; // nothing to answer
  let reply;
  try { reply = { result: await answer(message) }; } catch ({ code = -32603, message: text, data }) { reply = { error: { code, message: text, ...(data && { data }) } }; }
  if (!stopped.delete(message.id)) send({ id: message.id, ...reply });
}).on('close', () => busy.then(() => setImmediate(() => process.exit(0))));
