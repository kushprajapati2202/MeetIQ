// Helpers for the backend's AI endpoints.

// The server wants the access token (SMARTMOM_TOKEN): App shows the sign-in page.
const authRequired = (res) => {
  if (res.status === 401) window.dispatchEvent(new Event('smartmom:auth-required'));
};

// POST `body` to an NDJSON streaming endpoint and call onEvent for each event.
// Resolves when the stream ends; rejects on HTTP errors and on {type:"error"}.
// With body === null the stream is read with GET (following a background job).
export async function streamEvents(url, body, onEvent, signal) {
  const res = await fetch(url, body === null ? { signal } : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
    signal
  });
  authRequired(res);
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      detail = (await res.json()).detail || detail;
    } catch (e) {
      /* not JSON */
    }
    throw new Error(detail);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  const handle = (line) => {
    if (!line.trim()) return;
    const event = JSON.parse(line);
    if (event.type === 'error') throw new Error(event.detail || 'AI request failed');
    onEvent(event);
  };

  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let newline;
    while ((newline = buffer.indexOf('\n')) !== -1) {
      handle(buffer.slice(0, newline));
      buffer = buffer.slice(newline + 1);
    }
  }
  handle(buffer);
}

// Collect the streamed tokens into text, reporting the text so far.
export async function streamText(url, body, onText, signal) {
  let text = '';
  await streamEvents(url, body, (e) => {
    if (e.type === 'token') {
      text += e.text;
      onText(text);
    }
  }, signal);
  return text;
}

export async function jsonFetch(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    headers: options.body ? { 'Content-Type': 'application/json', ...(options.headers || {}) } : options.headers
  });
  authRequired(res);
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      detail = (await res.json()).detail || detail;
    } catch (e) {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
}

// Follow a background job's events (replayed from its start) until it ends.
export const followJob = (jobId, onEvent, signal) => streamEvents(`/api/jobs/${jobId}/events`, null, onEvent, signal);

// Local calendar day as YYYY-MM-DD (toISOString would give the UTC day).
export const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

export const stamp = (t) => {
  const total = Math.max(0, Math.floor(t || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
};

// "12:34" or "1:02:03" -> seconds
export const parseStamp = (value) => {
  const parts = value.split(':').map(Number);
  if (parts.some(Number.isNaN)) return null;
  return parts.length === 3 ? parts[0] * 3600 + parts[1] * 60 + parts[2] : parts[0] * 60 + parts[1];
};
