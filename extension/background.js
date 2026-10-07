// TanayOS Verify — service worker.
// - Clicking the toolbar icon opens the side panel (one global panel per window, so it stays open across tabs).
// - Watches the active tab's URL (never its contents), asks TanayOS whether it's a project page, and badges the icon.
// - Handles "Verify on staging" clicks relayed from the TanayOS web UI (content/tanayos-bridge.js).
import { api, matchUrl, pageOrigin, reviewOf, ApiError } from "./lib/api.js";

const CACHE_MS = 30_000; // per-origin match cache
const OFFLINE_CACHE_MS = 5_000;
const DEBOUNCE_MS = 250;
const UI_ORIGINS = new Set(["http://127.0.0.1:4100", "http://localhost:4100"]);

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
chrome.runtime.onInstalled.addListener(() => {
  chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
});

// ------------------------------------------------------------------ match cache

/** origin -> {at, offline, result: {project_id, project_name, ship} | null} */
const cache = new Map();

async function matchOrigin(url, { fresh = false } = {}) {
  const origin = pageOrigin(url);
  if (!origin) return { offline: false, result: null };
  const hit = cache.get(origin);
  if (!fresh && hit && Date.now() - hit.at < (hit.offline ? OFFLINE_CACHE_MS : CACHE_MS)) return hit;
  let entry;
  try {
    entry = { at: Date.now(), offline: false, result: await matchUrl(url) };
  } catch (e) {
    entry = { at: Date.now(), offline: !(e instanceof ApiError), result: null, error: String(e.message || e) };
  }
  cache.set(origin, entry);
  return entry;
}

// Tabs opened via "Verify on staging" are pinned to a project even if their origin isn't registered.
async function pinnedProject(tabId) {
  if (tabId == null) return null;
  try {
    const { tabProject = {} } = await chrome.storage.session.get("tabProject");
    return tabProject[String(tabId)] || null;
  } catch {
    return null;
  }
}

async function pinTab(tabId, projectId) {
  const { tabProject = {} } = await chrome.storage.session.get("tabProject");
  tabProject[String(tabId)] = projectId;
  await chrome.storage.session.set({ tabProject });
}

chrome.tabs.onRemoved.addListener(async (tabId) => {
  try {
    const { tabProject = {} } = await chrome.storage.session.get("tabProject");
    if (tabProject[String(tabId)]) {
      delete tabProject[String(tabId)];
      await chrome.storage.session.set({ tabProject });
    }
  } catch {}
});

/** Full resolution for a tab: origin match, else the tab's pinned project. */
async function resolve(tabId, url, opts = {}) {
  const entry = await matchOrigin(url, opts);
  if (entry.result || entry.offline) return entry;
  const pid = await pinnedProject(tabId);
  if (!pid || !pageOrigin(url)) return entry;
  try {
    const [ship, detail] = await Promise.all([
      api(`/projects/${encodeURIComponent(pid)}/ship`),
      api(`/projects/${encodeURIComponent(pid)}`).catch(() => null),
    ]);
    return {
      at: Date.now(),
      offline: false,
      result: { project_id: pid, project_name: detail?.project?.name || pid, ship, pinned: true },
    };
  } catch (e) {
    return { at: Date.now(), offline: !(e instanceof ApiError), result: null };
  }
}

// ------------------------------------------------------------------ badge

async function setBadge(tabId, result) {
  const ship = result && result.ship;
  let text = "";
  let color = "#7c9cff";
  let title = "TanayOS Verify";
  if (ship && ship.report && (ship.report.fixed || []).length) {
    const r = reviewOf(ship);
    if (r.needs_work > 0) {
      text = String(r.needs_work);
      color = "#f0616d";
      title = `${result.project_name}: ${r.needs_work} need work, ${r.unchecked} to check`;
    } else if (r.unchecked > 0) {
      text = String(r.unchecked);
      color = "#7c9cff";
      title = `${result.project_name}: ${r.unchecked} of ${r.total} fixes to verify`;
    } else {
      text = "✓";
      color = "#3fb68b";
      title = `${result.project_name}: all ${r.total} fixes verified`;
    }
  } else if (result) {
    title = `${result.project_name}: no report to verify yet`;
  }
  try {
    await chrome.action.setBadgeText({ tabId, text });
    if (text) {
      await chrome.action.setBadgeBackgroundColor({ tabId, color });
      if (chrome.action.setBadgeTextColor) await chrome.action.setBadgeTextColor({ tabId, color: "#ffffff" });
    }
    await chrome.action.setTitle({ tabId, title });
  } catch {
    // tab closed meanwhile
  }
}

const timers = new Map();
function scheduleTab(tabId, url, opts) {
  clearTimeout(timers.get(tabId));
  timers.set(
    tabId,
    setTimeout(async () => {
      timers.delete(tabId);
      const entry = await resolve(tabId, url, opts);
      await setBadge(tabId, entry.result);
    }, DEBOUNCE_MS),
  );
}

chrome.tabs.onActivated.addListener(async ({ tabId }) => {
  try {
    const tab = await chrome.tabs.get(tabId);
    if (tab.url) scheduleTab(tabId, tab.url);
  } catch {}
});

chrome.tabs.onUpdated.addListener((tabId, info, tab) => {
  if (info.url || info.status === "complete") {
    if (tab.url) scheduleTab(tabId, tab.url);
  }
});

async function refreshAllTabs(projectId) {
  const tabs = await chrome.tabs.query({});
  for (const t of tabs) {
    if (!t.url || !pageOrigin(t.url)) continue;
    const hit = cache.get(pageOrigin(t.url));
    const pid = await pinnedProject(t.id);
    if ((hit && hit.result && hit.result.project_id === projectId) || pid === projectId) {
      const entry = await resolve(t.id, t.url);
      await setBadge(t.id, entry.result);
    }
  }
}

// ------------------------------------------------------------------ messages

/** "Verify on staging" from the TanayOS web UI. Must call sidePanel.open synchronously (user gesture). */
function verifyOpen(msg, sender, sendResponse) {
  const url = String(msg.url || "");
  const projectId = msg.projectId ? String(msg.projectId) : null;
  if (!pageOrigin(url)) {
    sendResponse({ ok: false, error: "url must be http(s)" });
    return;
  }
  const windowId = sender.tab && sender.tab.windowId;
  // 1) Open the (global) side panel for the window *before* any await, while the relayed user gesture is valid.
  let panelPromise;
  try {
    panelPromise = chrome.sidePanel.open({ windowId });
  } catch (e) {
    panelPromise = Promise.reject(e);
  }
  // 2) Then open the site next to the TanayOS tab; the panel follows the active tab. With a project id we open
  //    TanayOS /launch (starts the dev server if it's down, waits until the page compiled, then redirects to `url`),
  //    so the tab never lands on "connection refused". The tab is pinned to the project, so the panel stays bound
  //    while it's on /launch and after the redirect.
  const uiOrigin = UI_ORIGINS.has(sender.origin) ? sender.origin : "http://127.0.0.1:4100";
  const openTarget = projectId
    ? `${uiOrigin}/launch?project=${encodeURIComponent(projectId)}&url=${encodeURIComponent(url)}`
    : url;
  (async () => {
    const [panel, tab] = await Promise.allSettled([
      panelPromise,
      chrome.tabs.create({ url: openTarget, windowId, index: sender.tab ? sender.tab.index + 1 : undefined, active: true }),
    ]);
    const tabId = tab.status === "fulfilled" ? tab.value.id : null;
    if (tabId != null && projectId) await pinTab(tabId, projectId).catch(() => {});
    const panelOpened = panel.status === "fulfilled";
    if (!panelOpened) {
      // Fallback: badge the new tab so the icon draws the eye; the web UI shows the one-time hint.
      await chrome.storage.local.set({ needsIconHint: true }).catch(() => {});
      if (tabId != null) {
        await chrome.action.setBadgeText({ tabId, text: "•" }).catch(() => {});
        await chrome.action.setBadgeBackgroundColor({ tabId, color: "#7c9cff" }).catch(() => {});
      }
    }
    sendResponse({
      ok: tabId != null,
      tabId,
      panelOpened,
      hint: panelOpened ? null : "Click the TanayOS icon in the toolbar to open the checklist.",
      error: panelOpened ? null : String(panel.reason?.message || panel.reason || ""),
    });
  })();
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || typeof msg !== "object") return;
  const fromExtension = sender.id === chrome.runtime.id && !sender.tab; // side panel
  const fromUi = sender.id === chrome.runtime.id && sender.tab && UI_ORIGINS.has(sender.origin || pageOrigin(sender.url));

  if (msg.type === "verify-open" && fromUi) {
    verifyOpen(msg, sender, sendResponse);
    return true;
  }
  if (!fromExtension) return;

  if (msg.type === "match") {
    resolve(msg.tabId, msg.url, { fresh: !!msg.fresh }).then(sendResponse);
    return true;
  }
  if (msg.type === "ship-update" && msg.ship && msg.ship.project_id) {
    // Live update from the panel's WebSocket: patch cached matches, re-badge affected tabs.
    for (const entry of cache.values()) {
      if (entry.result && entry.result.project_id === msg.ship.project_id) entry.result.ship = msg.ship;
    }
    refreshAllTabs(msg.ship.project_id).catch(() => {});
    return;
  }
  if (msg.type === "invalidate") {
    cache.clear();
    return;
  }
});
