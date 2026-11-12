# TanayOS Verify (Chrome extension)

A Chrome **side panel** that shows what Claude says it fixed (the `ship-report` of the last run) next to the
staging / localhost tab. For each item, mark **✓ Fixed** or **✗ Needs work** (with an optional note). Results sync to
TanayOS live, and **Send N back to Claude** starts a follow-up run for the ✗ items.

The panel is part of Chrome's own UI. Nothing is injected into the site you're checking.

## Install (once)

1. Open `chrome://extensions` and turn on **Developer mode** (top right).
2. Click **Load unpacked** and select this `extension/` folder.
3. Pin it: puzzle-piece menu → pin **TanayOS Verify**.
4. Start TanayOS (`scripts/dev.sh`). The API must be on `127.0.0.1:4200`.

After you edit files here, click the reload icon on the extension card. Also reload any open TanayOS tab, because its
bridge script is replaced.

## Use

- Open the project's staging or localhost tab and click the TanayOS icon. The checklist opens in the side panel.
  The icon badge shows how many items are left to check (blue), how many need work (red), or ✓ when everything is verified.
- Or click **Verify on staging** in TanayOS. That opens the URL in a new tab with the panel already open (see below).
- Keyboard (when you're not typing in a note): `j`/`k` move, `f` toggles Fixed, `n` toggles Needs work, `o`/Enter
  expands details, Esc leaves a note field.
- The panel stays open when you switch tabs and re-matches the new tab. On unrelated sites it says
  "Not a TanayOS project page".

## What it can access

| Permission | Why |
|---|---|
| `sidePanel` | The checklist UI. |
| `tabs` | Reads the **URL** of the active tab so it can ask TanayOS whether that page belongs to a project. It cannot read page contents. |
| `storage` | Remembers which tab was opened for which project (session storage), plus a one-time hint flag. |
| host `127.0.0.1:4200`, `localhost:4200` | Talks to the local TanayOS API and WebSocket. Nothing else is contacted. |
| content script on `127.0.0.1:4100`, `localhost:4100` only | The TanayOS web UI bridge for "Verify on staging". It never runs on project sites. |
| content script on `https://www.gradescope.com/*` only | Gradescope deadline sync (see below). Reads your assignment list on Gradescope pages you open yourself. It never runs on any other site. |
| `contextMenus` | The right-click item **Send this paper to TanayOS** / **Send linked paper to TanayOS**. |
| `activeTab` + `scripting` | When you click that menu item, Chrome lets the extension into **that one tab** so it can download the paper's PDF there. Nothing runs on a page unless you ask. |
| optional: any `http(s)` site, asked **per site** | The side panel's **Send this paper** button asks once per site (“Allow on openreview.net?”). Never granted up front; remove sites in the extension's details page. |

There is no remote code, no analytics and no CDN. The CSP limits `connect-src` to the local TanayOS API.

## How it works

- `background.js` (service worker) sets `openPanelOnActionClick`. When you switch tabs or a URL changes, it waits
  250 ms, then matches the tab's origin **locally** against `GET /api/review/origins` (refreshed every 60 s, and when the
  panel sees `ship.updated` / `project.updated`). Only tabs whose origin is in that list trigger
  `GET /api/review/match?origin=<scheme://host:port>` — never a path or query string; any other tab (Gemini, Overleaf,
  OAuth redirects, …) causes no request at all. Answers are cached per origin for 30 s (5 s when offline) and drive the
  per-tab badge and tooltip. Tabs opened through "Verify on staging" are tied to their project, so they match even if
  the origin isn't registered.
- `sidepanel.html/js/css` resolves the active tab through the background (sharing its cache) and renders the
  `ShipState`. It holds the WebSocket `ws://127.0.0.1:4200/ws`, applies `ship.updated` for the current project (data is a
  `ShipState` or `{ship}`), and reconnects with exponential backoff up to 15 s. Clicks update the screen immediately and
  `POST …/ship/report/verdict`; if that fails, the change is undone and an error toast appears. Notes save 700 ms after
  you stop typing, when the field loses focus, and before a send-back.
  Send-back calls `POST …/ship/send-back {note?}` and shows "Started" or "Queued #n".
- `content/tanayos-bridge.js` runs only on the TanayOS UI origin (see the handshake below).

### "Verify on staging" handshake (TanayOS web UI)

- Detect: `document.documentElement.dataset.tanayosExtension === "1"` (also `…Version`). You can also post
  `{type: "tanayos:ping"}` and receive `{type: "tanayos:pong", version}`.
- Open: in the button's **click handler**, call `window.postMessage({type: "tanayos:verify", url, projectId}, "*")`.
  Do it synchronously, without an `await` before it, so the user gesture is still valid.
- Result: you receive `{type: "tanayos:verify:result", ok, panelOpened, tabId, hint, error}`. If `panelOpened` is
  false, show `hint` once ("Click the TanayOS icon in the toolbar to open the checklist").

Opening the panel: the service worker calls `chrome.sidePanel.open({windowId})` **synchronously** inside `onMessage`,
before any `await`. Chrome passes the click's user gesture through `runtime.sendMessage` from a content script, so
this works in current Chrome (116+). It opens the window-level panel first and then creates the tab. Because the panel
belongs to the window, it shows the new active tab. If Chrome rejects the call, the fallback runs: the new tab is
still opened and pinned to the project, its badge shows `•`, and the web UI receives `panelOpened: false` plus the hint.

The panel is window-level (`side_panel.default_path`) instead of per-tab `setOptions({tabId})`. A tab-specific panel
closes when you switch tabs; the global panel stays open and re-matches each tab.

## Send a paper to TanayOS

For papers TanayOS can't download itself (OpenReview, journal sites, anything behind a login or a bot check):

- **Right-click** on the paper's page, on its PDF, or on a “PDF” link → **Send this paper to TanayOS** (or
  **Send linked paper to TanayOS**). TanayOS opens on the paper while Gemini summarizes it.
- Or open the side panel on that tab → **Send this paper to TanayOS** (first time on a site, Chrome asks for that site).

The toolbar badge shows **…** while sending, **✓** when TanayOS has it, **!** with the reason in the tooltip if it failed.

How: `lib/papers.js` runs a small script **in that tab** that fetches the PDF same-origin with your normal session
(arXiv / OpenReview pages map to their PDF link; other publishers via the `citation_pdf_url` meta tag; otherwise the
page itself if it's a PDF), then uploads the bytes to `POST /api/integrations/papers/upload?url=<page>&filename=…` on
127.0.0.1:4200. If Chrome won't let it script the tab (some built-in viewers) and you've allowed that site, the service
worker downloads it instead (still your browser and cookies). PDFs over 19 MB are refused (Gemini's inline limit).

## Gradescope deadline sync

TanayOS has no Gradescope password and never logs in for you. Instead, `content/gradescope.js` runs on Gradescope
pages that **you** open while logged in:

- **Course page** (`/courses/<id>`): reads the student assignments table: name, due date (not the late due date),
  submission status ("Submitted", "No Submission", or a score) and the assignment link.
- **Dashboard** (`/` or `/account`): reads the course list (short name like "CS 37300", title, term). For the
  current term's courses it then loads each course page with your existing session and reads the same table. These
  are same-origin GETs, one at a time, at most 12 courses, and at most once every 20 minutes. So opening Gradescope
  once syncs every class.

The script sends that list to the service worker. The service worker accepts it only from a Gradescope tab and POSTs
it to `http://127.0.0.1:4200/api/integrations/school/gradescope/sync`. That's the local TanayOS and nothing else.
Grades details, submissions, files and other pages are never read. The toolbar badge on Gradescope tabs shows how
long ago the last sync was (`now`, `5m`, `3h`, …, green), or `!` (red) if TanayOS wasn't reachable. Hover it for the
exact time and the assignment count.

The manifest change is just one extra `content_scripts` entry. `permissions` and `host_permissions` are unchanged.
**After updating, click reload on the extension card** in `chrome://extensions`, then reload any open Gradescope tab.

## Dev / visual check without Chrome APIs

```bash
python3 extension/dev/check.py          # manifest JSON, referenced files, imports, no eval/remote code
python3 extension/dev/make_icons.py     # regenerate icons/ (pure stdlib, no PIL needed)
cd extension && python3 -m http.server 8765 --bind 127.0.0.1
# open http://127.0.0.1:8765/sidepanel.html?mock=1   (also ?mock=offline | nomatch | noreport | done)
```

Mock mode uses in-file sample data (`lib/mock.js`) and contacts no server.

Gradescope parser: with the same server running, open `http://127.0.0.1:8765/dev/gradescope-fixture.html`. It fakes a
course page, stubs the Chrome APIs and prints the payload the content script would send.
