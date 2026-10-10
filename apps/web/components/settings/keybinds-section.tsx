"use client";

// Settings → Keyboard shortcuts: every action from lib/keybinds with its current keys as keycaps.
// "Change" records the next key combo (a plain key waits a moment for a second key, making a sequence like
// G then P; Esc cancels). Clashes show a warning with Swap; each row resets on its own, or "Reset all".

import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { AlertTriangle, Plus, RotateCcw } from "lucide-react";
import {
  KEYBIND_ACTION,
  KEYBIND_ACTIONS,
  allConflicts,
  bindingsOf,
  comboFromEvent,
  findConflicts,
  formatKeybind,
  keycaps,
  useIsMac,
  useKeybindStore,
  type KeybindActionId,
  type KeybindConflict,
} from "@/lib/keybinds";
import { play } from "@/lib/sound";
import { Section } from "@/components/common/page";
import { cn } from "@/lib/utils";

const GROUPS = ["General", "Chat", "Navigation", "Layout", "Projects"] as const;
const SEQ_WAIT_MS = 1000;

interface Capture {
  id: KeybindActionId;
  /** replace: the new key replaces this binding (or all, when null) · add: an extra binding */
  mode: "replace" | "add";
  replacing: string | null;
  first: string | null;
}
interface Pending {
  id: KeybindActionId;
  binding: string;
  replacing: string | null;
  conflicts: KeybindConflict[];
}

export function Keycaps({ binding, mac, className }: { binding: string; mac: boolean; className?: string }) {
  const steps = keycaps(binding, mac);
  return (
    <span className={cn("inline-flex items-center gap-1", className)} aria-label={formatKeybind(binding, mac)}>
      {steps.map((caps, i) => (
        <Fragment key={i}>
          {i > 0 && <span className="px-0.5 text-[10.5px] text-white/35">then</span>}
          {caps.map((c, j) => (
            <kbd
              key={j}
              className="inline-flex h-[22px] min-w-[22px] items-center justify-center rounded-md border border-white/[0.12] border-b-white/[0.2] bg-white/[0.05] px-1.5 font-mono text-[11px] text-white/80 shadow-[inset_0_-1px_0_rgb(255_255_255/0.05)]"
            >
              {c}
            </kbd>
          ))}
        </Fragment>
      ))}
    </span>
  );
}

export function KeybindsSection() {
  const mac = useIsMac();
  const overrides = useKeybindStore((s) => s.overrides);
  const setBindings = useKeybindStore((s) => s.setBindings);
  const reset = useKeybindStore((s) => s.reset);
  const resetAll = useKeybindStore((s) => s.resetAll);
  const setCapturing = useKeybindStore((s) => s.setCapturing);
  const [capture, setCapture] = useState<Capture | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const clashes = useMemo(() => allConflicts(overrides), [overrides]);
  const anyOverride = Object.keys(overrides).length > 0;

  // the global dispatcher stands down while a shortcut is being recorded
  useEffect(() => {
    setCapturing(!!capture);
    return () => setCapturing(false);
  }, [capture, setCapturing]);

  const commit = (id: KeybindActionId, binding: string, replacing: string | null) => {
    const cur = bindingsOf(id, useKeybindStore.getState().overrides);
    const next = replacing === null ? [binding] : cur.includes(replacing) ? cur.map((b) => (b === replacing ? binding : b)) : [...cur, binding];
    setBindings(id, next);
    play("tick");
  };

  const finish = (c: Capture, binding: string) => {
    if (timer.current) clearTimeout(timer.current);
    setCapture(null);
    const replacing = c.mode === "add" ? "__add__" : c.replacing;
    const conflicts = findConflicts(c.id, binding);
    if (conflicts.length) {
      setPending({ id: c.id, binding, replacing, conflicts });
      return;
    }
    commit(c.id, binding, replacing);
  };

  useEffect(() => {
    if (!capture) return;
    const onKey = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (e.key === "Escape") {
        if (timer.current) clearTimeout(timer.current);
        setCapture(null);
        return;
      }
      const combo = comboFromEvent(e);
      if (!combo) return; // a modifier on its own: keep waiting
      const plain = !/(^|\+)(mod|ctrl|alt)\+/.test(combo);
      if (capture.first) {
        // second key of a sequence (only plain keys make sequences)
        finish(capture, plain ? `${capture.first} ${combo}` : combo);
        return;
      }
      if (plain && combo.length <= 9 && !combo.startsWith("arrow")) {
        // a plain key: wait a moment for a second one (G then P), else use it alone
        const next = { ...capture, first: combo };
        setCapture(next);
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => finish(next, combo), SEQ_WAIT_MS);
        return;
      }
      finish(capture, combo);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
    // finish() only reads stable setters + the store
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [capture]);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  const swap = (p: Pending) => {
    const o = useKeybindStore.getState().overrides;
    const own = bindingsOf(p.id, o);
    const giveBack = p.replacing && p.replacing !== "__add__" ? p.replacing : p.replacing === null ? (own[0] ?? null) : null;
    for (const c of p.conflicts) {
      const theirs = bindingsOf(c.actionId, useKeybindStore.getState().overrides);
      const next = theirs.flatMap((b) => (b === c.binding ? (giveBack && !theirs.includes(giveBack) ? [giveBack] : []) : [b]));
      setBindings(c.actionId, next);
    }
    commit(p.id, p.binding, p.replacing);
    setPending(null);
  };

  return (
    <Section
      title="Keyboard shortcuts"
      right={
        <button
          type="button"
          disabled={!anyOverride}
          onClick={() => {
            resetAll();
            setPending(null);
            play("tick");
          }}
          className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 py-1 text-[11.5px] text-white/60 hover:border-white/15 hover:text-white/90 disabled:cursor-not-allowed disabled:opacity-35"
        >
          <RotateCcw className="size-3" /> Reset all
        </button>
      }
    >
      <p className="mb-3 text-[12px] leading-relaxed text-white/40">
        Saved in this browser. Single keys (like <Keycaps binding="f" mac={mac} /> or <Keycaps binding="/" mac={mac} />) never fire while
        you&apos;re typing; {mac ? "⌘" : "Ctrl"} combos do. To record a sequence like <Keycaps binding="g p" mac={mac} />, press the two keys
        one after the other.
      </p>
      <div className="space-y-4">
        {GROUPS.map((g) => (
          <div key={g}>
            <div className="label mb-1">{g}</div>
            <div className="divide-y divide-white/[0.05] rounded-xl border border-white/[0.06] bg-white/[0.015]">
              {KEYBIND_ACTIONS.filter((a) => a.group === g).map((a) => {
                const list = bindingsOf(a.id, overrides);
                const recording = capture?.id === a.id;
                const clash = clashes.get(a.id);
                const p = pending?.id === a.id ? pending : null;
                return (
                  <div key={a.id} className="px-3 py-2.5">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                      <div className="min-w-[12rem] flex-1">
                        <div className="flex items-center gap-1.5 text-[13px] text-white/85">
                          {a.label}
                          {clash && (
                            <span title={`Also bound to ${clash.map((c) => KEYBIND_ACTION[c.actionId].label).join(", ")}`}>
                              <AlertTriangle className="size-3.5 text-[#fbbf24]" />
                            </span>
                          )}
                        </div>
                        <div className="text-[11.5px] text-white/40">{a.description}</div>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {recording ? (
                          <span className="inline-flex items-center gap-2 rounded-lg border border-[#7c9cff]/50 bg-[#7c9cff]/10 px-2.5 py-1 font-mono text-[11.5px] text-[#c7d2fe]">
                            <span className="size-1.5 animate-pulse rounded-full bg-[#7c9cff]" />
                            {capture.first ? (
                              <>
                                <Keycaps binding={capture.first} mac={mac} /> … second key?
                              </>
                            ) : (
                              "Press keys… (Esc to cancel)"
                            )}
                          </span>
                        ) : list.length ? (
                          list.map((b, i) => (
                            <Fragment key={b}>
                              {i > 0 && <span className="text-[11px] text-white/30">or</span>}
                              <button
                                type="button"
                                title="Click to change this key"
                                onClick={() => {
                                  setPending(null);
                                  setCapture({ id: a.id, mode: "replace", replacing: b, first: null });
                                }}
                                className="rounded-md p-0.5 transition-colors hover:bg-white/[0.06]"
                              >
                                <Keycaps binding={b} mac={mac} />
                              </button>
                            </Fragment>
                          ))
                        ) : (
                          <span className="text-[11.5px] text-white/35">Not set</span>
                        )}
                      </div>
                      <div className="flex items-center gap-1">
                        <RowButton
                          onClick={() => {
                            setPending(null);
                            setCapture(recording ? null : { id: a.id, mode: "replace", replacing: null, first: null });
                          }}
                        >
                          {recording ? "Cancel" : "Change"}
                        </RowButton>
                        {!recording && (
                          <RowButton
                            title="Add another key for this action"
                            onClick={() => {
                              setPending(null);
                              setCapture({ id: a.id, mode: "add", replacing: null, first: null });
                            }}
                          >
                            <Plus className="size-3" />
                          </RowButton>
                        )}
                        {overrides[a.id] && !recording && (
                          <RowButton title={`Reset to ${a.defaults.map((d) => formatKeybind(d, mac)).join(" / ")}`} onClick={() => reset(a.id)}>
                            <RotateCcw className="size-3" />
                          </RowButton>
                        )}
                      </div>
                    </div>
                    <AnimatePresence initial={false}>
                      {p && (
                        <motion.div
                          initial={{ opacity: 0, height: 0 }}
                          animate={{ opacity: 1, height: "auto" }}
                          exit={{ opacity: 0, height: 0 }}
                          className="overflow-hidden"
                        >
                          <div role="alert" className="mt-2 flex flex-wrap items-center gap-2 rounded-lg border border-[#fbbf24]/30 bg-[#fbbf24]/[0.07] px-2.5 py-2 text-[12px] text-[#fde68a]">
                            <AlertTriangle className="size-3.5 shrink-0" />
                            <span className="min-w-0 flex-1">
                              <Keycaps binding={p.binding} mac={mac} />{" "}
                              {p.conflicts.some((c) => c.kind === "same") ? "is already used by" : "overlaps with"}{" "}
                              {p.conflicts.map((c) => `“${KEYBIND_ACTION[c.actionId].label}” (${formatKeybind(c.binding, mac)})`).join(", ")}.
                            </span>
                            <RowButton onClick={() => swap(p)} className="border-[#fbbf24]/40 text-[#fde68a] hover:text-white">
                              Swap
                            </RowButton>
                            <RowButton onClick={() => setPending(null)}>Cancel</RowButton>
                          </div>
                        </motion.div>
                      )}
                    </AnimatePresence>
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>
    </Section>
  );
}

function RowButton({ children, className, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      {...props}
      className={cn(
        "inline-flex h-7 items-center gap-1 rounded-md border border-white/[0.08] px-2 text-[11.5px] text-white/60 transition-colors hover:border-white/15 hover:text-white/90",
        className,
      )}
    >
      {children}
    </button>
  );
}
