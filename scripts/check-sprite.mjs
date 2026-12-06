// Zero-dependency check of the mascot sprite cache. Run: node scripts/check-sprite.mjs
import assert from 'node:assert/strict';
import { compose } from '../src/mascot/sprite.js';

const rows = (c) => Array.from({ length: 15 }, () => c.repeat(8));
const lantern = { name: 'Pip', rows: rows('a'), palette: { a: '#ffaa00', e: '#000000' }, eye: [2, 4], mouth: [3, 8] };
const pigeon = { name: 'Pip', rows: rows('b'), palette: { b: '#9aa7c7', e: '#000000' }, eye: [2, 4], mouth: [3, 8] };

const l = compose(lantern, 'open', 'smile');
const p = compose(pigeon, 'open', 'smile');
assert.notDeepEqual(l, p, 'same-name mascots must not share a drawing');
assert.ok(l.rects.some((r) => r.fill === '#ffaa00'));
assert.ok(p.rects.some((r) => r.fill === '#9aa7c7'));
assert.ok(!p.rects.some((r) => r.fill === '#ffaa00'));
assert.equal(compose(lantern, 'open', 'smile'), l, 'same def returns the cached object');
assert.equal(compose(pigeon, 'open', 'smile'), p);
assert.notEqual(compose(lantern, 'happy', 'grin'), l, 'different face is a different drawing');
console.log('check-sprite: ok');
