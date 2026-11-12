// TanayOS Verify — side panel. Shows the ship report for the project the active tab belongs to,
// lets the user mark each fix ✓ Fixed / ✗ Needs work, and sends the ✗ items back to Claude.
import { api, UI, WS_URL, shipFromEvent, verdictOf, reviewOf, projectUiUrl, pageOrigin, originAndPath } from "./lib/api.js";
import { looksLikePaper, pdfCandidates, sendable } from "./lib/papers.js";

const params = new URLSearchParams(location.search);
const MOCK = params.get("mock");
const hasChrome = typeof chrome !== "undefined" && !!(chrome.tabs && chrome.runtime && chrome.runtime.id);

// ------------------------------------------------------------------ backend (real | mock)

function realBackend() {
  let windowId = null;
  return {
    mock: false,
    async activeTab() {
      if (windowId == null) windowId = (await chrome.windows.getCurrent()).id;
      const [tab] = await chrome.tabs.query({ active: true, windowId });
      return tab || null;
    },
    onTabChange(cb) {
      chrome.tabs.onActivated.addListener((info) => {
        if (windowId == null || info.windowId === windowId) cb();
      });
      chrome.tabs.onUpdated.addListener((tabId, info, tab) => {
        if (tab.active && (windowId == null || tab.windowId === windowId) && (info.url || info.status === "complete")) cb();
      });
    },
    match(tabId, url, fresh) {
      return chrome.runtime.sendMessage({ type: "match", tabId, url, fresh });
    },
    project: (pid) => api(`/projects/${encodeURIComponent(pid)}`),
    // Is the tab's site actually serving? (never starts anything) / start it if it's down
    // only called for tabs already matched to a project's local site; sends origin + path, never the query / hash
    siteStatus: (pid, url) =>
      api(`/projects/${encodeURIComponent(pid)}/dev-server/status?url=${encodeURIComponent(originAndPath(url) || "")}`, { timeout: 10000 }),
    ensureSite: (pid, url) =>
      api(`/projects/${encodeURIComponent(pid)}/dev-server/ensure`, { method: "POST", body: { url: originAndPath(url) }, timeout: 20000 }),
    reloadTab: (tabId) => chrome.tabs.reload(tabId),
    verdict: (pid, body) => api(`/projects/${encodeURIComponent(pid)}/ship/report/verdict`, { method: "POST", body }),
    sendBack: (pid, body) => api(`/projects/${encodeURIComponent(pid)}/ship/send-back`, { method: "POST", body, timeout: 20000 }),
    connect(onEvent, onStatus) {
      let ws = null;
      let attempt = 0;
      let timer = null;
      let closed = false;
      const open = () => {
        onStatus(attempt ? "reconnecting" : "connecting");
        try {
          ws = new WebSocket(WS_URL);
        } catch {
          return retry();
        }
        ws.onopen = () => {
          attempt = 0;
          onStatus("live");
        };
        ws.onmessage = (m) => {
          let ev;
          try {
            ev = JSON.parse(m.data);
          } catch {
            return;
          }
          onEvent(ev);
        };
        ws.onclose = () => {
          ws = null;
          if (!closed) retry();
        };
        ws.onerror = () => {};
      };
      const retry = () => {
        attempt += 1;
        onStatus(attempt > 2 ? "offline" : "reconnecting");
        const delay = Math.min(15000, 1000 * 2 ** Math.min(attempt - 1, 4)) + Math.random() * 400;
        clearTimeout(timer);
        timer = setTimeout(open, delay);
      };
      open();
      // Wake up immediately when the panel becomes visible again.
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden && !ws && !closed) {
          clearTimeout(timer);
          open();
        }
      });
      return () => {
        closed = true;
        clearTimeout(timer);
        ws && ws.close();
      };
    },
    notifyShip(ship) {
      chrome.runtime.sendMessage({ type: "ship-update", ship }).catch(() => {});
    },
    /** Project links / staging URLs may have changed: the service worker refetches GET /review/origins. */
    notifyOriginsStale() {
      chrome.runtime.sendMessage({ type: "origins-stale" }).catch(() => {});
    },
  };
}

let backend;

// ------------------------------------------------------------------ state

const S = {
  view: "loading", // loading | offline | nomatch | project
  tab: null,
  projectId: null,
  projectName: "",
  color: null,
  pinned: false,
  ship: null,
  reportKey: null,
  selected: 0,
  expanded: new Map(), // item key -> bool: "details" disclosure open
  verifyOpen: new Map(), // item key -> bool: how-to-verify line unclamped
  site: null, // {state: "down"|"starting", detail, log_tail, since, busy} when the tab's local site isn't serving
  pending: new Map(), // item key -> verdict (in-flight optimistic)
  drafts: new Map(), // item key -> {text, dirty, saving, savedAt}
  confirm: false,
  sendNote: "",
  sending: false,
  sendResult: null, // {kind: ok|err, text}
  paper: null, // "Send paper to TanayOS" for the current tab: {tabId, url, state: sending|ok|err, text, paperId}
  conn: "connecting",
};
const colors = new Map();

const itemKey = (i, it) => `${i}:${it.title}`;
const fixedItems = () => (S.ship && S.ship.report && S.ship.report.fixed) || [];

function reportIdentity(ship) {
  const r = ship && ship.report;
  if (!r) return null;
  return [ship.agent_id || "", r.summary.slice(0, 80), ...(r.fixed || []).map((i) => i.title)].join("|");
}

// ------------------------------------------------------------------ DOM helpers

function h(tag, props, ...children) {
  const el = document.createElement(tag);
  if (props) {
    for (const [k, v] of Object.entries(props)) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "style") el.style.cssText = v;
      else if (k === "dataset") Object.assign(el.dataset, v);
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (k in el && k !== "list") el[k] = v;
      else el.setAttribute(k, v === true ? "" : v);
    }
  }
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const $main = document.getElementById("main");
const $footer = document.getElementById("footer");
const $toast = document.getElementById("toast");
const $conn = document.getElementById("conn");

let toastTimer;
function toast(text, kind = "err") {
  $toast.textContent = text;
  $toast.className = `toast toast-${kind}`;
  $toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($toast.hidden = true), 4200);
}

function host(url) {
  try {
    const u = new URL(url);
    return u.host;
  } catch {
    return url;
  }
}

const STAGES = {
  idle: ["Idle", "muted"],
  queued: ["Queued", "muted"],
  agent_running: ["Claude working", "info"],
  checking: ["Running checks", "info"],
  checks_failed: ["Checks failed", "bad"],
  starting_server: ["Starting server", "info"],
  ready_to_push: ["Ready to push", "warn"],
  pushing: ["Pushing", "info"],
  pushed: ["On staging", "good"],
  promoting: ["Promoting", "info"],
  promoted: ["Promoted", "good"],
  failed: ["Failed", "bad"],
};

// ------------------------------------------------------------------ render

function render() {
  // Preserve focus/caret in a note textarea + scroll across re-renders.
  const active = document.activeElement;
  const focusKey = active && active.dataset ? active.dataset.focusKey : null;
  const sel = focusKey && "selectionStart" in active ? [active.selectionStart, active.selectionEnd] : null;
  const scroll = $main.scrollTop;

  $main.replaceChildren(...view());
  renderFooter();
  applyAccent();

  $main.scrollTop = scroll;
  if (focusKey) {
    const el = document.querySelector(`[data-focus-key="${CSS.escape(focusKey)}"]`);
    if (el) {
      el.focus({ preventScroll: true });
      if (sel && "setSelectionRange" in el) el.setSelectionRange(sel[0], sel[1]);
    }
  }
}

function applyAccent() {
  const c = S.view === "project" && S.color ? S.color : "#7c9cff";
  document.documentElement.style.setProperty("--accent", c);
}

function view() {
  switch (S.view) {
    case "loading":
      return [skeleton()];
    case "offline":
      return [offlineView()];
    case "nomatch":
      return [paperCard(), noMatchView()].filter(Boolean);
    default:
      return projectView();
  }
}

function skeleton() {
  return h(
    "div",
    { class: "skeleton" },
    h("div", { class: "sk sk-title" }),
    h("div", { class: "sk sk-line" }),
    h("div", { class: "sk sk-bar" }),
    h("div", { class: "sk sk-card" }),
    h("div", { class: "sk sk-card" }),
    h("div", { class: "sk sk-card" }),
  );
}

function emptyState({ icon, title, body, actions }) {
  return h("div", { class: "empty" }, h("div", { class: "empty-icon" }, icon), h("h2", null, title), body, actions && h("div", { class: "empty-actions" }, actions));
}

function offlineView() {
  return emptyState({
    icon: "⏻",
    title: "TanayOS isn't running",
    body: [
      h("p", null, "Start it from the TanayOS repo, then this panel connects on its own."),
      h("code", { class: "cmd" }, "scripts/dev.sh"),
      h("p", { class: "muted small" }, "Looking for the API at 127.0.0.1:4200."),
    ],
    actions: h("button", { class: "btn btn-ghost", onclick: () => rematch(true) }, "Retry now"),
  });
}

// ------------------------------------------------------------------ send paper to TanayOS

function paperCard() {
  const tab = S.tab;
  if (!hasChrome || !tab || !tab.url || !sendable(tab.url)) return null;
  const st = S.paper && S.paper.tabId === tab.id && S.paper.url === tab.url ? S.paper : null;
  const likely = looksLikePaper(tab.url);
  return h(
    "section",
    { class: "paper-card" + (likely ? " paper-likely" : "") },
    h("div", { class: "paper-head" }, h("span", { class: "paper-icon" }, "📄"), h("strong", null, likely ? "Reading a paper?" : "Is this a paper?")),
    h(
      "p",
      { class: "muted small" },
      "TanayOS downloads the PDF through this tab — your own browser and login — then summarizes it and adds it to your library.",
    ),
    st && st.state === "ok"
      ? h(
          "div",
          { class: "paper-result ok" },
          st.text,
          " ",
          h("a", { href: `${UI}/papers?id=${encodeURIComponent(st.paperId)}`, target: "_blank" }, "Open in TanayOS →"),
        )
      : st && st.state === "err"
        ? h("div", { class: "paper-result err" }, st.text)
        : null,
    h(
      "button",
      { class: likely ? "btn btn-primary" : "btn btn-ghost", disabled: !!(st && st.state === "sending"), onclick: () => sendThisPaper(tab) },
      st && st.state === "sending" ? "Sending…" : st && st.state === "ok" ? "Send again" : "Send this paper to TanayOS",
    ),
  );
}

const RELOAD_HINT = "Chrome is still using the old version of the extension. Open chrome://extensions and click the reload ⟳ icon on TanayOS, then try again.";

async function sendThisPaper(tab) {
  if (!(chrome.runtime.getManifest().optional_host_permissions || []).length) {
    S.paper = { tabId: tab.id, url: tab.url, state: "err", text: RELOAD_HINT };
    render();
    return;
  }
  // Ask for this site (and where its PDF lives) right away, while the click still counts as a user gesture.
  const origins = [...new Set([tab.url, ...pdfCandidates(tab.url)].map(pageOrigin).filter(Boolean))].map((o) => `${o}/*`);
  let granted = false;
  try {
    granted = await chrome.permissions.request({ origins });
  } catch (e) {
    const msg = String((e && e.message) || e);
    S.paper = { tabId: tab.id, url: tab.url, state: "err",
                text: /specified in the manifest/i.test(msg) ? RELOAD_HINT : `Couldn't ask for permission: ${msg}` };
    render();
    return;
  }
  if (!granted) {
    toast("TanayOS needs permission for this site to download the paper.");
    return;
  }
  S.paper = { tabId: tab.id, url: tab.url, state: "sending" };
  render();
  let res;
  try {
    res = await chrome.runtime.sendMessage({ type: "send-paper", tabId: tab.id });
  } catch (e) {
    res = { ok: false, error: String(e) };
  }
  if (!S.paper || S.paper.tabId !== tab.id) return; // switched tabs meanwhile
  S.paper = res && res.ok
    ? {
        tabId: tab.id,
        url: tab.url,
        state: "ok",
        paperId: res.paper.id,
        text: res.existing && res.paper.status !== "summarizing" ? `Already in your library: ${res.paper.title || "this paper"}.` : "Sent! Summarizing now (about a minute).",
      }
    : { tabId: tab.id, url: tab.url, state: "err", text: (res && res.error) || "Couldn't send the paper." };
  render();
}

function noMatchView() {
  const origin = S.tab && S.tab.url ? pageOrigin(S.tab.url) : null;
  return emptyState({
    icon: "◌",
    title: "Not a TanayOS project page",
    body: [
      h("p", null, origin ? ["Nothing in TanayOS is linked to ", h("span", { class: "mono" }, host(origin)), "."] : "This tab isn't a web page TanayOS knows about."),
      h(
        "p",
        { class: "muted small" },
        "Open a project's staging or localhost tab (or click “Verify on staging” in TanayOS) and the checklist shows up here. Extra origins can be added to a project's ",
        h("span", { class: "mono" }, "review_origins"),
        ".",
      ),
    ],
    actions: [
      h("a", { class: "btn btn-ghost", href: "http://127.0.0.1:4100/", target: "_blank" }, "Open TanayOS"),
      h("button", { class: "btn btn-ghost", onclick: () => rematch(true) }, "Check again"),
    ],
  });
}

function projectView() {
  const ship = S.ship || {};
  const report = ship.report;
  const out = [];
  const [stageLabel, stageKind] = STAGES[ship.stage] || [ship.stage || "—", "muted"];

  out.push(
    h(
      "section",
      { class: "proj" },
      h(
        "div",
        { class: "proj-row" },
        h("span", { class: "proj-dot" }),
        h("h1", { class: "proj-name" }, S.projectName || S.projectId),
        h("span", { class: `pill pill-${stageKind}` }, stageLabel),
      ),
      h(
        "div",
        { class: "proj-meta" },
        ship.branch || ship.current_branch ? h("span", { class: "chip mono", title: "Branch" }, "⎇ ", ship.current_branch || ship.branch) : null,
        ship.commits_ahead ? h("span", { class: "chip" }, `${ship.commits_ahead} unpushed`) : null,
        S.pinned ? h("span", { class: "chip", title: "Opened from TanayOS for this project" }, "pinned tab") : null,
      ),
      report && report.summary ? h("p", { class: "summary" }, report.summary) : null,
    ),
  );

  const site = siteBanner();
  if (site) out.push(site);

  if (report && fixedItems().length) out.push(progressBlock());

  const links = (ship.links || []).length ? ship.links : ship.local_url ? [{ label: "Local", url: ship.local_url }] : [];
  if (links.length) {
    out.push(
      h(
        "div",
        { class: "links" },
        links.map((l) => {
          const here = S.tab && S.tab.url && pageOrigin(S.tab.url) === pageOrigin(l.url);
          return h(
            "a",
            // a local link goes through TanayOS /launch: starts the dev server if it's down, waits, redirects
            { class: `link ${here ? "link-here" : ""}`, href: isLocalSite(l.url) && S.projectId ? `${UI}/launch?project=${encodeURIComponent(S.projectId)}&url=${encodeURIComponent(l.url)}` : l.url, target: "_blank", title: l.url },
            h("span", { class: "link-label" }, l.label),
            h("span", { class: "link-host mono" }, host(l.url)),
            here ? h("span", { class: "link-badge" }, "this tab") : h("span", { class: "link-arrow" }, "↗"),
          );
        }),
      ),
    );
  }

  const questions = (ship.questions && ship.questions.length ? ship.questions : report && report.questions) || [];
  if (questions.length) {
    out.push(
      h(
        "section",
        { class: "block block-q" },
        h("h3", { class: "block-title" }, "Claude needs your answer"),
        h("ul", { class: "plain" }, questions.map((q) => h("li", null, q))),
        h("p", { class: "muted small" }, "Answer in the TanayOS chat."),
      ),
    );
  }

  if (!report) {
    out.push(
      h(
        "div",
        { class: "empty empty-inline" },
        h("p", null, ship.stage === "agent_running" || ship.stage === "queued" ? "Claude is still working on this. The checklist appears when the run finishes." : "No ship report for this project yet."),
      ),
    );
    return out;
  }

  // Fixed by Claude
  const items = fixedItems();
  out.push(
    h(
      "section",
      { class: "sect" },
      h("div", { class: "sect-head" }, h("h2", null, "Fixed by Claude"), h("span", { class: "count" }, items.length)),
      items.length ? h("ol", { class: "items", role: "list" }, items.map((it, i) => itemCard(it, i))) : h("p", { class: "muted" }, "Claude didn't list any fixes."),
    ),
  );

  // Not fixed
  const nf = report.not_fixed || [];
  if (nf.length) {
    out.push(
      h(
        "section",
        { class: "sect" },
        h("div", { class: "sect-head" }, h("h2", null, "Not fixed"), h("span", { class: "count count-warn" }, nf.length)),
        h(
          "ul",
          { class: "blockers", role: "list" },
          nf.map((it) =>
            h(
              "li",
              { class: "blocker" },
              h("div", { class: "blocker-title" }, it.title),
              it.blocker ? h("div", { class: "blocker-why" }, h("span", { class: "label" }, "Blocker"), it.blocker) : null,
              it.detail ? h("details", { class: "site-log" }, h("summary", null, "details"), h("p", { class: "detail" }, it.detail)) : null,
            ),
          ),
        ),
      ),
    );
  }

  if ((report.notes || []).length) {
    out.push(h("section", { class: "sect" }, h("div", { class: "sect-head" }, h("h2", null, "Notes")), h("ul", { class: "notes" }, report.notes.map((n) => h("li", null, n)))));
  }

  if ((report.commits || []).length) {
    out.push(
      h(
        "details",
        { class: "sect commits" },
        h("summary", null, h("span", null, "Commits"), h("span", { class: "count" }, report.commits.length)),
        h(
          "ul",
          { class: "commit-list mono" },
          report.commits.map((c) => {
            const [sha, ...rest] = c.split(" ");
            return h("li", null, h("span", { class: "sha" }, sha), " ", rest.join(" "));
          }),
        ),
      ),
    );
  }

  out.push(h("p", { class: "kbd-hint" }, kbd("j"), kbd("k"), " move  ", kbd("f"), " fixed  ", kbd("n"), " needs work  ", kbd("o"), " details"));
  return out;
}

const kbd = (k) => h("kbd", null, k);

function progressBlock() {
  const r = reviewOf(S.ship, { preferServer: S.pending.size === 0 });
  const pct = (n) => (r.total ? (100 * n) / r.total : 0);
  const parts = [`${r.fixed}/${r.total} verified`];
  if (r.needs_work) parts.push(`${r.needs_work} needs work`);
  if (!r.needs_work && !r.unchecked && r.total) parts.splice(0, 1, `All ${r.total} verified`);
  return h(
    "div",
    { class: "progress" },
    h(
      "div",
      { class: "bar", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": r.total, "aria-valuenow": r.fixed },
      h("span", { class: "bar-fixed", style: `width:${pct(r.fixed)}%` }),
      h("span", { class: "bar-work", style: `width:${pct(r.needs_work)}%` }),
    ),
    h(
      "div",
      { class: "progress-text" },
      h("span", null, parts[0]),
      r.needs_work ? [h("span", { class: "dot-sep" }, "·"), h("span", { class: "t-bad" }, `${r.needs_work} needs work`)] : null,
      r.unchecked ? h("span", { class: "muted right" }, `${r.unchecked} to check`) : null,
    ),
  );
}

function isExpanded(it, i) {
  // the "details" disclosure (what Claude changed + files): collapsed unless the user opened it
  return !!S.expanded.get(itemKey(i, it));
}

function itemCard(it, i) {
  const k = itemKey(i, it);
  const v = S.pending.has(k) ? S.pending.get(k) : verdictOf(it);
  const open = isExpanded(it, i);
  const verifyFull = !!S.verifyOpen.get(k);
  const selected = S.selected === i;
  const draft = S.drafts.get(k);
  const noteVal = draft ? draft.text : it.note || "";
  const hasDetails = !!(it.detail || (it.files || []).length);
  const select = () => {
    if (S.selected !== i) {
      S.selected = i;
      markSelected();
    }
  };
  const vbtn = (kind, icon, label, key) =>
    h(
      "button",
      {
        class: `vbtn vbtn-${kind === "fixed" ? "fixed" : "work"} ${v === kind ? "on" : ""}`,
        "aria-pressed": v === kind ? "true" : "false",
        "aria-label": label,
        title: `${label} (${key})`,
        onclick: (e) => {
          e.stopPropagation();
          S.selected = i;
          setVerdict(i, v === kind ? "unchecked" : kind);
        },
      },
      icon,
    );

  return h(
    "li",
    { class: `item v-${v} ${selected ? "selected" : ""}`, dataset: { index: i }, onclick: select },
    h(
      "div",
      { class: "item-row" },
      h("span", { class: "item-num" }, v === "fixed" ? "✓" : v === "needs_work" ? "✗" : String(i + 1)),
      h(
        "div",
        { class: "item-main" },
        h("div", { class: "item-title", title: it.title }, it.title),
        it.how_to_verify
          ? h(
              "p",
              {
                class: `item-verify ${verifyFull ? "full" : ""}`,
                title: verifyFull ? "" : "Click to show all",
                onclick: (e) => {
                  e.stopPropagation();
                  S.selected = i;
                  S.verifyOpen.set(k, !verifyFull);
                  render();
                },
              },
              it.how_to_verify,
            )
          : null,
      ),
      h("div", { class: "vbtns" }, vbtn("fixed", "✓", "Fixed", "f"), vbtn("needs_work", "✗", "Needs work", "n")),
    ),
    hasDetails
      ? h(
          "div",
          { class: "item-more" },
          h(
            "button",
            {
              class: `more-toggle ${open ? "open" : ""}`,
              "aria-expanded": open ? "true" : "false",
              onclick: (e) => {
                e.stopPropagation();
                S.selected = i;
                S.expanded.set(k, !open);
                render();
              },
            },
            h("span", { class: "chev", "aria-hidden": "true" }, "›"),
            "details",
          ),
          open
            ? h(
                "div",
                { class: "item-body" },
                it.detail ? h("p", { class: "detail" }, it.detail) : null,
                (it.files || []).length ? h("div", { class: "files" }, it.files.map((f) => h("span", { class: "file mono", title: f }, f))) : null,
              )
            : null,
        )
      : null,
    v === "needs_work"
      ? h(
          "div",
          { class: "note" },
          h("textarea", {
            rows: 2,
            placeholder: "What's still wrong? (optional, goes to Claude)",
            value: noteVal,
            dataset: { focusKey: `note:${k}` },
            onclick: (e) => e.stopPropagation(),
            oninput: (e) => onNoteInput(i, it, e.target.value),
            onblur: () => flushNote(k),
          }),
          h("span", { class: "note-status" }, draft && draft.saving ? "Saving…" : draft && draft.dirty ? "Edited" : draft && draft.savedAt ? "Saved" : ""),
        )
      : null,
  );
}

// ------------------------------------------------------------------ "site is down" banner

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "0.0.0.0"]);
const UI_ORIGINS = new Set(["http://127.0.0.1:4100", "http://localhost:4100"]);
const isLocalSite = (url) => {
  try {
    const u = new URL(url);
    return (u.protocol === "http:" || u.protocol === "https:") && LOCAL_HOSTS.has(u.hostname) && !UI_ORIGINS.has(u.origin);
  } catch {
    return false;
  }
};

let siteSeq = 0;
let siteTimer = null;

/** Ask TanayOS whether the tab's local site is serving (it never starts anything here). */
async function checkSite() {
  clearTimeout(siteTimer);
  const seq = ++siteSeq;
  const tab = S.tab;
  const pid = S.projectId;
  if (S.view !== "project" || !tab || !tab.url || !pid || !isLocalSite(tab.url) || !backend.siteStatus) {
    if (S.site) {
      S.site = null;
      render();
    }
    return;
  }
  let st = null;
  try {
    st = await backend.siteStatus(pid, tab.url);
  } catch {
    st = null; // offline / not this project's origin: no banner
  }
  if (seq !== siteSeq || S.projectId !== pid) return;
  const prev = S.site;
  if (!st || st.state === "ready") {
    S.site = null;
    if (prev) {
      // it was down/starting and now serves: show the real page
      try {
        await backend.reloadTab(tab.id);
      } catch {}
    }
  } else if (st.state === "starting") {
    S.site = { state: "starting", detail: st.detail || "compiling", since: (prev && prev.since) || Date.now(), busy: false };
  } else {
    S.site = { state: "down", detail: st.detail || "", log_tail: st.log_tail || "", since: null, busy: false, failed: st.state === "failed" };
  }
  render();
  siteTimer = setTimeout(checkSite, S.site && S.site.state === "starting" ? 1000 : 6000);
}

async function startSite() {
  const tab = S.tab;
  if (!tab || !S.projectId || !S.site) return;
  S.site = { ...S.site, busy: true };
  render();
  try {
    const st = await backend.ensureSite(S.projectId, tab.url);
    if (st.state === "ready") {
      S.site = null;
      render();
      await backend.reloadTab(tab.id);
      return;
    }
    S.site = st.state === "failed"
      ? { state: "down", detail: st.detail || "", log_tail: st.log_tail || "", busy: false, failed: true }
      : { state: "starting", detail: st.detail || "starting", since: Date.now(), busy: false };
  } catch (e) {
    S.site = { ...S.site, busy: false };
    toast(`Couldn't start it: ${e.message || e}`);
  }
  render();
  clearTimeout(siteTimer);
  siteTimer = setTimeout(checkSite, 1000);
}

function siteBanner() {
  const s = S.site;
  if (!s) return null;
  if (s.state === "starting") {
    const secs = s.since ? Math.round((Date.now() - s.since) / 1000) : 0;
    return h(
      "div",
      { class: "site site-starting", role: "status" },
      h("span", { class: "site-spin", "aria-hidden": "true" }),
      h("span", null, `Starting the site… ${s.detail || "compiling"} (${secs}s). This tab reloads when it's ready.`),
    );
  }
  return h(
    "div",
    { class: "site site-down", role: "alert" },
    h(
      "div",
      { class: "site-row" },
      h("span", null, h("strong", null, s.failed ? "Site didn't come up" : "Site is down"), s.detail ? h("span", { class: "muted" }, ` — ${s.detail}`) : null),
      h("button", { class: "btn btn-primary btn-sm", disabled: !!s.busy, onclick: startSite }, s.busy ? "Starting…" : s.failed ? "Retry" : "Start it"),
    ),
    s.log_tail ? h("details", { class: "site-log" }, h("summary", null, "log"), h("pre", null, s.log_tail)) : null,
  );
}

function markSelected() {
  document.querySelectorAll(".item").forEach((el) => el.classList.toggle("selected", Number(el.dataset.index) === S.selected));
  const el = document.querySelector(`.item[data-index="${S.selected}"]`);
  if (el) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function renderFooter() {
  if (S.view !== "project") {
    $footer.hidden = true;
    return;
  }
  $footer.hidden = false;
  const r = S.ship && S.ship.report ? reviewOf(S.ship, { preferServer: S.pending.size === 0 }) : { needs_work: 0 };
  const n = r.needs_work;
  const nodes = [];

  if (S.sendResult) {
    nodes.push(h("div", { class: `send-result ${S.sendResult.kind}` }, S.sendResult.text));
  }

  if (S.confirm && n > 0) {
    nodes.push(
      h(
        "div",
        { class: "confirm" },
        h("div", { class: "confirm-title" }, `Send ${n} item${n === 1 ? "" : "s"} back to Claude?`),
        h("p", { class: "muted small" }, "Starts a follow-up run on this project with each ✗ item, its how-to-verify and your notes."),
        h("textarea", {
          rows: 2,
          placeholder: "Anything else for Claude? (optional)",
          value: S.sendNote,
          dataset: { focusKey: "sendnote" },
          oninput: (e) => (S.sendNote = e.target.value),
        }),
        h(
          "div",
          { class: "confirm-actions" },
          h("button", { class: "btn btn-ghost", onclick: () => { S.confirm = false; render(); } }, "Cancel"),
          h("button", { class: "btn btn-primary", disabled: S.sending, onclick: sendBack }, S.sending ? "Sending…" : "Send to Claude"),
        ),
      ),
    );
  }

  nodes.push(
    h(
      "div",
      { class: "footer-row" },
      h(
        "button",
        {
          class: "btn btn-primary btn-send",
          disabled: n === 0 || S.sending,
          title: n === 0 ? "Mark items ✗ Needs work to send them back" : "",
          onclick: () => {
            S.confirm = !S.confirm;
            S.sendResult = null;
            render();
            if (S.confirm) document.querySelector('[data-focus-key="sendnote"]')?.focus();
          },
        },
        n > 0 ? `Send ${n} back to Claude` : "Send back to Claude",
      ),
      h("a", { class: "btn btn-ghost", href: projectUiUrl(S.projectId), target: "_blank", title: "Open this project in TanayOS" }, "Open in TanayOS ↗"),
    ),
  );
  $footer.replaceChildren(...nodes);
}

function renderConn() {
  const labels = { connecting: "Connecting", live: "Live", reconnecting: "Reconnecting", offline: "Offline" };
  $conn.className = `conn conn-${S.conn}`;
  $conn.title = S.conn === "live" ? "Live updates from TanayOS" : S.conn === "offline" ? "TanayOS isn't reachable" : "Connecting to TanayOS…";
  $conn.querySelector(".conn-label").textContent = labels[S.conn] || S.conn;
}

// ------------------------------------------------------------------ data flow

function applyShip(ship, { fromServer = true } = {}) {
  if (!ship || ship.project_id !== S.projectId) return;
  const id = reportIdentity(ship);
  if (id !== S.reportKey) {
    // New run/report: reset per-item UI state.
    S.reportKey = id;
    S.expanded.clear();
    S.drafts.clear();
    S.pending.clear();
    S.selected = firstOpenIndex(ship);
    if (fromServer) S.sendResult = S.sendResult && S.sendResult.keep ? S.sendResult : null;
  }
  // Keep in-flight optimistic verdicts on top of whatever the server says meanwhile.
  const fixed = (ship.report && ship.report.fixed) || [];
  for (const [k, v] of S.pending) {
    const i = Number(k.split(":")[0]);
    if (fixed[i] && itemKey(i, fixed[i]) === k) Object.assign(fixed[i], { verdict: v, checked: v === "fixed" });
  }
  S.ship = ship;
  render();
}

function firstOpenIndex(ship) {
  const fixed = (ship && ship.report && ship.report.fixed) || [];
  const i = fixed.findIndex((it) => verdictOf(it) !== "fixed");
  return i < 0 ? 0 : i;
}

async function setVerdict(i, verdict) {
  const it = fixedItems()[i];
  if (!it) return;
  const k = itemKey(i, it);
  const prev = { verdict: verdictOf(it), checked: it.checked };
  const body = { section: "fixed", index: i, verdict };
  if (verdict === "needs_work") {
    const d = S.drafts.get(k);
    body.note = d ? d.text : it.note || "";
  }
  S.pending.set(k, verdict);
  Object.assign(it, { verdict, checked: verdict === "fixed" });
  if (verdict !== "needs_work" && S.confirm && reviewOf(S.ship, { preferServer: false }).needs_work === 0) S.confirm = false;
  if (verdict === "fixed") S.expanded.set(k, false);
  if (verdict === "needs_work") S.expanded.set(k, true);
  render();
  if (verdict === "needs_work") document.querySelector(`[data-focus-key="${CSS.escape("note:" + k)}"]`)?.focus({ preventScroll: true });
  try {
    const ship = await backend.verdict(S.projectId, body);
    if (S.pending.get(k) === verdict) S.pending.delete(k);
    if (ship && ship.project_id) {
      applyShip(ship);
      backend.notifyShip(ship);
    }
  } catch (e) {
    if (S.pending.get(k) === verdict) {
      S.pending.delete(k);
      const cur = fixedItems()[i];
      if (cur && itemKey(i, cur) === k) Object.assign(cur, prev);
      render();
    }
    toast(`Couldn't save: ${e.message || e}`);
  }
}

// Notes: debounced auto-save while typing, flushed on blur and before send-back.
const noteTimers = new Map();
function onNoteInput(i, it, text) {
  const k = itemKey(i, it);
  const d = S.drafts.get(k) || {};
  S.drafts.set(k, { ...d, text, dirty: true, index: i });
  const st = document.querySelector(`[data-focus-key="${CSS.escape("note:" + k)}"]`)?.parentElement?.querySelector(".note-status");
  if (st) st.textContent = "Edited";
  clearTimeout(noteTimers.get(k));
  noteTimers.set(k, setTimeout(() => flushNote(k), 700));
}

async function flushNote(k) {
  clearTimeout(noteTimers.get(k));
  noteTimers.delete(k);
  const d = S.drafts.get(k);
  if (!d || !d.dirty || d.saving) return d && d.saving ? d.saving : undefined;
  const it = fixedItems()[d.index];
  if (!it || itemKey(d.index, it) !== k) return;
  const text = d.text;
  const p = (async () => {
    try {
      const ship = await backend.verdict(S.projectId, { section: "fixed", index: d.index, verdict: "needs_work", note: text });
      const cur = S.drafts.get(k);
      if (cur) S.drafts.set(k, { ...cur, saving: null, dirty: cur.text !== text, savedAt: Date.now() });
      if (ship && ship.project_id) {
        applyShip(ship);
        backend.notifyShip(ship);
      } else render();
      if (S.drafts.get(k)?.dirty) flushNote(k);
    } catch (e) {
      const cur = S.drafts.get(k);
      if (cur) S.drafts.set(k, { ...cur, saving: null });
      render();
      toast(`Note not saved: ${e.message || e}`);
    }
  })();
  S.drafts.set(k, { ...d, saving: p });
  updateNoteStatus(k, "Saving…");
  return p;
}

function updateNoteStatus(k, text) {
  const st = document.querySelector(`[data-focus-key="${CSS.escape("note:" + k)}"]`)?.parentElement?.querySelector(".note-status");
  if (st) st.textContent = text;
}

async function sendBack() {
  if (S.sending) return;
  S.sending = true;
  render();
  try {
    await Promise.all([...S.drafts.keys()].map((k) => flushNote(k)));
    const note = S.sendNote.trim();
    const res = await backend.sendBack(S.projectId, note ? { note } : {});
    const n = res.items ?? reviewOf(S.ship).needs_work;
    S.sendResult = {
      kind: "ok",
      keep: true,
      text:
        res.status === "queued"
          ? `Queued #${res.position ?? "?"} — Claude picks up ${n} item${n === 1 ? "" : "s"} when the current run finishes.`
          : `Started — Claude is working on ${n} item${n === 1 ? "" : "s"}. Progress shows in TanayOS.`,
    };
    S.confirm = false;
    S.sendNote = "";
  } catch (e) {
    S.sendResult = { kind: "err", text: e.status === 409 ? e.message || "Nothing marked needs work." : `Couldn't send: ${e.message || e}` };
  } finally {
    S.sending = false;
    render();
  }
}

// ------------------------------------------------------------------ matching the active tab

let matchSeq = 0;
let matchTimer = null;
function scheduleRematch(fresh = false) {
  clearTimeout(matchTimer);
  matchTimer = setTimeout(() => rematch(fresh === true), 200);
}

async function rematch(fresh) {
  const seq = ++matchSeq;
  let tab;
  try {
    tab = await backend.activeTab();
  } catch {
    tab = null;
  }
  if (seq !== matchSeq) return;
  S.tab = tab;
  if (!tab || !tab.url || !pageOrigin(tab.url)) {
    showNoMatch();
    return;
  }
  if (fresh && S.view === "offline") {
    S.view = "loading";
    render();
  }
  let entry;
  try {
    entry = await backend.match(tab.id, tab.url, fresh);
  } catch {
    entry = { offline: true, result: null };
  }
  if (seq !== matchSeq) return;
  if (!entry || entry.offline) {
    S.view = "offline";
    S.projectId = null;
    S.site = null;
    render();
    return;
  }
  if (!entry.result) {
    showNoMatch();
    return;
  }
  const r = entry.result;
  const changed = r.project_id !== S.projectId;
  if (changed) {
    S.projectId = r.project_id;
    S.reportKey = null;
    S.confirm = false;
    S.sendResult = null;
    S.sendNote = "";
    S.color = colors.get(r.project_id) || null;
    loadColor(r.project_id);
  }
  S.projectName = r.project_name || r.project_id;
  S.pinned = !!r.pinned;
  S.view = "project";
  applyShip(r.ship);
  checkSite();
}

function showNoMatch() {
  S.view = "nomatch";
  S.projectId = null;
  S.ship = null;
  S.site = null;
  render();
}

async function loadColor(pid) {
  if (colors.has(pid)) return;
  try {
    const d = await backend.project(pid);
    const c = d && (d.project ? d.project.color : d.color);
    if (c && /^#[0-9a-f]{3,8}$/i.test(c)) {
      colors.set(pid, c);
      if (S.projectId === pid) {
        S.color = c;
        applyAccent();
      }
    }
  } catch {}
}

function onEvent(ev) {
  if (!ev || !ev.type) return;
  if (ev.type === "hello") {
    const ships = ev.data && ev.data.ship;
    if (S.projectId && ships && ships[S.projectId]) applyShip(ships[S.projectId]);
    if (S.view === "offline" || S.view === "loading") rematch(true);
    return;
  }
  if (ev.type === "project.updated" || ev.type === "project.created") {
    if (backend.notifyOriginsStale) backend.notifyOriginsStale();
    if (S.view === "nomatch") scheduleRematch(true);
    return;
  }
  if (ev.type === "ship.updated") {
    const ship = shipFromEvent(ev);
    if (!ship) return;
    if (ship.project_id === S.projectId) applyShip(ship);
    else if (S.view === "nomatch") scheduleRematch(true); // a push may have just registered this origin's link
  }
}

// ------------------------------------------------------------------ keyboard

document.addEventListener("keydown", (e) => {
  const t = e.target;
  const typing = t && (t.tagName === "TEXTAREA" || t.tagName === "INPUT" || t.isContentEditable);
  if (typing) {
    if (e.key === "Escape") t.blur();
    return;
  }
  if (e.metaKey || e.ctrlKey || e.altKey || S.view !== "project") return;
  const items = fixedItems();
  if (!items.length) return;
  const it = items[S.selected];
  const v = it ? (S.pending.get(itemKey(S.selected, it)) ?? verdictOf(it)) : null;
  switch (e.key) {
    case "j":
    case "ArrowDown":
      S.selected = Math.min(items.length - 1, S.selected + 1);
      markSelected();
      break;
    case "k":
    case "ArrowUp":
      S.selected = Math.max(0, S.selected - 1);
      markSelected();
      break;
    case "f":
      if (it) setVerdict(S.selected, v === "fixed" ? "unchecked" : "fixed");
      break;
    case "n":
      if (it) setVerdict(S.selected, v === "needs_work" ? "unchecked" : "needs_work");
      break;
    case "o":
    case "Enter":
      if (it) {
        S.expanded.set(itemKey(S.selected, it), !isExpanded(it, S.selected));
        render();
      }
      break;
    default:
      return;
  }
  e.preventDefault();
});

// ------------------------------------------------------------------ boot

async function boot() {
  if (MOCK) {
    const { createMockBackend } = await import("./lib/mock.js");
    backend = createMockBackend(MOCK);
    document.documentElement.classList.add("is-mock");
  } else if (hasChrome) {
    backend = realBackend();
  } else {
    S.view = "offline";
    render();
    toast("Open this page as the extension's side panel, or add ?mock=1.", "info");
    return;
  }
  render();
  renderConn();
  backend.onTabChange(() => scheduleRematch(false));
  backend.connect(onEvent, (status) => {
    const was = S.conn;
    S.conn = status;
    renderConn();
    if (status === "live" && was !== "live" && S.view === "offline") rematch(true);
  });
  await rematch(true);
}

boot();
