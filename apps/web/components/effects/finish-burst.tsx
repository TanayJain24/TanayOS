"use client";

// Finish moment. `useAgentFinish` watches the store for an agent going from active → COMPLETED/FAILED
// (never fires for agents that were already finished when the page loaded) and plays the sound once per
// agent, however many circles show it. <FinishBurst> draws the light burst + the progress ring snapping
// shut; <FailShake> wraps a circle and gives it a short red shake.

import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { useEffects } from "@/lib/effects";
import { play } from "@/lib/sound";
import { progressPercent } from "@/lib/progress";
import { isAgentActive, useStore } from "@/lib/store";
import type { Agent } from "@/lib/types";

const FAIL = "#f87171";

export interface FinishEvent {
  key: number;
  kind: "done" | "failed";
  /** where the progress ring was before it closed (0–100) */
  from: number;
}

const sounded = new Set<string>();
let seq = 0;

/** Fires when an agent for this project (or this one agent) finishes; clears itself after ~1.6s. */
export function useAgentFinish(filter: { projectId?: string | null; agentId?: string | null }): FinishEvent | null {
  const { projectId, agentId } = filter;
  const [ev, setEv] = useState<FinishEvent | null>(null);

  useEffect(() => {
    if (!projectId && !agentId) return;
    const mine = (a: Agent) => (agentId ? a.id === agentId : a.project_id === projectId);
    let prev = new Map(
      useStore
        .getState()
        .agents.filter(mine)
        .map((a) => [a.id, a] as const),
    );
    let timer: ReturnType<typeof setTimeout> | undefined;
    const unsub = useStore.subscribe((s) => {
      const next = new Map(s.agents.filter(mine).map((a) => [a.id, a] as const));
      for (const [id, a] of next) {
        const before = prev.get(id);
        if (!before || !isAgentActive(before) || isAgentActive(a)) continue;
        if (a.status !== "COMPLETED" && a.status !== "FAILED") continue;
        const kind = a.status === "COMPLETED" ? "done" : "failed";
        if (!sounded.has(id)) {
          sounded.add(id);
          play(kind === "done" ? "chime" : "thud");
        }
        setEv({
          key: ++seq,
          kind,
          from: progressPercent(before.progress) ?? progressPercent(a.progress) ?? 70,
        });
        clearTimeout(timer);
        timer = setTimeout(() => setEv(null), 1600);
      }
      prev = next;
    });
    return () => {
      unsub();
      clearTimeout(timer);
    };
  }, [projectId, agentId]);

  return ev;
}

/** Overlay for a circle of `size` px (put inside the circle's `relative` box). */
export function FinishBurst({ event, color, size, stroke = 2.75 }: { event: FinishEvent | null; color: string; size: number; stroke?: number }) {
  const fx = useEffects();
  if (!event || !fx.on) return null;
  const tint = event.kind === "done" ? color : FAIL;
  const pad = 6;
  const sparks = fx.full && event.kind === "done" ? 12 : 0;

  return (
    <span key={event.key} aria-hidden className="pointer-events-none absolute inset-0">
      {/* light burst */}
      <motion.span
        className="absolute rounded-full"
        style={{
          inset: -size * 0.35,
          background: `radial-gradient(circle, #ffffff${event.kind === "done" ? "dd" : "66"} 0%, ${tint}aa 22%, ${tint}33 48%, transparent 70%)`,
          mixBlendMode: "screen",
        }}
        initial={{ opacity: 0, scale: 0.55 }}
        animate={{
          opacity: [0, 1, 0],
          scale: fx.full ? [0.55, 1.15, 1.6] : [0.8, 1, 1.1],
        }}
        transition={{
          duration: event.kind === "done" ? 1.1 : 0.7,
          times: [0, 0.18, 1],
          ease: "easeOut",
        }}
      />
      {/* shock ring */}
      {fx.full && (
        <motion.span
          className="absolute inset-0 rounded-full border"
          style={{ borderColor: tint, boxShadow: `0 0 18px ${tint}` }}
          initial={{ opacity: 0.9, scale: 1 }}
          animate={{ opacity: 0, scale: 1.75 }}
          transition={{ duration: 0.9, ease: [0.2, 0.7, 0.3, 1] }}
        />
      )}
      {/* sparks */}
      {Array.from({ length: sparks }, (_, i) => {
        const a = (i / sparks) * Math.PI * 2 + 0.3;
        const d = size * (0.78 + (i % 3) * 0.12);
        return (
          <motion.span
            key={i}
            className="absolute top-1/2 left-1/2 -mt-[1.5px] -ml-[1.5px] size-[3px] rounded-full"
            style={{
              background: i % 2 ? "#fff" : tint,
              boxShadow: `0 0 6px ${tint}`,
            }}
            initial={{
              x: Math.cos(a) * size * 0.5,
              y: Math.sin(a) * size * 0.5,
              opacity: 1,
              scale: 1,
            }}
            animate={{
              x: Math.cos(a) * d,
              y: Math.sin(a) * d,
              opacity: 0,
              scale: 0.3,
            }}
            transition={{
              duration: 0.75 + (i % 4) * 0.08,
              ease: [0.15, 0.8, 0.3, 1],
            }}
          />
        );
      })}
      {/* the progress ring closing with a spring snap */}
      {event.kind === "done" && (
        <motion.svg
          viewBox="0 0 100 100"
          className="absolute"
          style={{ inset: -pad, width: size + pad * 2, height: size + pad * 2 }}
          initial={{ opacity: 1, scale: 1 }}
          animate={{ opacity: [1, 1, 0], scale: fx.full ? [1, 1, 1.09, 1] : 1 }}
          transition={{
            duration: 1.5,
            times: fx.full ? [0, 0.35, 0.5, 1] : [0, 0.7, 1],
          }}
        >
          <motion.circle
            cx="50"
            cy="50"
            r="47"
            fill="none"
            stroke={color}
            strokeWidth={stroke}
            strokeLinecap="round"
            transform="rotate(-90 50 50)"
            style={{ filter: `drop-shadow(0 0 4px ${color})` }}
            initial={{ pathLength: Math.max(0.02, event.from / 100) }}
            animate={{ pathLength: 1 }}
            transition={{
              type: "spring",
              stiffness: 210,
              damping: 15,
              mass: 0.8,
            }}
          />
        </motion.svg>
      )}
    </span>
  );
}

/** Wraps a circle: a short horizontal shake when `event` is a failure. */
export function FailShake({ event, children, className }: { event: FinishEvent | null; children: React.ReactNode; className?: string }) {
  const fx = useEffects();
  const shake = !!event && event.kind === "failed" && fx.on;
  return (
    <motion.div
      className={className}
      initial={false}
      animate={shake ? { x: fx.full ? [0, -6, 6, -5, 5, -2, 0] : [0, -3, 3, 0] } : { x: 0 }}
      transition={{ duration: 0.45, ease: "easeInOut" }}
    >
      {children}
    </motion.div>
  );
}
