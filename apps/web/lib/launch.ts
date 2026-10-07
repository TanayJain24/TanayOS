"use client";

// "Open the project's site" always goes through /launch: it starts the dev server if it's down, waits until the
// target URL actually serves (Next dev compiles on the first request), then location.replace()s to it. Callers
// open /launch synchronously in the click handler, so popup blockers never interfere.

import { useStore } from "./store";

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "0.0.0.0", "[::1]", "::1"]);

/** "scheme://host:port" with localhost == 127.0.0.1 and default ports filled in; null for non-http(s). */
export function originKey(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    const host = LOCAL_HOSTS.has(u.hostname) ? "localhost" : u.hostname.toLowerCase();
    const port = u.port || (u.protocol === "https:" ? "443" : "80");
    return `${u.protocol}//${host}:${port}`;
  } catch {
    return null;
  }
}

export const isLocalUrl = (url: string | null | undefined): boolean => !!originKey(url)?.includes("//localhost:");

/** The origins the store knows for a project: its local URL(s), ship links and staging_url. */
export function knownOrigins(projectId: string): Set<string> {
  const s = useStore.getState();
  const ship = s.ships[projectId];
  const urls = [
    ship?.local_url,
    ...(ship?.links ?? []).map((l) => l.url),
    s.devServers[projectId]?.url,
    s.projects.find((p) => p.id === projectId)?.staging_url,
  ];
  return new Set(urls.map(originKey).filter((x): x is string => !!x));
}

/** Which project a site URL belongs to (chat links carry no project id). */
export function projectForUrl(url: string | null | undefined): string | null {
  const key = originKey(url);
  if (!key) return null;
  const s = useStore.getState();
  const ids = new Set([...s.projects.map((p) => p.id), ...Object.keys(s.ships), ...Object.keys(s.devServers)]);
  for (const id of ids) if (knownOrigins(id).has(key)) return id;
  return null;
}

/**
 * Validate a /launch target on the client (the server validates again in live mode): only the project's own
 * local or staging origin, never an arbitrary external redirect. Returns the URL to go to, or null.
 */
export function validateLaunchTarget(url: string, allowed: Set<string>): string | null {
  const key = originKey(url);
  if (!key || !allowed.has(key)) return null;
  return new URL(url).toString();
}

export function launchHref(projectId: string, url?: string | null): string {
  const q = new URLSearchParams({ project: projectId });
  if (url) q.set("url", url);
  return `/launch?${q.toString()}`;
}

/**
 * Open a project's site in a new tab via /launch (starts it if needed). Call synchronously from a click handler.
 * Unknown project (or an external, non-project URL) → opened directly.
 */
export function openSite(url: string | null | undefined, projectId?: string | null): void {
  if (!url) return;
  const pid = projectId ?? projectForUrl(url);
  window.open(pid ? launchHref(pid, url) : url, "_blank", "noopener,noreferrer");
}
