// Runs ONLY on the TanayOS web UI (http://127.0.0.1:4100, http://localhost:4100). Never on project sites.
// Handshake:
//   - sets <html data-tanayos-extension="1" data-tanayos-extension-version="x.y.z"> so the UI can detect us
//   - page → window.postMessage({type: "tanayos:ping"}, "*")        ⇒ {type: "tanayos:pong", version}
//   - page → window.postMessage({type: "tanayos:verify", url, projectId}, "*")
//                                                                   ⇒ {type: "tanayos:verify:result", ok, panelOpened, tabId, hint, error}
// It reads nothing from the page except these messages.
(() => {
  const version = chrome.runtime.getManifest().version;
  const mark = () => {
    const el = document.documentElement;
    if (!el) return;
    el.dataset.tanayosExtension = "1";
    el.dataset.tanayosExtensionVersion = version;
  };
  mark();
  // React/Next can re-render <html> attributes on hydration; re-apply if they get dropped.
  new MutationObserver(() => {
    if (document.documentElement && document.documentElement.dataset.tanayosExtension !== "1") mark();
  }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-tanayos-extension"] });

  const reply = (data) => window.postMessage(data, location.origin);

  window.addEventListener("message", (ev) => {
    if (ev.source !== window || ev.origin !== location.origin) return;
    const d = ev.data;
    if (!d || typeof d !== "object") return;
    if (d.type === "tanayos:ping") {
      reply({ type: "tanayos:pong", version });
      return;
    }
    if (d.type !== "tanayos:verify") return;
    let url;
    try {
      url = new URL(String(d.url));
      if (url.protocol !== "http:" && url.protocol !== "https:") throw new Error("bad scheme");
    } catch {
      reply({ type: "tanayos:verify:result", ok: false, panelOpened: false, error: "invalid url" });
      return;
    }
    // Sent synchronously from the page's click handler, so Chrome relays the user gesture to the service worker,
    // which calls chrome.sidePanel.open() before doing anything async.
    try {
      chrome.runtime.sendMessage(
        { type: "verify-open", url: url.href, projectId: d.projectId ? String(d.projectId) : null },
        (res) => {
          const err = chrome.runtime.lastError;
          reply({
            type: "tanayos:verify:result",
            ok: !!(res && res.ok),
            panelOpened: !!(res && res.panelOpened),
            tabId: res ? res.tabId : null,
            hint: res ? res.hint : "Click the TanayOS icon in the toolbar to open the checklist.",
            error: err ? err.message : res && res.error,
          });
        },
      );
    } catch (e) {
      // Extension was reloaded: this old content script is orphaned until the TanayOS tab reloads.
      reply({ type: "tanayos:verify:result", ok: false, panelOpened: false, error: "Extension reloaded — refresh this page." });
    }
  });
})();
