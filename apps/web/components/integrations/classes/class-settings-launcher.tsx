"use client";

// Mounts the Classes UI that lives outside the sidebar list: the Class settings sheet, and a "Class settings" button
// in the chat header (top-right of [data-chat-root]) whenever the open chat is a class's. Mounted once from the
// sidebar so the chat view doesn't need to know about classes.

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { SlidersHorizontal } from "lucide-react";
import { useStore } from "@/lib/store";
import { isClassId, topicOfChat } from "@/lib/topics";
import { ClassSettingsSheet } from "./class-settings-sheet";
import { openClassSettings, useLoadClasses } from "./use-classes";

/** The open chat's class id, or null. */
export function useActiveClass(): string | null {
  return useStore((s) => {
    const t = s.activeConversation ? topicOfChat(s.activeConversation, s) : s.draftTopic;
    return isClassId(t) ? t : null;
  });
}

function useChatRoot(enabled: boolean): HTMLElement | null {
  const [root, setRoot] = useState<HTMLElement | null>(null);
  useEffect(() => {
    if (!enabled) return;
    // the chat view mounts/unmounts with navigation: follow whichever [data-chat-root] is in the page
    const sync = () => {
      const el = document.querySelector<HTMLElement>("[data-chat-root]");
      setRoot((prev) => (prev === el ? prev : el));
    };
    const raf = requestAnimationFrame(sync);
    const obs = new MutationObserver(sync);
    obs.observe(document.body, { childList: true, subtree: true });
    return () => {
      cancelAnimationFrame(raf);
      obs.disconnect();
    };
  }, [enabled]);
  return enabled && root?.isConnected ? root : null;
}

export function ClassesLayer() {
  useLoadClasses();
  const active = useActiveClass();
  const root = useChatRoot(!!active);
  return (
    <>
      <ClassSettingsSheet />
      {active &&
        root &&
        createPortal(
          <div className="pointer-events-none absolute inset-x-0 top-0 z-20">
            <div className="mx-auto flex w-full max-w-[760px] justify-end px-4 pt-3 sm:px-6">
              <button
                type="button"
                onClick={() => openClassSettings(active)}
                data-class-settings-button
                aria-label="Class settings"
                className="pointer-events-auto flex items-center gap-1.5 rounded-full border border-white/[0.1] bg-black/35 px-2.5 py-1 text-[12px] text-white/75 backdrop-blur-md transition-colors hover:border-white/20 hover:bg-black/50 hover:text-white"
              >
                <SlidersHorizontal className="size-3.5" />
                <span className="hidden sm:inline">Class settings</span>
              </button>
            </div>
          </div>,
          root,
        )}
    </>
  );
}
