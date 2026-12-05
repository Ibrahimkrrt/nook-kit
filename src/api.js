// Talking to an app's back end. Every app's routes live under /api/<app-id>/.

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function handle(r) {
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(data.error || `HTTP ${r.status}`, r.status);
  return data;
}

export async function getJSON(path, { signal } = {}) {
  return handle(await fetch(path, { signal, credentials: 'same-origin' }));
}

export async function postJSON(path, body = {}, { signal } = {}) {
  return handle(await fetch(path, {
    method: 'POST',
    signal,
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }));
}

/** api('/api/burrow') → { get('/docs'), post('/upload', {...}) } */
export function api(base) {
  return {
    get: (p, o) => getJSON(base + p, o),
    post: (p, b, o) => postJSON(base + p, b, o),
    url: (p) => base + p,
  };
}

/** Read a File as base64 (no data: prefix). The hub only takes JSON, so uploads travel this way. */
export function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(',')[1] || '');
    r.onerror = () => reject(new Error(`could not read ${file.name}`));
    r.readAsDataURL(file);
  });
}

function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(signal.reason ?? new DOMException('Aborted', 'AbortError'));
    const t = setTimeout(() => { signal?.removeEventListener('abort', onAbort); resolve(); }, ms);
    const onAbort = () => { clearTimeout(t); reject(signal.reason ?? new DOMException('Aborted', 'AbortError')); };
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

/** Send one File to an app's resumable upload routes, in raw pieces. Resolves with the finish response. */
export async function uploadFile(client, file, { device = '', onProgress, signal, pieceSize = 8 * 1024 * 1024, retries = 5 } = {}) {
  if (signal?.aborted) throw signal.reason ?? new DOMException('Aborted', 'AbortError');
  const { id } = await client.post('/upload/start', { name: file.name, size: file.size, device }, { signal });
  let offset = 0;
  let failures = 0;
  onProgress?.(0, file.size);
  while (offset < file.size) {
    try {
      const r = await fetch(client.url('/upload/put?id=' + encodeURIComponent(id) + '&offset=' + offset), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/octet-stream' },
        body: file.slice(offset, offset + pieceSize),
        signal,
      });
      const data = await handle(r);
      offset = Number.isFinite(data.received) ? data.received : Math.min(offset + pieceSize, file.size);
      failures = 0;
      onProgress?.(offset, file.size);
    } catch (err) {
      if (signal?.aborted) {
        await client.post('/upload/cancel', { id }).catch(() => {});
        throw err;
      }
      if (++failures > retries) throw err;
      await sleep(1000 * 2 ** (failures - 1), signal).catch(async (e) => {
        await client.post('/upload/cancel', { id }).catch(() => {});
        throw e;
      });
      try {
        const st = await client.get('/upload/status?id=' + encodeURIComponent(id), { signal });
        if (Number.isFinite(st.received)) offset = st.received;
      } catch (e2) {
        if (signal?.aborted) {
          await client.post('/upload/cancel', { id }).catch(() => {});
          throw e2;
        }
        // status failed too: the next put will fail or succeed and count against the streak
      }
    }
  }
  return client.post('/upload/finish', { id }, { signal });
}

/** localStorage that never throws (private windows, blocked storage…). */
export const store = {
  get(key, fallback) {
    try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(key, value); } catch { /* ignore */ }
  },
};
