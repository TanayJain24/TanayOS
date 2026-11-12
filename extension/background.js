// TanayOS Verify — service worker.
// - Clicking the toolbar icon opens the side panel (one global panel per window, so it stays open across tabs).
// - Watches the active tab's URL (never its contents) and badges the icon when it's a project page. Privacy: tabs
//   are matched LOCALLY against GET /api/review/origins (refreshed every 60s and on ship/project updates); TanayOS is
//   only asked about tabs whose origin is in that list, and then only with the origin — never a path or query.
//   Any other tab (Gemini, Overleaf, OAuth redirects, …) causes no request at all.
// - Handles "Verify on staging" clicks relayed from the TanayOS web UI (content/tanayos-bridge.js).
// - Relays Gradescope deadline syncs from content/gradescope.js (runs only on Gradescope pages you open) to
//   POST /api/integrations/school/gradescope/sync, and badges Gradescope tabs with how long ago that sync was.
// - "Send paper to TanayOS" (right-click menu on a page / PDF link, or the side panel button): lib/papers.js downloads
//   the PDF inside that tab (your own browser session) and uploads it to POST /api/integrations/papers/upload.
import { api, fetchOrigins, matchOriginApi, normOrigin, pageOrigin, reviewOf, ApiError, UI } from "./lib/api.js";
import { sendPaper, sendable } from "./lib/papers.js";

const ORIGINS_MS = 60_000; // refresh the known-origins list at least this often
const ORIGINS_MIN_MS = 2_000; // ... but never more than once per 2s, even when asked for a fresh one
const CACHE_MS = 30_000; // per-origin match cache
const OFFLINE_CACHE_MS = 5_000;
const DEBOUNCE_MS = 250;
const UI_ORIGINS = new Set(["http://127.0.0.1:4100", "http://localhost:4100"]);

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
chrome.runtime.onInstalled.addListener(() => {
  chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
  // (guarded: until the extension is reloaded, Chrome may run new code with the old manifest's permissions)
  if (chrome.contextMenus) chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: "tanayos-paper-page", title: "Send this paper to TanayOS", contexts: ["page", "frame"] });
    chrome.contextMenus.create({ id: "tanayos-paper-link", title: "Send linked paper to TanayOS", contexts: ["link"] });
  });
});

// ------------------------------------------------------------------ send paper to TanayOS

const sending = new Set(); // tab ids with a send in flight

async function flashBadge(tabId, text, color, title) {
  try {
    await chrome.action.setBadgeText({ tabId, text });
    await chrome.action.setBadgeBackgroundColor({ tabId, color });
    if (chrome.action.setBadgeTextColor) await chrome.action.setBadgeTextColor({ tabId, color: "#ffffff" });
    await chrome.action.setTitle({ tabId, title });
  } catch {
    // tab closed meanwhile
  }
}

/** Download + upload the paper; badge the tab while it runs. `openLibrary`: open TanayOS on the paper when done. */
async function sendPaperFromTab({ tabId, pageUrl, linkUrl, openLibrary }) {
  if (sending.has(tabId)) return { ok: false, error: "Already sending this tab's paper…" };
  sending.add(tabId);
  await flashBadge(tabId, "…", "#7c9cff", "Sending the paper to TanayOS…");
  let res;
  try {
    res = await sendPaper({ tabId, pageUrl, linkUrl });
  } finally {
    sending.delete(tabId);
  }
  if (res.ok) {
    const title = res.paper.title || "the paper";
    await flashBadge(tabId, "✓", "#16a34a",
      res.existing && res.paper.status !== "summarizing" ? `Already in TanayOS: ${title}` : "Sent to TanayOS — summarizing…");
    if (openLibrary) {
      const tab = await chrome.tabs.get(tabId).catch(() => null);
      await chrome.tabs.create({ url: `${UI}/papers?id=${encodeURIComponent(res.paper.id)}`, index: tab ? tab.index + 1 : undefined,
                                 windowId: tab ? tab.windowId : undefined, active: true }).catch(() => {});
    }
  } else {
    await flashBadge(tabId, "!", "#dc2626", `Couldn't send the paper: ${res.error}`);
  }
  // hand the badge back to the normal project / Gradescope badge after a bit
  setTimeout(() => {
    chrome.tabs.get(tabId).then((t) => scheduleTab(tabId, t.url || ""), () => {});
  }, 8000);
  return res;
}

chrome.contextMenus?.onClicked.addListener((info, tab) => {
  if (!tab || tab.id == null) return;
  if (info.menuItemId !== "tanayos-paper-page" && info.menuItemId !== "tanayos-paper-link") return;
  const linkUrl = info.menuItemId === "tanayos-paper-link" ? info.linkUrl : undefined;
  // a right-click grants activeTab for this tab, so no extra permission prompt is needed
  sendPaperFromTab({ tabId: tab.id, pageUrl: info.pageUrl || tab.url || "", linkUrl, openLibrary: true }).catch(() => {});
});

// ------------------------------------------------------------------ match cache

/** Known review origins: {at, offline, stale, map: Map(origin → [project_id]) | null}. */
let origins = { at: 0, offline: false, stale: true, map: null };
let originsInflight = null;

async function knownOrigins({ fresh = false } = {}) {
  const age = Date.now() - origins.at;
  const ttl = fresh || origins.stale ? ORIGINS_MIN_MS : origins.offline ? OFFLINE_CACHE_MS : ORIGINS_MS;
  if (origins.at && age < ttl) return origins;
  if (!originsInflight) {
    originsInflight = (async () => {
      try {
        origins = { at: Date.now(), offline: false, stale: false, map: await fetchOrigins() };
      } catch (e) {
        const offline = !(e instanceof ApiError);
        origins = { at: Date.now(), offline, stale: false, map: offline ? null : new Map() };
      } finally {
        originsInflight = null;
      }
      return origins;
    })();
  }
  return originsInflight;
}

/** Links / staging URLs may have changed: refetch on next use (at most every ORIGINS_MIN_MS). */
function originsStale() {
  origins = { ...origins, stale: true };
}

// light poll while the service worker is alive (it's also refreshed lazily on tab events after ORIGINS_MS)
setInterval(() => void knownOrigins().catch(() => {}), ORIGINS_MS);

/** origin -> {at, offline, result: {project_id, project_name, ship} | null} */
const cache = new Map();

async function matchOrigin(url, { fresh = false } = {}) {
  const origin = normOrigin(url);
  if (!origin) return { offline: false, result: null };
  const known = await knownOrigins({ fresh });
  if (known.offline) return { at: Date.now(), offline: true, result: null };
  if (!known.map || !known.map.has(origin)) {
    cache.delete(origin);
    return { at: Date.now(), offline: false, result: null }; // not a TanayOS origin: no request at all
  }
  const hit = cache.get(origin);
  if (!fresh && hit && Date.now() - hit.at < (hit.offline ? OFFLINE_CACHE_MS : CACHE_MS)) return hit;
  let entry;
  try {
    entry = { at: Date.now(), offline: false, result: await matchOriginApi(origin) };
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
      if (!entry.result && isGradescope(url)) {
        await setGradescopeBadge(tabId);
        return;
      }
      await setBadge(tabId, entry.result);
    }, DEBOUNCE_MS),
  );
}

// ------------------------------------------------------------------ Gradescope deadline sync

function isGradescope(url) {
  try {
    const u = new URL(url);
    return u.protocol === "https:" && (u.hostname === "www.gradescope.com" || u.hostname === "gradescope.com");
  } catch {
    return false;
  }
}

function ago(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return "now";
  if (s < 3600) return `${Math.round(s / 60)}m`;
  if (s < 86400) return `${Math.round(s / 3600)}h`;
  return `${Math.round(s / 86400)}d`;
}

/** Badge on a Gradescope tab: how long ago the last sync to TanayOS was (green), or "!" if it failed (red). */
async function setGradescopeBadge(tabId) {
  let last = null;
  try {
    ({ gradescopeSync: last = null } = await chrome.storage.local.get("gradescopeSync"));
  } catch {}
  let text = "";
  let color = "#3fb68b";
  let title = "TanayOS: Gradescope deadlines not synced yet";
  if (last && last.ok) {
    const when = new Date(last.at).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" });
    text = ago(Date.now() - last.at);
    title = `TanayOS: Gradescope synced ${when} — ${last.count} assignment${last.count === 1 ? "" : "s"} stored`;
  } else if (last && !last.ok) {
    text = "!";
    color = "#f0616d";
    title = `TanayOS: Gradescope sync failed — ${last.error || "is TanayOS running?"}`;
  }
  try {
    await chrome.action.setBadgeText({ tabId, text });
    if (text) {
      await chrome.action.setBadgeBackgroundColor({ tabId, color });
      if (chrome.action.setBadgeTextColor) await chrome.action.setBadgeTextColor({ tabId, color: "#ffffff" });
    }
    await chrome.action.setTitle({ tabId, title });
  } catch {}
}

const MAX_ASSIGNMENTS = 2000;

async function gradescopeSync(payload, tabId) {
  const body = {
    page: String(payload.page || ""),
    courses: (Array.isArray(payload.courses) ? payload.courses : []).slice(0, 200),
    assignments: (Array.isArray(payload.assignments) ? payload.assignments : []).slice(0, MAX_ASSIGNMENTS),
    complete_course_ids: (Array.isArray(payload.complete_course_ids) ? payload.complete_course_ids : []).slice(0, 200),
  };
  let record;
  try {
    const res = await api("/integrations/school/gradescope/sync", { method: "POST", body, timeout: 15000 });
    record = { at: Date.now(), ok: true, count: res.count, stored: res.stored, page: body.page };
  } catch (e) {
    record = { at: Date.now(), ok: false, error: e instanceof ApiError ? e.message : "TanayOS isn't running" };
  }
  try {
    await chrome.storage.local.set({ gradescopeSync: record });
  } catch {}
  if (tabId != null) await setGradescopeBadge(tabId);
  return record;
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
    const hit = cache.get(normOrigin(t.url));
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

  if (msg.type === "gradescope-sync") {
    // Only from our own content script on a Gradescope tab.
    if (sender.id !== chrome.runtime.id || !sender.tab || !isGradescope(sender.url || sender.tab.url || "")) return;
    if (!msg.payload || typeof msg.payload !== "object") return;
    gradescopeSync(msg.payload, sender.tab.id).then(sendResponse, () => sendResponse({ ok: false }));
    return true;
  }
  if (msg.type === "verify-open" && fromUi) {
    verifyOpen(msg, sender, sendResponse);
    return true;
  }
  if (!fromExtension) return;

  if (msg.type === "send-paper" && typeof msg.tabId === "number") {
    // from the side panel (which asked for the site's permission first, on the user's click)
    chrome.tabs
      .get(msg.tabId)
      .then((tab) => (sendable(tab.url) ? sendPaperFromTab({ tabId: tab.id, pageUrl: tab.url, openLibrary: false })
                                         : { ok: false, error: "This tab isn't a web page with a paper on it." }))
      .then(sendResponse, (e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "match") {
    resolve(msg.tabId, msg.url, { fresh: !!msg.fresh }).then(sendResponse);
    return true;
  }
  if (msg.type === "origins-stale") {
    // the panel saw ship.updated / project.updated: links / staging URLs may have changed
    originsStale();
    return;
  }
  if (msg.type === "ship-update" && msg.ship && msg.ship.project_id) {
    originsStale(); // a push may have added a link origin
    // Live update from the panel's WebSocket: patch cached matches, re-badge affected tabs.
    for (const entry of cache.values()) {
      if (entry.result && entry.result.project_id === msg.ship.project_id) entry.result.ship = msg.ship;
    }
    refreshAllTabs(msg.ship.project_id).catch(() => {});
    return;
  }
  if (msg.type === "invalidate") {
    cache.clear();
    originsStale();
    return;
  }
});
