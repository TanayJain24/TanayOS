export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:4200").replace(/\/+$/, "");

export const WS_URL = API_URL.replace(/^http/, "ws") + "/ws";

/** How often to retry the backend while running on mock data. */
export const RECONNECT_PROBE_MS = 15_000;
