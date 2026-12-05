// Zero-dependency check of uploadFile against a stubbed fetch. Run: node scripts/check-upload.mjs
import assert from 'node:assert/strict';
import { api, uploadFile } from '../src/api.js';

const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const file = new File([new Uint8Array([0, 1, 2, 3, 4, 5, 6, 7, 8, 9])], 'ten.bin');
const client = api('/api/t');

// Stub server: `status` and `put` are per-scenario handlers; every call is logged.
function stub({ status, put }) {
  const log = { puts: [], calls: [] };
  globalThis.fetch = async (url, init = {}) => {
    const u = new URL(url, 'http://x');
    log.calls.push(u.pathname);
    if (u.pathname.endsWith('/upload/start')) return json({ id: 'fresh' });
    if (u.pathname.endsWith('/upload/status')) return status(u);
    if (u.pathname.endsWith('/upload/put')) {
      const offset = Number(u.searchParams.get('offset'));
      const len = init.body.size;
      log.puts.push([offset, offset + len]);
      return put(offset, len);
    }
    if (u.pathname.endsWith('/upload/finish')) return json({ ok: true });
    return json({ error: 'nope' }, 404);
  };
  return log;
}
const okPut = (offset, len) => json({ received: offset + len });

// (a) resume: server already has 4 of 10, only bytes 4..10 are sent
{
  const log = stub({ status: () => json({ received: 4, size: 10, done: false }), put: okPut });
  const ids = [];
  const res = await uploadFile(client, file, { uploadId: 'old', pieceSize: 3, onUploadId: (i) => ids.push(i) });
  assert.deepEqual(log.puts, [[4, 7], [7, 10]]);
  assert.ok(!log.calls.some((c) => c.endsWith('/upload/start')));
  assert.deepEqual(ids, ['old']);
  assert.deepEqual(res, { ok: true });
  console.log('ok  resume sends only bytes 4..10:', JSON.stringify(log.puts));
}

// (a2) status says done: straight to finish, nothing sent
{
  const log = stub({ status: () => json({ received: 10, size: 10, done: true }), put: okPut });
  await uploadFile(client, file, { uploadId: 'old' });
  assert.deepEqual(log.puts, []);
  assert.equal(log.calls.at(-1), '/api/t/upload/finish');
  console.log('ok  done upload goes straight to finish');
}

// (a3) status 404: fall back to a fresh start
{
  const log = stub({ status: () => json({ error: 'gone' }, 404), put: okPut });
  const ids = [];
  await uploadFile(client, file, { uploadId: 'old', pieceSize: 20, onUploadId: (i) => ids.push(i) });
  assert.ok(log.calls.some((c) => c.endsWith('/upload/start')));
  assert.deepEqual(log.puts, [[0, 10]]);
  assert.deepEqual(ids, ['fresh']);
  console.log('ok  missing upload falls back to a fresh start');
}

// (b) permanent errors throw at once, no retry, no back-off wait
for (const [code, body] of [[415, { error: 'Only PDF' }], [413, { error: 'Too big' }], [404, { error: 'gone' }], [400, { error: 'Bad request' }]]) {
  const log = stub({ status: () => json({}), put: () => json(body, code) });
  const t0 = Date.now();
  const retries = [];
  await assert.rejects(uploadFile(client, file, { pieceSize: 3, onRetry: (n) => retries.push(n) }), (e) => e.status === code);
  assert.equal(log.puts.length, 1);
  assert.deepEqual(retries, []);
  assert.ok(Date.now() - t0 < 500, 'should not wait');
  console.log(`ok  ${code} throws immediately (${Date.now() - t0} ms, 1 put)`);
}

// (c) transient failure still retries, and onRetry is called before the wait
{
  let n = 0;
  const log = stub({ status: () => json({ received: 0 }), put: (o, l) => (n++ === 0 ? json({ error: 'boom' }, 500) : okPut(o, l)) });
  const retries = [];
  await uploadFile(client, file, { pieceSize: 20, onRetry: (a, e) => retries.push([a, e.status]) });
  assert.deepEqual(retries, [[1, 500]]);
  assert.equal(log.puts.length, 2);
  console.log('ok  500 retries once with onRetry(1, err)');
}

// 400 that carries `received` is an offset problem, not permanent: it resyncs and retries
{
  let n = 0;
  const log = stub({ status: () => json({ received: 0 }), put: (o, l) => (n++ === 0 ? json({ error: 'Wrong offset', received: 0 }, 400) : okPut(o, l)) });
  await uploadFile(client, file, { pieceSize: 20 });
  assert.equal(log.puts.length, 2);
  console.log('ok  400 with received is retried');
}
