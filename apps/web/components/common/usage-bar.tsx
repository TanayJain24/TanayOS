"use client";

import { motion } from "framer-motion";
import { LEVEL_STYLE, compact, until } from "@/lib/format";
import type { ClaudeUsageWindow } from "@/lib/types";
import { useNow } from "@/lib/use-now";

export function UsageBar({ w }: { w: ClaudeUsageWindow }) {
  const now = useNow();
  const style = LEVEL_STYLE[w.level];
  const pct = Math.min(100, Math.max(0, w.percent));
  return (
    <div>
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <div className="flex items-baseline gap-2">
          <span className="font-mono text-sm text-white/90">{w.window}</span>
          <span className="font-mono text-[10px] tracking-widest uppercase" style={{ color: style.color }}>
            {style.label}
          </span>
        </div>
        <span className="font-mono text-xl tabular-nums" style={{ color: style.color }}>
          {Math.round(w.percent)}%
        </span>
      </div>
      <div className="relative h-2 overflow-hidden rounded-full bg-white/[0.06]">
        {[60, 80, 95].map((t) => (
          <span key={t} className="absolute top-0 h-full w-px bg-white/15" style={{ left: `${t}%` }} />
        ))}
        <motion.div
          className="h-full rounded-full"
          style={{ background: style.color, boxShadow: `0 0 12px ${style.color}88` }}
          initial={{ width: 0 }}
          animate={{ width: `${pct}%` }}
          transition={{ type: "spring", stiffness: 80, damping: 20 }}
        />
      </div>
      <div className="mt-2 flex flex-wrap justify-between gap-x-4 gap-y-1 font-mono text-[11px] text-white/40">
        <span>
          {compact(w.weighted_tokens)} / {compact(w.limit)} weighted · {w.messages} msgs
        </span>
        <span>resets in {until(w.resets_at, now)}</span>
      </div>
    </div>
  );
}
