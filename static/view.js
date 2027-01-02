/* The shared page: shows an album and takes comments. Everything it gets is in server.py, `seen`. */
import { artist, el } from './draw.js';

const $ = (id) => document.getElementById(id);
let album, boxes = [];
const { sheetSize, order, label, drawSheet, artwork, pageOf } = artist({
  album: () => album, resized: () => redraw(),
  source: (asset, size) => `${artwork(asset) ? 'art' : 'photo'}/${asset}?size=${size}&v=${album.rev}`,
});
async function get(path, options) {
  const reply = await fetch(path, options).catch(() => { throw new Error('No connection. Try again later.'); });
  const body = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'That did not work');
  return body;
}
const title = (k) => (k === 'cover' ? 'Cover' : `Page${label(k).includes('–') ? 's' : ''} ${label(k)}`);
const size = (k) => { const { w, h } = sheetSize(k); return Math.min($('pages').clientWidth / w, Math.max(300, innerHeight * 0.85) / h); };
function paint(box) {
  const { w, h } = sheetSize(box.k), s = size(box.k);
  Object.assign(box.paper.style, { width: `${w * s}px`, height: `${h * s}px` });
  if (box.near) box.paper.replaceChildren(drawSheet(box.k, s, 'preview'));
}
let waiting;
function redraw() { clearTimeout(waiting); waiting = setTimeout(() => boxes.forEach(paint), 100); }
function list(box) {
  box.notes.replaceChildren(...album.comments.filter((n) => pageOf(n) === box.k).map((n) => el('div', { className: `note${n.done ? ' done' : ''}` },
    el('strong', { textContent: n.name || 'Someone' }), el('small', { textContent: ` ${new Date(n.at * 1000).toLocaleString()}${n.done ? ', done' : ''}` }), el('p', { textContent: n.text }))));
}
let myName = '';
function form(box) {
  const name = el('input', { placeholder: 'Your name', ariaLabel: 'Your name', maxLength: 60 });
  const text = el('textarea', { placeholder: 'Your comment', ariaLabel: 'Your comment', maxLength: 2000, required: true });
  const send = el('button', { className: 'primary', textContent: 'Send' }), said = el('span');
  said.setAttribute('role', 'status');
  name.value = myName;
  return el('form', { onsubmit: async (e) => {
    e.preventDefault();
    send.disabled = true;
    myName = name.value.trim();
    try {
      album.comments = await get('comments', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ page: box.k, name: myName, text: text.value }) });
      text.value = '';
      said.textContent = 'Sent';
      boxes.forEach(list);
    } catch (error) { said.textContent = error.message; } finally { send.disabled = false; }
  } }, name, text, el('div', {}, send, said));
}
try {
  album = await get('album');
  document.title = album.name;
  $('name').textContent = album.name;
  for (const s of Object.values(album.spreads)) s.items = s.items.filter((i) => i.type !== 'photo' || i.asset);
  const watch = new IntersectionObserver((seen) => {
    for (const { target, isIntersecting } of seen) {
      const box = boxes.find((b) => b.paper === target);
      if (isIntersecting && !box.near) { box.near = true; paint(box); }
    }
  }, { rootMargin: '800px' });
  boxes = order().map((k) => {
    const box = { k, paper: el('div', { className: 'paper' }), notes: el('div') };
    const add = el('details', {}, el('summary', { textContent: 'Comment on this' }));
    add.ontoggle = () => { if (add.open && !add.querySelector('form')) { add.append(form(box)); add.querySelector(myName ? 'textarea' : 'input').focus(); } };
    $('pages').append(el('section', {}, el('h2', { textContent: title(k) }), box.paper, box.notes, add));
    return box;
  });
  boxes.forEach((box) => { paint(box); list(box); watch.observe(box.paper); });
  let width = innerWidth;
  addEventListener('resize', () => { if (innerWidth !== width) { width = innerWidth; redraw(); } });
} catch (error) { $('name').textContent = error.message; }
