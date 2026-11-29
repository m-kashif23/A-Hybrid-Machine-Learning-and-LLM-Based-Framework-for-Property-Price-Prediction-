// One place for every call to the backend. Errors are normalised to ApiError with a message that is safe to show.

export class ApiError extends Error {
  constructor(message, { status = 0, code = "error", field = null, retryAfter = null } = {}) {
    super(message);
    this.status = status; this.code = code; this.field = field; this.retryAfter = retryAfter;
  }
}

async function parseError(response) {
  let body = null;
  try { body = await response.json(); } catch { /* not JSON */ }
  const error = body?.error || {};
  return new ApiError(error.message || `The server answered with status ${response.status}.`, {
    status: response.status, code: error.code || `http_${response.status}`, field: error.field || null,
    retryAfter: Number(response.headers.get("Retry-After")) || error.retry_after || null,
  });
}

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch (cause) {
    if (cause.name === "AbortError") throw cause;
    throw new ApiError("The Groundwork server could not be reached. Check that it is still running.", { code: "offline" });
  }
  if (!response.ok) throw await parseError(response);
  return response;
}

const cache = new Map();

/** GET JSON. Results that never change during a session (notebook outputs) are kept with `cached: true`. */
export async function get(path, { cached = false, signal } = {}) {
  if (cached && cache.has(path)) return cache.get(path);
  const promise = request(path, { signal }).then((r) => r.json());
  if (cached) {
    cache.set(path, promise);
    promise.catch(() => cache.delete(path));
  }
  return promise;
}

export async function post(path, body, { signal } = {}) {
  const response = await request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  return response.json();
}

/** Query string from an object, skipping empty values. */
export function query(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "" && value !== false) search.set(key, value);
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

/** Wait until the artefacts are loaded; `onTick(health)` is called on every poll. */
export async function whenReady(onTick, signal) {
  for (;;) {
    const health = await get("/api/health", { signal });
    onTick?.(health);
    if (health.status !== "loading") return health;
    await new Promise((resolve) => setTimeout(resolve, 1200));
  }
}

/**
 * POST and read a server-sent event stream. `handlers` maps event names to callbacks.
 * Resolves when the stream ends; rejects with ApiError when the request itself is refused.
 */
export async function stream(path, body, handlers, signal) {
  const response = await request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      let event = "message", data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (data) handlers[event]?.(JSON.parse(data));
    }
  }
}
