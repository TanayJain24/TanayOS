export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:4200").replace(/\/+$/, "");

export const WS_URL = API_URL.replace(/^http/, "ws") + "/ws";

/** Backoff for reconnecting to an offline backend: 1s, 2s, 4s, then every 5s. */
export const RECONNECT_MAX_MS = 5_000;
export const reconnectDelay = (attempt: number) => Math.min(RECONNECT_MAX_MS, 1000 * 2 ** Math.max(0, attempt - 1));

const MOCK_KEY = "tanayos.mock";

/**
 * Mock (demo) data is strictly opt-in: `?mock=1` in the URL (remembered for this tab via sessionStorage;
 * `?mock=0` turns it off again) or NEXT_PUBLIC_TANAYOS_MOCK=1 at build time. Never enabled automatically.
 */
export function mockEnabled(): boolean {
  if (process.env.NEXT_PUBLIC_TANAYOS_MOCK === "1") return true;
  if (typeof window === "undefined") return false;
  try {
    const q = new URLSearchParams(window.location.search).get("mock");
    if (q === "1") sessionStorage.setItem(MOCK_KEY, "1");
    else if (q === "0") sessionStorage.removeItem(MOCK_KEY);
    return sessionStorage.getItem(MOCK_KEY) === "1";
  } catch {
    return new URLSearchParams(window.location.search).get("mock") === "1";
  }
}
