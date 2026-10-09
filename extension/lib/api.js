// Shared TanayOS API helpers (used by the service worker and the side panel).
// Extension pages + the service worker are exempt from CORS for origins listed in host_permissions.

export const API = "http://127.0.0.1:4200";
export const WS_URL = "ws://127.0.0.1:4200/ws";
export const UI = "http://127.0.0.1:4100";

export class ApiError extends Error {
  constructor(status, message, body) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

/** True when TanayOS isn't reachable at all (connection refused / timeout), as opposed to an HTTP error. */
export const isOffline = (err) => !(err instanceof ApiError);

export async function api(path, { method = "GET", body, timeout = 8000 } = {}) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeout);
  let res;
  try {
    res = await fetch(API + "/api" + path, {
      method,
      headers: body !== undefined ? { "content-type": "application/json" } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
      cache: "no-store",
    });
  } finally {
    clearTimeout(t);
  }
  let data = null;
  const text = await res.text();
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data && typeof data === "object" ? data.detail : data;
    throw new ApiError(res.status, typeof detail === "string" ? detail : `HTTP ${res.status}`, data);
  }
  return data;
}

/** Only http(s) pages can be TanayOS projects (skip chrome://, file://, the web store, ...). */
export function pageOrigin(url) {
  try {
    const u = new URL(url);
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    return u.origin;
  } catch {
    return null;
  }
}

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "0.0.0.0", "[::1]", "::1"]);

/**
 * scheme://host[:port] of an http(s) page, normalized like the server does (localhost == 127.0.0.1, default
 * ports dropped, lowercase host). Never includes a path, query or hash. null for non-web pages.
 */
export function normOrigin(url) {
  try {
    const u = new URL(url);
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    const host = LOCAL_HOSTS.has(u.hostname.toLowerCase()) ? "localhost" : u.hostname.toLowerCase().replace(/\.$/, "");
    return `${u.protocol}//${host}${u.port ? ":" + u.port : ""}`;
  } catch {
    return null;
  }
}

/** origin + path of a page (no query / hash): what dev-server status/ensure need, nothing more. */
export function originAndPath(url) {
  try {
    const u = new URL(url);
    return u.origin + u.pathname;
  } catch {
    return null;
  }
}

/** GET /api/review/origins → Map(origin → [project_id]). Older servers without it (404) → empty map. Throws when offline. */
export async function fetchOrigins() {
  let data;
  try {
    data = await api("/review/origins");
  } catch (e) {
    if (e instanceof ApiError && (e.status === 404 || e.status === 405)) return new Map();
    throw e;
  }
  const map = new Map();
  for (const it of (data && data.origins) || []) {
    const o = normOrigin(it.origin);
    if (!o) continue;
    map.set(o, [...(map.get(o) || []), it.project_id]);
  }
  return map;
}

/** GET /api/review/match?origin=… → {project_id, project_name, ship} or null (404). Sends only the origin. Throws when offline. */
export async function matchOriginApi(origin) {
  try {
    return await api("/review/match?origin=" + encodeURIComponent(origin));
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
}

/** A ship.updated event's data is a ShipState, or {ship: ShipState}. */
export function shipFromEvent(ev) {
  const d = ev && ev.data;
  if (!d) return null;
  if (d.ship && typeof d.ship === "object" && d.ship.project_id) return d.ship;
  if (d.project_id) return d;
  return null;
}

export const verdictOf = (item) => item.verdict || (item.checked ? "fixed" : "unchecked");

/** ShipState.review if the server sent it, else computed over report.fixed (older server / optimistic edits). */
export function reviewOf(ship, { preferServer = true } = {}) {
  if (preferServer && ship && ship.review && typeof ship.review.total === "number") return ship.review;
  const items = (ship && ship.report && ship.report.fixed) || [];
  const r = { total: items.length, fixed: 0, needs_work: 0, unchecked: 0 };
  for (const it of items) r[verdictOf(it)] = (r[verdictOf(it)] || 0) + 1;
  return r;
}

export const projectUiUrl = (id) => `${UI}/projects/${encodeURIComponent(id)}`;
