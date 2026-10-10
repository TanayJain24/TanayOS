"use client";

// "Install TanayOS" (PWA): Chrome fires `beforeinstallprompt` once per page load when the app is installable.
// We stash it at startup (Providers) so Settings can show it later via a button.

import { useSyncExternalStore } from "react";

interface BeforeInstallPromptEvent extends Event {
  prompt(): Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

export type InstallState = "installed" | "available" | "unavailable";

let deferred: BeforeInstallPromptEvent | null = null;
let installed = false;
const subs = new Set<() => void>();
const emit = () => subs.forEach((f) => f());

const STANDALONE = "(display-mode: standalone), (display-mode: window-controls-overlay), (display-mode: minimal-ui)";

/** Start listening (call once on mount); returns a cleanup. */
export function listenForInstallPrompt(): () => void {
  const onPrompt = (e: Event) => {
    e.preventDefault(); // keep it for our button instead of Chrome's mini-infobar
    deferred = e as BeforeInstallPromptEvent;
    emit();
  };
  const onInstalled = () => {
    deferred = null;
    installed = true;
    emit();
  };
  window.addEventListener("beforeinstallprompt", onPrompt);
  window.addEventListener("appinstalled", onInstalled);
  return () => {
    window.removeEventListener("beforeinstallprompt", onPrompt);
    window.removeEventListener("appinstalled", onInstalled);
  };
}

function snapshot(): InstallState {
  if (installed || window.matchMedia(STANDALONE).matches) return "installed";
  return deferred ? "available" : "unavailable";
}

export function useInstallState(): InstallState {
  return useSyncExternalStore(
    (f) => {
      subs.add(f);
      return () => subs.delete(f);
    },
    snapshot,
    () => "unavailable",
  );
}

/** Show Chrome's install dialog. Resolves to the user's choice, or null if Chrome hasn't offered it. */
export async function promptInstall(): Promise<"accepted" | "dismissed" | null> {
  const e = deferred;
  if (!e) return null;
  deferred = null; // a prompt event can only be used once
  emit();
  await e.prompt();
  const { outcome } = await e.userChoice;
  return outcome;
}
