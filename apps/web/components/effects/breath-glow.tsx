"use client";

// Thinking pulse: a soft glow behind a project circle that "breathes" faster while Claude is reading /
// searching / thinking, slow and steady while it edits, and flashes once when it commits.

import { useState } from "react";
import { activityKind, isCommitActivity, type ActivityKind } from "@/lib/progress";
import { useEffects } from "@/lib/effects";
import { cn } from "@/lib/utils";
import { EffectsStyles, usePageVisible } from "./effects-css";

const SPEED: Record<ActivityKind, { dur: number; soft: boolean }> = {
  think: { dur: 1.25, soft: false },
  run: { dur: 2.2, soft: false },
  edit: { dur: 3.4, soft: true },
  commit: { dur: 2.2, soft: false },
  idle: { dur: 3.2, soft: true },
};

export function BreathGlow({
  color,
  current,
  commits = 0,
  inset = -12,
  className,
}: {
  color: string;
  /** progress.current: what Claude is doing right now */
  current: string | null | undefined;
  /** optional commit counter: an increase also flashes */
  commits?: number;
  /** px outside the circle (negative = larger than the circle) */
  inset?: number;
  className?: string;
}) {
  const fx = useEffects();
  const visible = usePageVisible();
  // flash on the transition into a commit (React's "adjust state on prop change" pattern, no effect)
  const [prev, setPrev] = useState({ current, commits });
  const [flash, setFlash] = useState(0);
  if (prev.current !== current || prev.commits !== commits) {
    if ((isCommitActivity(current) && !isCommitActivity(prev.current)) || commits > prev.commits) setFlash((f) => f + 1);
    setPrev({ current, commits });
  }

  const kind = activityKind(current);
  const { dur, soft } = SPEED[kind];
  const bg = `radial-gradient(circle, ${color}${soft ? "30" : "3a"} 0%, ${color}14 45%, transparent 70%)`;

  if (!fx.on) {
    return <span aria-hidden className={cn("pointer-events-none absolute rounded-full", className)} style={{ inset, background: bg }} />;
  }
  return (
    <>
      <EffectsStyles />
      <span
        aria-hidden
        className={cn("pointer-events-none absolute rounded-full", soft ? "tos-breathe-soft" : "tos-breathe", !visible && "tos-paused", className)}
        style={
          {
            inset,
            background: bg,
            "--tos-dur": `${fx.full ? dur : dur * 1.5}s`,
            transition: "background .6s",
          } as React.CSSProperties
        }
      />
      {flash > 0 && (
        <span
          key={flash}
          aria-hidden
          className="tos-flash pointer-events-none absolute rounded-full"
          style={{
            inset: inset - 4,
            background: `radial-gradient(circle, #ffffffcc 0%, ${color}aa 28%, ${color}33 52%, transparent 70%)`,
            mixBlendMode: "screen",
          }}
        />
      )}
    </>
  );
}
