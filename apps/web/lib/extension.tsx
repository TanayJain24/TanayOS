"use client";

// The TanayOS Verify Chrome extension (repo: extension/). Its content script marks this page with
// <html data-tanayos-extension="1">; when present, "Verify on staging" hands the URL to the extension (it opens the
// tab + its side-panel checklist). Without it we just open a new tab and suggest installing it once.

import { useSyncExternalStore } from "react";
import Link from "next/link";
import { toast } from "sonner";
import { PanelRight } from "lucide-react";
import { launchHref } from "./launch";

const TIP_KEY = "tanayos.verifyExtensionTip";
const HINT_KEY = "tanayos.verifyPanelHint";
const RESULT_TIMEOUT_MS = 5000;

interface VerifyResult {
  type: "tanayos:verify:result";
  ok?: boolean;
  panelOpened?: boolean;
  tabId?: number;
  hint?: string;
  error?: string;
}

export const isExtensionInstalled = (): boolean =>
  typeof document !== "undefined" && document.documentElement.dataset.tanayosExtension === "1";

function subscribe(cb: () => void) {
  const mo = new MutationObserver(cb);
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-tanayos-extension"] });
  return () => mo.disconnect();
}

/** Live: flips to true as soon as the extension's content script marks the page. */
export const useExtensionDetected = (): boolean => useSyncExternalStore(subscribe, isExtensionInstalled, () => false);

function showInstallTipOnce() {
  try {
    if (localStorage.getItem(TIP_KEY) === "1") return;
    localStorage.setItem(TIP_KEY, "1");
  } catch {
    /* storage unavailable: still show it this once */
  }
  toast.custom(
    (id) => (
      <div className="flex w-[min(356px,calc(100vw-24px))] items-start gap-3 rounded-xl border border-[#a78bfa]/40 bg-[#0e0c14]/95 p-3.5 shadow-2xl backdrop-blur">
        <div className="mt-0.5 rounded-md bg-[#a78bfa]/15 p-1.5 text-[#c4b5fd]">
          <PanelRight className="size-4" />
        </div>
        <div className="min-w-0 flex-1 text-[12.5px] leading-relaxed text-white/75">
          Install the TanayOS Verify extension for the side-panel checklist.{" "}
          <Link href="/settings#extension" onClick={() => toast.dismiss(id)} className="text-[#c4b5fd] underline-offset-2 hover:underline">
            Settings → Browser extension
          </Link>
        </div>
      </div>
    ),
    { duration: 9000 },
  );
}

/** One-shot listener for the extension's {type:"tanayos:verify:result"} reply. */
function awaitVerifyResult(url: string) {
  // `url` is the /launch page for the site (starts it if needed), never the raw localhost URL
  const done = () => {
    window.removeEventListener("message", onMessage);
    clearTimeout(timer);
  };
  const onMessage = (e: MessageEvent) => {
    if (e.source !== window || (e.data as VerifyResult | null)?.type !== "tanayos:verify:result") return;
    done();
    const r = e.data as VerifyResult;
    if (r.ok === false) {
      // no longer inside the click, so a popup blocker may stop this (and noopener hides the result):
      // the toast keeps a manual "Open site" link either way
      window.open(url, "_blank", "noopener,noreferrer");
      toast.error("The Verify extension couldn't open the checklist", {
        description: r.error || undefined,
        action: { label: "Open site", onClick: () => window.open(url, "_blank", "noopener,noreferrer") },
      });
      return;
    }
    if (r.panelOpened === false && r.hint) showPanelHintOnce(r.hint);
  };
  const timer = setTimeout(done, RESULT_TIMEOUT_MS);
  window.addEventListener("message", onMessage);
}

function showPanelHintOnce(hint: string) {
  try {
    if (localStorage.getItem(HINT_KEY) === "1") return;
    localStorage.setItem(HINT_KEY, "1");
  } catch {
    /* storage unavailable: show it this once */
  }
  toast(hint, { duration: 9000 });
}

/**
 * "Verify on staging". Call synchronously from a click handler only (popup blockers / user activation).
 * Extension installed → it opens the tab + side panel; otherwise a plain new tab (+ a one-time install tip).
 */
export function verifyOnStaging(url: string | null | undefined, projectId: string): "extension" | "tab" | null {
  if (!url) return null;
  if (isExtensionInstalled()) {
    awaitVerifyResult(launchHref(projectId, url));
    // synchronous: the extension needs the click's user activation to open the side panel.
    // With a projectId the extension opens TanayOS /launch for `url` (starts the site, waits, redirects).
    window.postMessage({ type: "tanayos:verify", url, projectId }, "*");
    return "extension";
  }
  window.open(launchHref(projectId, url), "_blank", "noopener,noreferrer");
  showInstallTipOnce();
  return "tab";
}
