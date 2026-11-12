// "Send paper to TanayOS": the PDF is downloaded INSIDE the tab you're on (your normal browser session, so sites
// that block scripts or need your login work), then handed to the local TanayOS API, which summarizes it.
// Nothing is sent anywhere except 127.0.0.1:4200. Used by the service worker (context menu + side panel requests).

import { API, pageOrigin } from "./api.js";

export const MAX_PDF_BYTES = 19 * 1024 * 1024; // same limit as TanayOS (Gemini inline requests)
const UI_PORTS = new Set(["4100", "4200"]);

/** PDF links worth trying for a page, best first (built from the page's own origin — no hard-coded hosts). */
export function pdfCandidates(pageUrl) {
  let u;
  try {
    u = new URL(pageUrl);
  } catch {
    return [];
  }
  const out = [];
  const host = u.hostname.replace(/^www\./, "");
  if (host === "arxiv.org" || host === "export.arxiv.org") {
    const m = u.pathname.match(/^\/(?:abs|pdf|html)\/(.+?)(?:\.pdf)?\/?$/);
    if (m) out.push(`${u.origin}/pdf/${m[1]}`);
  }
  if (host === "openreview.net") {
    const id = u.searchParams.get("id");
    if (id) out.push(`${u.origin}/pdf?id=${encodeURIComponent(id)}`);
  }
  out.push(u.href.split("#")[0]);
  return [...new Set(out)];
}

/** Can we even try on this tab? (http(s), not TanayOS itself) */
export function sendable(url) {
  const origin = pageOrigin(url || "");
  if (!origin) return false;
  const u = new URL(url);
  return !((u.hostname === "127.0.0.1" || u.hostname === "localhost") && UI_PORTS.has(u.port));
}

/** Rough "this looks like a paper" for the side panel's wording (any page can still be tried). */
export function looksLikePaper(url) {
  if (!sendable(url)) return false;
  const u = new URL(url);
  const host = u.hostname.replace(/^www\./, "");
  return (
    /\.pdf$/i.test(u.pathname) ||
    /(^|\.)(arxiv\.org|openreview\.net|semanticscholar\.org|aclanthology\.org|proceedings\.(mlr\.press|neurips\.cc)|dl\.acm\.org|ieeexplore\.ieee\.org|link\.springer\.com|sciencedirect\.com|nature\.com|biorxiv\.org|medrxiv\.org|papers\.nips\.cc|jmlr\.org|doi\.org)$/.test(host) ||
    /\/pdf\b/.test(u.pathname)
  );
}

// Runs IN THE TAB (isolated world): fetch the PDF same-origin with the page's own session. Must be self-contained.
async function fetchPdfInPage(candidates, maxBytes) {
  const list = [...candidates];
  const meta = document.querySelector('meta[name="citation_pdf_url"]');
  if (meta && meta.content) {
    try {
      list.splice(Math.min(1, list.length), 0, new URL(meta.content, location.href).href);
    } catch {
      /* ignore */
    }
  }
  const tried = [];
  for (const url of [...new Set(list)]) {
    try {
      const r = await fetch(url, { credentials: "include" });
      if (!r.ok) {
        tried.push(`HTTP ${r.status}`);
        continue;
      }
      const buf = await r.arrayBuffer();
      if (buf.byteLength > maxBytes) return { error: "That PDF is over 19 MB — too big for Gemini in one go." };
      const bytes = new Uint8Array(buf);
      const head = String.fromCharCode(...bytes.subarray(0, 1024)).trimStart();
      if (!head.startsWith("%PDF")) {
        tried.push("not a PDF");
        continue;
      }
      let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      return { ok: true, url, b64: btoa(bin) };
    } catch (e) {
      tried.push(e && e.name === "TypeError" ? "blocked (different site)" : String(e));
    }
  }
  return { error: `Couldn't find a PDF on this page (${tried.join(", ") || "nothing to try"}).` };
}

/** Fallback when the tab can't be scripted: only for sites the user allowed (optional host permission). */
async function fetchPdfFromExtension(candidates) {
  const tried = [];
  for (const url of candidates) {
    const origin = pageOrigin(url);
    if (!origin) continue;
    let allowed = false;
    try {
      allowed = await chrome.permissions.contains({ origins: [`${origin}/*`] });
    } catch {
      /* ignore */
    }
    if (!allowed) continue;
    try {
      const r = await fetch(url, { credentials: "include" });
      if (!r.ok) {
        tried.push(`HTTP ${r.status}`);
        continue;
      }
      const bytes = new Uint8Array(await r.arrayBuffer());
      if (bytes.byteLength > MAX_PDF_BYTES) return { error: "That PDF is over 19 MB — too big for Gemini in one go." };
      if (!String.fromCharCode(...bytes.subarray(0, 1024)).trimStart().startsWith("%PDF")) {
        tried.push("not a PDF");
        continue;
      }
      return { ok: true, url, bytes };
    } catch (e) {
      tried.push(String(e));
    }
  }
  return tried.length ? { error: `Couldn't download the PDF (${tried.join(", ")}).` } : null;
}

function b64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function fileName(url) {
  try {
    const last = decodeURIComponent(new URL(url).pathname.split("/").filter(Boolean).pop() || "");
    return /\.pdf$/i.test(last) ? last : `${last || "paper"}.pdf`;
  } catch {
    return "paper.pdf";
  }
}

/**
 * Download the paper in `tabId` and upload it to TanayOS.
 * @param {{tabId:number, pageUrl:string, linkUrl?:string}} opts  linkUrl: a right-clicked link (else the page itself)
 * @returns {Promise<{ok:true, paper:object, existing:boolean} | {ok:false, error:string}>}
 */
export async function sendPaper({ tabId, pageUrl, linkUrl }) {
  const target = linkUrl || pageUrl;
  if (!sendable(target)) return { ok: false, error: "This isn't a web page with a paper on it." };
  let res;
  try {
    const [inj] = await chrome.scripting.executeScript({
      target: { tabId },
      func: fetchPdfInPage,
      args: [pdfCandidates(target), MAX_PDF_BYTES],
    });
    res = inj && inj.result;
  } catch (e) {
    // e.g. some built-in viewers can't be scripted: with the site allowed, download from the extension instead
    // (still your browser + your cookies for that site)
    res = await fetchPdfFromExtension(pdfCandidates(target));
    if (!res) {
      return {
        ok: false,
        error: `Chrome didn't let TanayOS read this tab (${(e && e.message) || e}). Download the PDF and use Upload PDF on the Papers page.`,
      };
    }
  }
  if (!res || !res.ok) return { ok: false, error: (res && res.error) || "Couldn't download the PDF." };

  const qs = new URLSearchParams({ url: target, filename: fileName(res.url) });
  try {
    const r = await fetch(`${API}/api/integrations/papers/upload?${qs}`, {
      method: "POST",
      headers: { "content-type": "application/pdf" },
      body: res.bytes || b64ToBytes(res.b64),
    });
    const data = await r.json().catch(() => null);
    if (!r.ok) return { ok: false, error: (data && data.detail) || `TanayOS said HTTP ${r.status}` };
    return { ok: true, paper: data.paper, existing: data.existing };
  } catch {
    return { ok: false, error: "TanayOS isn't running (couldn't reach 127.0.0.1:4200)." };
  }
}
