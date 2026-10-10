"use client";

// Settings → Effects & sound: effects level (Full / Subtle / Off), sounds on/off + Test, shortcuts.

import { motion } from "framer-motion";
import { Volume2 } from "lucide-react";
import { useEffects, useEffectsStore, type EffectsLevel } from "@/lib/effects";
import { play } from "@/lib/sound";
import { formatKeybind, useBindings, useIsMac } from "@/lib/keybinds";
import { Section } from "@/components/common/page";
import { cn } from "@/lib/utils";

const LEVELS: { id: EffectsLevel; label: string; hint: string }[] = [
  { id: "full", label: "Full", hint: "Ambient background, cursor glow, boot sequence, motion" },
  { id: "subtle", label: "Subtle", hint: "Still ambient background, small motion only" },
  { id: "off", label: "Off", hint: "Flat background, no extra effects" },
];

export function EffectsSection() {
  const level = useEffectsStore((s) => s.level);
  const setLevel = useEffectsStore((s) => s.setLevel);
  const sound = useEffectsStore((s) => s.sound);
  const setSound = useEffectsStore((s) => s.setSound);
  const { reduced, level: effective } = useEffects();
  const mac = useIsMac();
  const palette = useBindings("palette")[0];
  const focus = useBindings("focus")[0];
  const esc = useBindings("escape")[0];
  const fmt = (b: string | undefined) => (b ? formatKeybind(b, mac) : "—");

  return (
    <Section title="Effects & sound">
      <div className="space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="text-sm text-white/85">Effects</div>
            <div className="text-[12px] text-white/40">{LEVELS.find((l) => l.id === level)?.hint}</div>
          </div>
          <div role="radiogroup" aria-label="Effects level" className="relative flex rounded-xl border border-white/[0.08] bg-white/[0.03] p-0.5">
            {LEVELS.map((l) => {
              const on = level === l.id;
              return (
                <button
                  key={l.id}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  onClick={() => {
                    setLevel(l.id);
                    play("tick");
                  }}
                  className={cn("relative rounded-[10px] px-3.5 py-1.5 text-[12.5px]", on ? "text-white" : "text-white/45 hover:text-white/75")}
                >
                  {on && (
                    <motion.span
                      layoutId="fx-seg"
                      className="absolute inset-0 rounded-[10px] border border-white/[0.1] bg-white/[0.09] shadow-[inset_0_1px_0_rgb(255_255_255/0.06)]"
                      transition={{ type: "spring", stiffness: 600, damping: 42 }}
                    />
                  )}
                  <span className="relative">{l.label}</span>
                </button>
              );
            })}
          </div>
        </div>
        {reduced && level === "full" && (
          <p className="-mt-2 text-[12px] text-[#fbbf24]/80">Reduce motion is on in macOS, so effects run at Subtle ({effective}).</p>
        )}

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="text-sm text-white/85">Sounds</div>
            <div className="text-[12px] text-white/40">Tiny synthesized cues: task done, verify, palette ticks. Off by default.</div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => play("chime")}
              disabled={!sound}
              title={sound ? "Play a test sound" : "Turn sounds on first"}
              className="flex items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 py-1.5 text-[12px] text-white/60 hover:border-white/15 hover:text-white/90 disabled:cursor-not-allowed disabled:opacity-35"
            >
              <Volume2 className="size-3.5" /> Test
            </button>
            <button
              type="button"
              role="switch"
              aria-checked={sound}
              aria-label="Sounds"
              onClick={() => {
                setSound(!sound);
                if (!sound) play("pop");
              }}
              className={cn(
                "relative h-6 w-11 rounded-full border transition-colors",
                sound ? "border-[#7c9cff]/50 bg-[#7c9cff]/35" : "border-white/10 bg-white/[0.06]",
              )}
            >
              <motion.span
                className="absolute top-0.5 left-0.5 size-[18px] rounded-full bg-white shadow"
                animate={{ x: sound ? 20 : 0 }}
                transition={{ type: "spring", stiffness: 700, damping: 35 }}
              />
            </button>
          </div>
        </div>

        <div className="space-y-1 border-t border-white/[0.05] pt-4 text-[12px] text-white/40">
          <p>
            macOS <span className="text-white/65">Reduce motion</span> (System Settings → Accessibility → Display) always caps effects at Subtle.
          </p>
          <p>
            <Key>{fmt(palette)}</Key> command palette · <Key>{fmt(focus)}</Key> focus mode (<Key>{fmt(esc)}</Key> to leave) ·{" "}
            <a href="#shortcuts" className="text-white/60 underline decoration-white/20 underline-offset-2 hover:text-white/85">
              all shortcuts
            </a>
          </p>
        </div>
      </div>
    </Section>
  );
}

const Key = ({ children }: { children: React.ReactNode }) => (
  <kbd className="rounded border border-white/10 bg-white/[0.04] px-1 font-mono text-[10.5px] text-white/60">{children}</kbd>
);
