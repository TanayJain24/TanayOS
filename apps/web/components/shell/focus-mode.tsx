"use client";

// Mirrors the effects settings onto <html> (data-effects, data-focus) so plain CSS can react, owns the focus-mode
// shortcuts (F, ⌘⇧F, Esc — rebindable, see lib/keybinds) and shows the small "Focus · press F to exit" pill.
// The hiding itself is CSS (globals.css → "focus mode"), keyed off the data-shell wrappers in app/layout.tsx.

import { useEffect } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { useEffects, useEffectsStore } from "@/lib/effects";
import { play } from "@/lib/sound";
import { formatKeybind, useBindings, useIsMac, useKeybind } from "@/lib/keybinds";
import { useStore } from "@/lib/store";

/** An open dialog / popover / menu gets Esc first. */
const overlayOpen = () => !!document.querySelector("[role='dialog'], [role='alertdialog'], [role='menu'], [data-palette]");

export function FocusMode() {
  const focus = useEffectsStore((s) => s.focus);
  const setFocus = useEffectsStore((s) => s.setFocus);
  const { level } = useEffects();

  useEffect(() => {
    document.documentElement.dataset.effects = level;
  }, [level]);

  useEffect(() => {
    const html = document.documentElement;
    if (focus) html.setAttribute("data-focus", "");
    else html.removeAttribute("data-focus");
  }, [focus]);

  // F / ⌘⇧F toggle (rebindable in Settings → Keyboard shortcuts); plain keys never fire while typing
  useKeybind("focus", (e) => {
    if (!e.metaKey && !e.ctrlKey && overlayOpen()) return false;
    useEffectsStore.getState().setFocus(!useEffectsStore.getState().focus);
    play("tick");
  });
  // Esc leaves focus mode even from the (auto-focused) chat composer, then closes the slide-overs
  useKeybind("escape", () => {
    if (overlayOpen()) return false;
    if (useEffectsStore.getState().focus) {
      useEffectsStore.getState().setFocus(false);
      return;
    }
    const s = useStore.getState();
    if (s.sidebarOpen || s.railOpen) {
      s.set({ sidebarOpen: false, railOpen: false });
      return;
    }
    return false;
  });
  const exitKeys = useBindings("focus");
  const mac = useIsMac();

  return (
    <AnimatePresence>
      {focus && (
        <motion.button
          type="button"
          onClick={() => setFocus(false)}
          initial={{ opacity: 0, y: -6, filter: "blur(4px)" }}
          animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
          exit={{ opacity: 0, y: -6, filter: "blur(4px)" }}
          transition={{ duration: level === "off" ? 0 : 0.25, ease: [0.22, 1, 0.36, 1] }}
          className="glass fixed top-[66px] left-1/2 z-40 -translate-x-1/2 hidden items-center gap-2 rounded-full px-3 py-1.5 font-mono text-[11px] text-white/60 hover:text-white/90 md:flex"
          title="Exit focus mode"
        >
          <span className="size-1.5 rounded-full bg-[#7c9cff] shadow-[0_0_8px_#7c9cff]" />
          Focus <span className="text-white/30">·</span> press <kbd className="rounded border border-white/15 px-1 text-white/80">{exitKeys[0] ? formatKeybind(exitKeys[0], mac) : "Esc"}</kbd> to exit
        </motion.button>
      )}
    </AnimatePresence>
  );
}
