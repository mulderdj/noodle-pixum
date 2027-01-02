import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { ICONS } from '../static/icons.js';

const read = (name) => readFileSync(new URL(`../static/${name}`, import.meta.url), 'utf8');

test('every icon has a shape', () => {
  for (const [name, shape] of Object.entries(ICONS)) assert.match(shape, /^M[\d\sA-Za-z.,-]+$/, name);
  assert.equal(new Set(Object.values(ICONS)).size, Object.keys(ICONS).length);
});
test('every icon that is used exists', () => {
  const used = [...read('index.html').matchAll(/data-icon="(\w+)"/g), ...read('app.js').matchAll(/\b(?:icon|tool)\('(\w+)'/g)].map((m) => m[1]);
  assert.ok(used.length > 20, `${used.length} found`);
  for (const name of used) assert.ok(ICONS[name], name);
});
test('buttons with only an icon have a name', () => {
  const tools = read('index.html').match(/<button[^>]*class="tool"[^>]*>/g) || [];
  assert.ok(tools.length);
  for (const tag of tools) { assert.match(tag, /aria-label="[^"]+"/); assert.match(tag, /title="[^"]+"/); }
});
