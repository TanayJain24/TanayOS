"use client";

// Global handlers for the app-wide shortcuts in lib/keybinds (new topic, next/previous topic, sidebar + rail,
// go to…, focus composer, help, verify). Focus mode lives in focus-mode.tsx and ⌘K in command-palette.tsx.
// Mounted once from components/providers.tsx.

import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { ackShip, openTopic, openUrl, startNewTopic } from "@/lib/actions";
import { verifyOnStaging } from "@/lib/extension";
import { useKeybind, useLoadKeybinds } from "@/lib/keybinds";
import { verifyTarget } from "@/lib/ship";
import { play } from "@/lib/sound";
import { useStore } from "@/lib/store";
import { allTopics, orderTopics, topicOfChat } from "@/lib/topics";
import type { ShipState } from "@/lib/types";

const SIDEBAR_KEY = "tanayos.sidebar.collapsed"; // same keys the sidebar / rail remember their state under
const RAIL_KEY = "tanayos.rail.collapsed";

const wide = (px: number) => typeof window !== "undefined" && window.matchMedia(`(min-width: ${px}px)`).matches;
const remember = (key: string, on: boolean) => {
  try {
    localStorage.setItem(key, on ? "1" : "0");
  } catch {
    /* storage unavailable */
  }
};

/** Focus the visible chat composer, retrying for a moment while a route change renders it. */
export function focusComposer(tries = 20) {
  const el = [...document.querySelectorAll<HTMLTextAreaElement>("textarea[data-composer]")].find((t) => t.offsetParent !== null);
  if (el) {
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
    return;
  }
  if (tries > 0) setTimeout(() => focusComposer(tries - 1), 50);
}

/** The project whose finished run is the newest: an unacknowledged "Task done" first, else ready-to-push / on staging. */
export function latestReadyShip(ships: Record<string, ShipState>): ShipState | null {
  const list = Object.values(ships);
  const newest = (xs: ShipState[]) => xs.sort((a, b) => ((a.updated_at ?? "") < (b.updated_at ?? "") ? 1 : -1))[0] ?? null;
  return newest(list.filter((s) => s.ready_notice)) ?? newest(list.filter((s) => s.stage === "ready_to_push" || s.stage === "pushed"));
}

export function KeybindHandlers() {
  useLoadKeybinds();
  const router = useRouter();
  // read at key time (usePathname here would make the whole shell dynamic under cacheComponents)
  const path = () => window.location.pathname;
  const goChat = () => {
    if (path() !== "/" && path() !== "/chat") router.push("/");
  };

  // the action id stays "newChat" so customised bindings keep working; it now starts a new topic
  useKeybind("newChat", () => {
    startNewTopic();
    play("tick");
  });

  // next / previous topic, in sidebar order (each topic is one chat)
  const stepChat = (dir: 1 | -1) => {
    const s = useStore.getState();
    const order = orderTopics(allTopics(s.projects, s.topics), s).filter((t) => !t.archived);
    if (!order.length) return false;
    const current = s.activeConversation ? topicOfChat(s.activeConversation, s) : s.draftTopic;
    const i = order.findIndex((t) => t.id === current);
    const next = i === -1 ? (dir === 1 ? 0 : order.length - 1) : i + dir;
    const target = order[Math.max(0, Math.min(order.length - 1, next))];
    if (!target || target.id === current) return;
    void openTopic(target.id);
    goChat();
  };
  useKeybind("nextChat", () => stepChat(1));
  useKeybind("prevChat", () => stepChat(-1));

  useKeybind("toggleSidebar", () => {
    const s = useStore.getState();
    if (!wide(768)) return s.set({ sidebarOpen: !s.sidebarOpen });
    s.set({ sidebarCollapsed: !s.sidebarCollapsed });
    remember(SIDEBAR_KEY, !s.sidebarCollapsed);
  });
  useKeybind("toggleRail", () => {
    const s = useStore.getState();
    if (!wide(768)) return s.set({ railOpen: !s.railOpen });
    s.set({ railCollapsed: !s.railCollapsed });
    remember(RAIL_KEY, !s.railCollapsed);
  });

  useKeybind("goProjects", () => router.push("/projects"));
  useKeybind("goAgents", () => router.push("/agents"));
  useKeybind("goSettings", () => router.push("/settings"));
  useKeybind("help", () => openHelp(router));

  useKeybind("focusComposer", () => {
    goChat();
    focusComposer();
  });

  useKeybind("verifyReady", (e) => {
    const s = useStore.getState();
    const ship = latestReadyShip(s.ships);
    if (!ship) {
      // ⌘⇧V is also "paste as plain text": let it through in text fields
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "TEXTAREA" || t.tagName === "INPUT" || t.isContentEditable)) return false;
      toast("Nothing finished to verify yet");
      return;
    }
    const project = s.projects.find((p) => p.id === ship.project_id);
    const verify = verifyTarget(ship, project?.staging_url);
    // synchronous inside the key handler, so the new tab / side panel counts as user-initiated
    if (verify) verifyOnStaging(verify.url, ship.project_id);
    else if (ship.local_url) openUrl(ship.local_url, ship.project_id);
    else router.push(`/projects/${ship.project_id}`);
    if (ship.ready_notice) void ackShip(ship.project_id);
    play("tick");
  });

  return null;
}

/** Settings, scrolled to the Help guide. */
export function openHelp(router: { push: (href: string) => void }) {
  if (window.location.pathname === "/settings") {
    document.getElementById("help")?.scrollIntoView({ behavior: "smooth", block: "start" });
    history.replaceState(null, "", "#help");
    window.dispatchEvent(new Event("tanayos:help"));
    return;
  }
  router.push("/settings#help");
}
