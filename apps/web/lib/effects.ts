"use client";

// Shared settings for visual effects and sounds. Every effect checks `useEffects()` before doing
// anything heavy: "off" renders nothing extra, "subtle" keeps motion small, "full" is everything.
// macOS "Reduce motion" always caps the level at "subtle" (and disables particles/3D).

import { useEffect, useSyncExternalStore } from "react";
import { useReducedMotion } from "framer-motion";
import { create } from "zustand";

export type EffectsLevel = "full" | "subtle" | "off";

interface EffectsState {
  level: EffectsLevel;
  sound: boolean; // off by default
  focus: boolean; // focus mode (F): hide everything except chat + active agent
  setLevel: (l: EffectsLevel) => void;
  setSound: (on: boolean) => void;
  setFocus: (on: boolean) => void;
}

const KEY = "tanayos.effects.v1";

function load(): Pick<EffectsState, "level" | "sound"> {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw) {
      const v = JSON.parse(raw);
      return { level: v.level ?? "full", sound: !!v.sound };
    }
  } catch {
    /* private mode / blocked storage: defaults */
  }
  return { level: "full", sound: false };
}

function save(s: Pick<EffectsState, "level" | "sound">) {
  try {
    localStorage.setItem(KEY, JSON.stringify(s));
  } catch {
    /* ignore */
  }
}

export const useEffectsStore = create<EffectsState>((set, get) => ({
  level: "full",
  sound: false,
  focus: false,
  setLevel: (level) => {
    set({ level });
    save({ level, sound: get().sound });
  },
  setSound: (sound) => {
    set({ sound });
    save({ level: get().level, sound });
  },
  setFocus: (focus) => set({ focus }),
}));

/** Call once near the root (providers) to load saved settings on the client. */
export function useLoadEffectsSettings() {
  useEffect(() => {
    useEffectsStore.setState(load());
  }, []);
}

/** The effective level for this viewer: reduced-motion caps it at "subtle". */
export function useEffects(): { level: EffectsLevel; full: boolean; on: boolean; reduced: boolean; sound: boolean } {
  const level = useEffectsStore((s) => s.level);
  const sound = useEffectsStore((s) => s.sound);
  const reduced = !!useReducedMotion();
  const eff: EffectsLevel = reduced && level === "full" ? "subtle" : level;
  return { level: eff, full: eff === "full", on: eff !== "off", reduced, sound };
}

/** True after mount — use to avoid SSR/hydration mismatches for canvas/particle effects. */
const noop = () => () => {};
export function useMounted() {
  // false during SSR and hydration, true on the client afterwards (no setState-in-effect)
  return useSyncExternalStore(noop, () => true, () => false);
}
