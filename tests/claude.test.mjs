import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { createInterface } from 'node:readline';
import { after, before, test } from 'node:test';

const [WIDE, TALL, MINE, COPY] = ['a', 'b', 'c', 'd'].map((c) => `${c.repeat(8)}-0000-4000-8000-000000000000`);
const album = (id, of) => ({ id, of, name: 'Trip', rev: 1, safe: 5, art: [], work: true, photos: [
  { id: WIDE, w: 4000, h: 3000, taken: '2026-05-01T10:00:00' }, { id: TALL, w: 3000, h: 4000, taken: '2026-05-02T10:00:00' }],
  book: { pages: 2, width: 200, height: 200, coverWidth: 410, coverHeight: 200 },
  spreads: Object.fromEntries(['cover', '0', '2'].map((k) => [k, { background: { left: null, right: null, images: {} }, items: [] }])) });
const albums = { [MINE]: album(MINE, null), [COPY]: album(COPY, MINE) };
let server, program, lines, next = 1;

before(async () => {
  server = createServer(async (request, reply) => {
    let body = '';
    for await (const part of request) body += part;
    const [, , , id, what] = request.url.split('/');
    const send = (status, data) => reply.writeHead(status, { 'content-type': 'application/json' }).end(JSON.stringify(data));
    if (request.headers.authorization !== 'Bearer key') return send(401, { detail: 'Wrong key' });
    if (what === 'facts') return send(200, { missing: [], facts: { [TALL]: { w: 3000, h: 4000, faces: [[0.4, 0.05, 0.6, 0.2]], city: 'Rome', country: 'Italy' } } });
    if (what === 'texts') return send(200, []);
    if (what) return send(403, { detail: 'Photos are not shared' });
    if (request.method === 'PUT') { Object.assign(albums[id].spreads, JSON.parse(body).spreads); albums[id].rev += 1; }
    return send(200, albums[id]);
  }).listen(0, '127.0.0.1');
  await new Promise((done) => { server.on('listening', done); });
  program = spawn(process.execPath, ['claude/server.mjs'], { env: { ...process.env, ALBUM_URL: `http://127.0.0.1:${server.address().port}`, ALBUM_KEY: 'key' }, stdio: ['pipe', 'pipe', 'inherit'] });
  lines = createInterface({ input: program.stdout })[Symbol.asyncIterator]();
});
after(() => { program.kill(); server.close(); });
async function ask(method, params) {
  program.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id: next++, method, params })}\n`);
  return JSON.parse((await lines.next()).value);
}
const use = async (name, args) => (await ask('tools/call', { name, arguments: args })).result;

test('it speaks the old and the new version of MCP', async () => {
  assert.equal((await ask('initialize', { protocolVersion: '2025-06-18' })).result.protocolVersion, '2025-06-18');
  assert.ok((await ask('tools/list')).result.tools.length > 8);
  const _meta = { 'io.modelcontextprotocol/protocolVersion': '2026-07-28' };
  assert.deepEqual((await ask('server/discover', { _meta })).result.supportedVersions, ['2026-07-28']);
  assert.equal((await ask('tools/list', { _meta })).result.resultType, 'complete');
  _meta['io.modelcontextprotocol/protocolVersion'] = '1900-01-01';
  assert.equal((await ask('tools/list', { _meta })).error.code, -32022);
  assert.equal((await ask('nothing')).error.code, -32601);
});
test('it arranges photos in a copy only, and keeps what was there', async () => {
  const no = await use('arrange_page', { album: MINE, page: '1', photos: ['aaaaaaaa'] });
  assert.ok(no.isError && /make_copy/.test(no.content[0].text));
  assert.ok(!(await use('add_text', { album: COPY, page: '2', text: 'Rome', x: 20, y: 15, w: 100, h: 10 })).isError);
  const done = await use('arrange_page', { album: COPY, page: '2', photos: ['aaaaaaaa', 'bbbbbbbb'], space_above: 20 });
  assert.ok(!done.isError && /No problems/.test(done.content[0].text), done.content[0].text);
  const { items } = albums[COPY].spreads[2];
  assert.deepEqual(items.map((i) => i.type), ['photo', 'photo', 'text']);
  assert.ok(items.slice(0, 2).every((i) => i.x >= 12 && i.y >= 32 && i.x + i.w <= 188.1 && i.y + i.h <= 188.1));
  await use('change_item', { album: COPY, page: '2', item: items[0].id, photo: 'bbbbbbbb' });
  assert.ok(albums[COPY].spreads[2].items[0].fy < 0.3); // the face is at the top
  await use('change_item', { album: COPY, page: '2', item: items[1].id, remove: true });
  assert.equal(albums[COPY].spreads[2].items.length, 2);
  assert.equal(albums[MINE].rev, 1);
});
test('it explains what is wrong', async () => {
  for (const [name, args, text] of [
    ['arrange_page', { album: COPY, page: '3', photos: ['aaaaaaaa'] }, /no page/], ['arrange_page', { album: COPY, page: '1-2', photos: ['aaaaaaaa'] }, /face each other/],
    ['arrange_page', { album: COPY, page: '1', photos: ['ffffffff'] }, /no photo/], ['add_text', { album: COPY, page: '1' }, /Missing: text/],
    ['view_page', { album: COPY, page: 'front' }, /not shared/], ['read_album', { album: COPY, pagina: 1 }, /Not known: pagina/]]) {
    const { isError, content } = await use(name, args);
    assert.ok(isError && text.test(content[0].text), content[0].text);
  }
});
