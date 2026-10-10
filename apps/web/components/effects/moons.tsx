"use client";

// Subagents as moons: each running subagent is a small glowing dot orbiting its parent circle. When it
// finishes it puffs out and fades; a failed one flashes red first. Subagents that were already done when
// this mounted are never drawn (no replaying history). "subtle" = static dots, "off" = nothing.

import { useState } from "react";
import { motion } from "framer-motion";
import type { SubagentInfo } from "@/lib/types";
import { useEffects } from "@/lib/effects";
import { cn } from "@/lib/utils";
import { EffectsStyles, usePageVisible } from "./effects-css";

const FAIL = "#f87171";
const MAX = 8;

/** Positioned over a circle: put it inside a `relative` box the size of the circle. */
export function Moons({
  subagents,
  color,
  size,
  gap = 7,
  dot = 5,
  className,
}: {
  subagents: SubagentInfo[];
  color: string;
  /** diameter of the parent circle (px) */
  size: number;
  /** distance from the circle's edge to the moon's orbit (px) */
  gap?: number;
  dot?: number;
  className?: string;
}) {
  const fx = useEffects();
  const visible = usePageVisible();
  if (!fx.on || !subagents.length) return null;
  const list = subagents.slice(-MAX);
  const radius = size / 2 + gap;
  return (
    <span aria-hidden className={cn("pointer-events-none absolute inset-0", !visible && "tos-paused", className)}>
      <EffectsStyles />
      {list.map((s, i) => (
        <Moon key={s.id} status={s.status} index={i} count={list.length} radius={radius} color={color} dot={dot} orbit={fx.full} />
      ))}
    </span>
  );
}

function Moon({
  status,
  index,
  count,
  radius,
  color,
  dot,
  orbit,
}: {
  status: SubagentInfo["status"];
  index: number;
  count: number;
  radius: number;
  color: string;
  dot: number;
  orbit: boolean;
}) {
  // only subagents seen running get a moon; one that finishes plays its exit, then unmounts itself
  const [born] = useState(status === "running");
  const [gone, setGone] = useState(false);
  if (!born || gone) return null;

  const running = status === "running";
  const failed = status === "failed";
  // spread phases evenly; alternate speeds so moons drift relative to each other
  const phase = (index / Math.max(1, count)) * 360 + index * 23;
  const dur = 7 + (index % 3) * 2.2;
  const tint = failed ? FAIL : color;

  return (
    <span
      className={cn("absolute inset-0", orbit && "tos-orbit")}
      style={
        orbit
          ? ({
              "--tos-dur": `${dur}s`,
              "--tos-delay": `${-(phase / 360) * dur}s`,
            } as React.CSSProperties)
          : { transform: `rotate(${phase}deg)` }
      }
    >
      <motion.span
        className="absolute rounded-full"
        style={{
          width: dot,
          height: dot,
          left: "50%",
          top: "50%",
          marginLeft: -dot / 2,
          marginTop: -dot / 2 - radius,
          background: running ? `color-mix(in srgb, ${tint} 55%, white)` : tint,
          boxShadow: `0 0 ${dot + 2}px ${dot / 2}px ${tint}aa, 0 0 2px ${tint}`,
        }}
        initial={{ scale: 0, opacity: 0 }}
        animate={
          running
            ? { scale: 1, opacity: 1 }
            : failed
              ? { scale: [1, 1.9, 1.2, 1.7, 0], opacity: [1, 1, 1, 1, 0] }
              : { scale: [1, 2.2, 0], opacity: [1, 0.9, 0] }
        }
        transition={running ? { type: "spring", stiffness: 420, damping: 18 } : { duration: failed ? 1.1 : 0.8, ease: "easeOut" }}
        onAnimationComplete={() => {
          if (!running) setGone(true);
        }}
      />
    </span>
  );
}
