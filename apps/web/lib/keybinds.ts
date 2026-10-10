"use client";

// Keyboard shortcuts: one registry of actions with default bindings, the user's overrides (localStorage,
// per browser), conflict detection, and a single window keydown dispatcher that components hook into with
// `useKeybind(actionId, handler)`.
//
// Binding format (lowercase, stable across platforms):
//   "mod+shift+f"   mod = ⌘ on Mac, Ctrl elsewhere; other modifiers: ctrl (the real Control key on Mac), alt, shift
//   "alt+arrowdown" keys are KeyboardEvent.key lowercased ("escape", "arrowup", ",", "/", "?", "space")
//   "g p"           a two-key sequence: G, then P within 1.2 s
// Shift is only written for letters/named keys: "?" already means Shift+/ on the keyboard that typed it.
// Plain keys (no mod/ctrl/alt, except Escape) never fire while typing in a text field; modifier combos do when
// the action allows it (`allowInInputs`).

import { useEffect, useRef, useSyncExternalStore } from "react";
import { create } from "zustand";

export type KeybindActionId =
  | "palette"
  | "focus"
  | "escape"
  | "newChat"
  | "nextChat"
  | "prevChat"
  | "toggleSidebar"
  | "toggleRail"
  | "goProjects"
  | "goAgents"
  | "goSettings"
  | "focusComposer"
  | "help"
  | "verifyReady";

export interface KeybindAction {
  id: KeybindActionId;
  label: string;
  description: string;
  group: "General" | "Chat" | "Navigation" | "Layout" | "Projects";
  defaults: string[];
  /** Modifier combos (and Escape) also fire while typing in a text field. */
  allowInInputs?: boolean;
  /** Holding the key repeats the action. */
  repeat?: boolean;
}

export const KEYBIND_ACTIONS: KeybindAction[] = [
  { id: "palette", label: "Command palette", description: "Search projects, chats, agents and actions.", group: "General", defaults: ["mod+k"], allowInInputs: true },
  { id: "help", label: "Help & shortcuts", description: "Open Settings at the Help guide.", group: "General", defaults: ["?"] },
  {
    id: "focus",
    label: "Focus mode",
    description: "Hide everything except the chat and the active agent.",
    group: "Layout",
    defaults: ["f", "mod+shift+f"],
    allowInInputs: true,
  },
  {
    id: "escape",
    label: "Exit focus / close panels",
    description: "Leave focus mode or close the sidebar / rail slide-over. Dialogs close themselves first.",
    group: "Layout",
    defaults: ["escape"],
    allowInInputs: true,
  },
  { id: "toggleSidebar", label: "Toggle left sidebar", description: "Collapse or expand the chat sidebar.", group: "Layout", defaults: ["mod+b"], allowInInputs: true },
  {
    id: "toggleRail",
    label: "Toggle project rail",
    description: "Collapse or expand the right-hand project rail.",
    group: "Layout",
    defaults: ["mod+shift+b"],
    allowInInputs: true,
  },
  { id: "newChat", label: "New topic", description: "Create a topic (its own single chat) — opens the name field in the sidebar.", group: "Chat", defaults: ["mod+shift+o"], allowInInputs: true },
  {
    id: "nextChat",
    label: "Next topic",
    description: "Open the next topic's chat in the sidebar list.",
    group: "Chat",
    defaults: ["alt+arrowdown"],
    allowInInputs: true,
    repeat: true,
  },
  {
    id: "prevChat",
    label: "Previous topic",
    description: "Open the previous topic's chat in the sidebar list.",
    group: "Chat",
    defaults: ["alt+arrowup"],
    allowInInputs: true,
    repeat: true,
  },
  { id: "focusComposer", label: "Focus the message box", description: "Jump to the chat composer.", group: "Chat", defaults: ["/"] },
  { id: "goProjects", label: "Go to Projects", description: "Open the projects overview.", group: "Navigation", defaults: ["g p"] },
  { id: "goAgents", label: "Go to Agents", description: "Open the agents list.", group: "Navigation", defaults: ["g a"] },
  { id: "goSettings", label: "Go to Settings", description: "Open Settings.", group: "Navigation", defaults: ["mod+,"], allowInInputs: true },
  {
    id: "verifyReady",
    label: "Verify latest finished task",
    description: "Open Verify (or localhost) for the most recent project with a finished task.",
    group: "Projects",
    defaults: ["mod+shift+v"],
    allowInInputs: true,
  },
];

export const KEYBIND_ACTION: Record<KeybindActionId, KeybindAction> = Object.fromEntries(KEYBIND_ACTIONS.map((a) => [a.id, a])) as Record<
  KeybindActionId,
  KeybindAction
>;

/* ------------------------------ platform ------------------------------ */

function detectMac(): boolean {
  if (typeof navigator === "undefined") return true;
  const nav = navigator as Navigator & { userAgentData?: { platform?: string } };
  const p = nav.userAgentData?.platform || navigator.platform || navigator.userAgent;
  return /mac|iphone|ipad|ipod/i.test(p);
}
let macCache: boolean | null = null;
export const isMac = (): boolean => (macCache ??= detectMac());
const noSub = () => () => {};
/** Platform for display; the server render assumes Mac (TanayOS runs on one). */
export const useIsMac = (): boolean => useSyncExternalStore(noSub, isMac, () => true);

/* ------------------------------ parsing & formatting ------------------------------ */

const MODS = ["mod", "ctrl", "alt", "shift"] as const;
const MODIFIER_KEYS = new Set(["meta", "control", "alt", "shift", "os", "capslock", "fn", "hyper", "super", "altgraph"]);

/** Normalize a binding string ("Shift+Mod+F" → "mod+shift+f", collapses spaces in sequences). */
export function normalizeBinding(b: string): string {
  return b
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((combo) => {
      const parts = combo === "+" ? ["+"] : combo.split("+").filter(Boolean);
      const key = parts[parts.length - 1] ?? "";
      const mods = MODS.filter((m) => parts.slice(0, -1).includes(m));
      return [...mods, key].join("+");
    })
    .join(" ");
}

const splitCombo = (combo: string) => {
  const parts = combo.split("+");
  // "mod++" style never happens (we write "plus"), but be safe with a trailing "+"
  const key = parts.pop() || "+";
  return { mods: new Set(parts), key };
};

/** The binding string for a key event (one combo; sequences are assembled by the dispatcher). */
export function comboFromEvent(e: KeyboardEvent): string | null {
  const raw = e.key;
  if (!raw || MODIFIER_KEYS.has(raw.toLowerCase())) return null;
  const mac = isMac();
  const mods: string[] = [];
  if (mac ? e.metaKey : e.ctrlKey) mods.push("mod");
  if (mac && e.ctrlKey) mods.push("ctrl");
  if (e.altKey) mods.push("alt");
  let key = raw === " " ? "space" : raw.toLowerCase();
  // ⌥ on Mac turns letters into symbols (⌥F → ƒ): use the physical key for letters/digits then
  // (and for non-Latin layouts, where the letter isn't ASCII)
  if (/^(Key[A-Z]|Digit\d)$/.test(e.code) && (e.altKey || (key.length === 1 && !/[ -~]/.test(key)))) {
    key = e.code.startsWith("Key") ? e.code.slice(3).toLowerCase() : e.code.slice(5);
  }
  if (key === "+") key = "plus";
  // Shift is part of the character for punctuation ("?" = Shift+/); keep it only for letters / named keys
  const shiftMatters = key.length > 1 || /[a-z0-9]/.test(key);
  if (e.shiftKey && shiftMatters) mods.push("shift");
  return [...mods, key].join("+");
}

const KEY_NAMES: Record<string, { mac: string; pc: string }> = {
  escape: { mac: "Esc", pc: "Esc" },
  arrowup: { mac: "↑", pc: "↑" },
  arrowdown: { mac: "↓", pc: "↓" },
  arrowleft: { mac: "←", pc: "←" },
  arrowright: { mac: "→", pc: "→" },
  enter: { mac: "↵", pc: "Enter" },
  backspace: { mac: "⌫", pc: "Backspace" },
  delete: { mac: "⌦", pc: "Del" },
  tab: { mac: "⇥", pc: "Tab" },
  space: { mac: "Space", pc: "Space" },
  plus: { mac: "+", pc: "+" },
  pageup: { mac: "PgUp", pc: "PgUp" },
  pagedown: { mac: "PgDn", pc: "PgDn" },
  home: { mac: "Home", pc: "Home" },
  end: { mac: "End", pc: "End" },
};
const MOD_NAMES: Record<string, { mac: string; pc: string }> = {
  mod: { mac: "⌘", pc: "Ctrl" },
  ctrl: { mac: "⌃", pc: "Ctrl" },
  alt: { mac: "⌥", pc: "Alt" },
  shift: { mac: "⇧", pc: "Shift" },
};

/** Keycaps for a binding: one array of caps per step ("g p" → [["G"], ["P"]]; "mod+shift+f" → [["⌘","⇧","F"]]). */
export function keycaps(binding: string, mac = isMac()): string[][] {
  return normalizeBinding(binding)
    .split(" ")
    .filter(Boolean)
    .map((combo) => {
      const { mods, key } = splitCombo(combo);
      const caps = MODS.filter((m) => mods.has(m)).map((m) => MOD_NAMES[m][mac ? "mac" : "pc"]);
      const name = KEY_NAMES[key]?.[mac ? "mac" : "pc"] ?? (key.length === 1 ? key.toUpperCase() : key[0].toUpperCase() + key.slice(1));
      return [...caps, name];
    });
}

/** Human text: "⌘⇧F" on Mac, "Ctrl+Shift+F" elsewhere, "G then P" for sequences. */
export function formatKeybind(binding: string, mac = isMac()): string {
  return keycaps(binding, mac)
    .map((caps) => caps.join(mac ? "" : "+"))
    .join(" then ");
}

const isPlainKey = (combo: string) => {
  const { mods, key } = splitCombo(combo);
  return !mods.has("mod") && !mods.has("ctrl") && !mods.has("alt") && key !== "escape";
};

/* ------------------------------ overrides store ------------------------------ */

const STORAGE_KEY = "tanayos.keybinds.v1";
type Overrides = Partial<Record<KeybindActionId, string[]>>;

interface KeybindState {
  overrides: Overrides;
  loaded: boolean;
  /** Settings is recording a new shortcut: the dispatcher stands down. */
  capturing: boolean;
  setBindings: (id: KeybindActionId, bindings: string[]) => void;
  reset: (id: KeybindActionId) => void;
  resetAll: () => void;
  setCapturing: (on: boolean) => void;
}

function persist(o: Overrides) {
  try {
    if (Object.keys(o).length) localStorage.setItem(STORAGE_KEY, JSON.stringify(o));
    else localStorage.removeItem(STORAGE_KEY);
  } catch {
    /* storage unavailable: the change lasts this session */
  }
}

const sameList = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i]);

export const useKeybindStore = create<KeybindState>((set, get) => ({
  overrides: {},
  loaded: false,
  capturing: false,
  setBindings: (id, bindings) => {
    const list = [...new Set(bindings.map(normalizeBinding).filter(Boolean))];
    const overrides = { ...get().overrides };
    if (sameList(list, KEYBIND_ACTION[id].defaults)) delete overrides[id];
    else overrides[id] = list;
    set({ overrides });
    persist(overrides);
  },
  reset: (id) => {
    const overrides = { ...get().overrides };
    delete overrides[id];
    set({ overrides });
    persist(overrides);
  },
  resetAll: () => {
    set({ overrides: {} });
    persist({});
  },
  setCapturing: (capturing) => set({ capturing }),
}));

function loadOverrides() {
  if (useKeybindStore.getState().loaded) return;
  let overrides: Overrides = {};
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}");
    if (raw && typeof raw === "object") {
      for (const a of KEYBIND_ACTIONS) {
        const v = (raw as Record<string, unknown>)[a.id];
        if (Array.isArray(v)) overrides[a.id] = v.filter((x): x is string => typeof x === "string").map(normalizeBinding).filter(Boolean);
      }
    }
  } catch {
    overrides = {};
  }
  useKeybindStore.setState({ overrides, loaded: true });
}

/** Current bindings of an action (override, else defaults). */
export function bindingsOf(id: KeybindActionId, overrides: Overrides = useKeybindStore.getState().overrides): string[] {
  return overrides[id] ?? KEYBIND_ACTION[id].defaults;
}

export const useBindings = (id: KeybindActionId): string[] => {
  const o = useKeybindStore((s) => s.overrides[id]);
  return o ?? KEYBIND_ACTION[id].defaults;
};

export interface KeybindConflict {
  actionId: KeybindActionId;
  binding: string;
  /** "same": identical binding · "prefix": one is the first key of the other's sequence (it would never fire). */
  kind: "same" | "prefix";
}

/** Which other actions clash with `binding` if it were given to `actionId`. */
export function findConflicts(actionId: KeybindActionId, binding: string, overrides: Overrides = useKeybindStore.getState().overrides): KeybindConflict[] {
  const b = normalizeBinding(binding);
  const out: KeybindConflict[] = [];
  for (const a of KEYBIND_ACTIONS) {
    if (a.id === actionId) continue;
    for (const other of bindingsOf(a.id, overrides)) {
      if (other === b) out.push({ actionId: a.id, binding: other, kind: "same" });
      else if (other.split(" ")[0] === b && other.includes(" ")) out.push({ actionId: a.id, binding: other, kind: "prefix" });
      else if (b.split(" ")[0] === other && b.includes(" ")) out.push({ actionId: a.id, binding: other, kind: "prefix" });
    }
  }
  return out;
}

/** Every clash in the current set (for a warning badge). */
export function allConflicts(overrides: Overrides = useKeybindStore.getState().overrides): Map<KeybindActionId, KeybindConflict[]> {
  const m = new Map<KeybindActionId, KeybindConflict[]>();
  for (const a of KEYBIND_ACTIONS) {
    const list = bindingsOf(a.id, overrides).flatMap((b) => findConflicts(a.id, b, overrides));
    if (list.length) m.set(a.id, list);
  }
  return m;
}

/* ------------------------------ dispatcher ------------------------------ */

/** True when a key press belongs to a text field / editor rather than the app. */
export function isTypingTarget(t: EventTarget | null): boolean {
  if (!(t instanceof HTMLElement)) return false;
  if (t.isContentEditable) return true;
  const tag = t.tagName;
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag === "INPUT") {
    const type = (t as HTMLInputElement).type;
    return !["button", "checkbox", "radio", "range", "submit", "reset", "color"].includes(type);
  }
  return !!t.closest("[contenteditable=''], [contenteditable='true'], .xterm");
}

/** Return `false` to say "not handled" (the key then does its normal thing). */
export type KeybindHandler = (e: KeyboardEvent) => void | boolean;

interface Registration {
  handler: { current: KeybindHandler };
  allowInInputs?: boolean;
}
const registry = new Map<KeybindActionId, Registration[]>();
const SEQUENCE_MS = 1200;
let pending: { combo: string; at: number } | null = null;
let installed = false;

function run(id: KeybindActionId, e: KeyboardEvent, combo: string, typing: boolean): boolean {
  const regs = registry.get(id);
  if (!regs?.length) return false;
  const action = KEYBIND_ACTION[id];
  if (e.repeat && !action.repeat) return false;
  // latest mount wins (e.g. a page-level handler over a global one)
  for (let i = regs.length - 1; i >= 0; i--) {
    const r = regs[i];
    if (typing) {
      if (isPlainKey(combo)) continue;
      if (!(r.allowInInputs ?? action.allowInInputs)) continue;
    }
    if (r.handler.current(e) === false) continue;
    e.preventDefault();
    return true;
  }
  return false;
}

function onKeyDown(e: KeyboardEvent) {
  if (e.isComposing || e.defaultPrevented) return;
  if (useKeybindStore.getState().capturing) return;
  const combo = comboFromEvent(e);
  if (!combo) return;
  const typing = isTypingTarget(e.target);
  const overrides = useKeybindStore.getState().overrides;

  // second key of a sequence ("g" then "p")
  if (pending && Date.now() - pending.at < SEQUENCE_MS && !typing) {
    const seq = `${pending.combo} ${combo}`;
    pending = null;
    for (const a of KEYBIND_ACTIONS) {
      if (bindingsOf(a.id, overrides).includes(seq) && run(a.id, e, seq, typing)) return;
    }
  }
  pending = null;

  for (const a of KEYBIND_ACTIONS) {
    if (bindingsOf(a.id, overrides).includes(combo) && run(a.id, e, combo, typing)) return;
  }

  // first key of a sequence: remember it (sequences never start while typing)
  if (!typing && KEYBIND_ACTIONS.some((a) => bindingsOf(a.id, overrides).some((b) => b.includes(" ") && b.split(" ")[0] === combo))) {
    pending = { combo, at: Date.now() };
  }
}

function install() {
  if (installed || typeof window === "undefined") return;
  installed = true;
  loadOverrides();
  window.addEventListener("keydown", onKeyDown);
}

/** Run `handler` when the action's shortcut is pressed. Return `false` from it to let the key through. */
export function useKeybind(actionId: KeybindActionId, handler: KeybindHandler, opts: { allowInInputs?: boolean; enabled?: boolean } = {}) {
  const ref = useRef(handler);
  useEffect(() => {
    ref.current = handler;
  });
  const { allowInInputs, enabled = true } = opts;
  useEffect(() => {
    if (!enabled) return;
    install();
    const reg: Registration = { handler: ref, allowInInputs };
    const list = registry.get(actionId) ?? [];
    registry.set(actionId, [...list, reg]);
    return () => {
      registry.set(
        actionId,
        (registry.get(actionId) ?? []).filter((r) => r !== reg),
      );
    };
  }, [actionId, allowInInputs, enabled]);
}

/** Load saved overrides on the client (call once near the root). */
export function useLoadKeybinds() {
  useEffect(() => install(), []);
}
