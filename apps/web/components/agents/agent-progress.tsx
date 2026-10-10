"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Check, ChevronRight, CircleCheck, CircleX, Loader2, Workflow } from "lucide-react";
import type { AgentProgress as Progress, SubagentInfo, TodoItem } from "@/lib/types";
import { duration } from "@/lib/format";
import { progressLine, progressPercent, subagentCounts } from "@/lib/progress";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";
import { TypingLine } from "@/components/effects/typing-line";

const DONE = "#4ade80";

/* ------------------------------- bar ------------------------------- */

export function ProgressBar({
  percent,
  color = "#7c9cff",
  active = true,
  className,
}: {
  percent: number | null;
  color?: string;
  active?: boolean;
  className?: string;
}) {
  const complete = percent !== null && percent >= 100;
  const fill = complete ? DONE : color;
  return (
    <div
      className={cn("relative h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]", className)}
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent === null ? undefined : Math.round(percent)}
    >
      {percent === null ? (
        active ? (
          <span
            className="animate-indeterminate absolute inset-y-0 left-0 w-2/5 rounded-full"
            style={{ background: `linear-gradient(90deg, transparent, ${fill}, transparent)` }}
          />
        ) : null
      ) : (
        <span
          className="absolute inset-y-0 left-0 overflow-hidden rounded-full transition-[width] duration-700 ease-out"
          style={{
            width: `${Math.max(percent, 2)}%`,
            background: `linear-gradient(90deg, ${fill}99, ${fill})`,
            boxShadow: `0 0 10px -1px ${fill}aa`,
          }}
        >
          {active && !complete && (
            <span className="animate-sheen absolute inset-y-0 left-0 w-1/4 bg-gradient-to-r from-transparent via-white/45 to-transparent" />
          )}
        </span>
      )}
    </div>
  );
}

/* ----------------------------- subagents ----------------------------- */

function SubIcon({ status, className }: { status: SubagentInfo["status"]; className?: string }) {
  if (status === "running") return <Loader2 className={cn("size-3 shrink-0 animate-spin text-[#7c9cff]", className)} />;
  if (status === "failed") return <CircleX className={cn("size-3 shrink-0 text-[#f87171]", className)} />;
  return <CircleCheck className={cn("size-3 shrink-0 text-[#4ade80]", className)} />;
}

export function SubagentChips({ subagents, defaultOpen = false }: { subagents: SubagentInfo[]; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const now = useNow();
  if (!subagents.length) return null;
  const { running, failed } = subagentCounts({ subagents } as Progress);
  return (
    <div className="min-w-0">
      <button
        type="button"
        onClick={(e) => {
          e.preventDefault();
          e.stopPropagation();
          setOpen((o) => !o);
        }}
        aria-expanded={open}
        className="group inline-flex items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.03] py-0.5 pr-2 pl-1.5 font-mono text-[10.5px] text-white/60 transition-colors hover:border-white/15 hover:text-white/85"
      >
        <Workflow className="size-3 text-[#a78bfa]" />
        <span>
          {subagents.length} subagent{subagents.length === 1 ? "" : "s"}
          {running > 0 && <span className="text-[#a5b8ff]"> · {running} running</span>}
          {failed > 0 && <span className="text-[#fca5a5]"> · {failed} failed</span>}
        </span>
        <span className="flex items-center gap-0.5">
          {subagents.slice(0, 12).map((s) => (
            <span
              key={s.id}
              className={cn("size-1.5 rounded-full", s.status === "running" && "animate-pulse")}
              style={{ background: s.status === "running" ? "#7c9cff" : s.status === "failed" ? "#f87171" : "#4ade80" }}
            />
          ))}
        </span>
        <ChevronRight className={cn("size-3 text-white/30 transition-transform", open && "rotate-90")} />
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.ul
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.18 }}
            className="mt-1.5 overflow-hidden rounded-lg border border-white/[0.06] bg-black/25"
          >
            {subagents.map((s) => (
              <li key={s.id} className="flex items-center gap-2 border-t border-white/[0.04] px-2.5 py-1.5 first:border-t-0">
                <SubIcon status={s.status} />
                <span className={cn("min-w-0 flex-1 truncate text-[12px]", s.status === "running" ? "text-white/85" : "text-white/50")}>
                  {s.description || s.id}
                </span>
                <span className="font-mono text-[10px] text-white/30 tabular-nums">
                  {s.started_at ? duration(s.started_at, s.finished_at ? new Date(s.finished_at).getTime() : now) : ""}
                </span>
              </li>
            ))}
          </motion.ul>
        )}
      </AnimatePresence>
    </div>
  );
}

/* ------------------------------- todos ------------------------------- */

export function TodoList({ todos, color = "#7c9cff" }: { todos: TodoItem[]; color?: string }) {
  if (!todos.length) return null;
  return (
    <ol className="space-y-0.5">
      {todos.map((t, i) => {
        const cur = t.status === "in_progress";
        const done = t.status === "completed";
        return (
          <li
            key={`${i}-${t.content}`}
            className={cn(
              "flex items-start gap-2.5 rounded-md border px-2 py-1.5 text-[12.5px] transition-colors",
              cur ? "text-white" : "border-transparent",
              done ? "text-white/40" : !cur && "text-white/65",
            )}
            style={cur ? { borderColor: `${color}40`, background: `${color}12` } : undefined}
          >
            <span
              className={cn("mt-px flex size-3.5 shrink-0 items-center justify-center rounded-[4px] border", done ? "border-transparent" : "border-white/25")}
              style={done ? { background: DONE } : cur ? { borderColor: color } : undefined}
            >
              {done && <Check className="size-2.5 text-black" strokeWidth={3} />}
              {cur && <span className="size-1.5 animate-pulse rounded-[2px]" style={{ background: color }} />}
            </span>
            <span className={cn("min-w-0 flex-1 leading-snug", done && "line-through decoration-white/20")}>{t.content}</span>
            {cur && (
              <span className="font-mono text-[9.5px] tracking-wider uppercase" style={{ color }}>
                now
              </span>
            )}
          </li>
        );
      })}
    </ol>
  );
}

/* ------------------------------ composite ------------------------------ */

/**
 * Agent progress at three densities:
 *  - "row": list cards (bar + "3/7 · current" + subagent chip)
 *  - "full": agent page header (adds the todo list and expanded subagents)
 *  - "mini": one line for tooltips (bar + line)
 */
export function AgentProgressView({
  progress,
  variant = "row",
  color = "#7c9cff",
  active = true,
  className,
}: {
  progress: Progress;
  variant?: "row" | "full" | "mini";
  color?: string;
  active?: boolean;
  className?: string;
}) {
  const pct = progressPercent(progress);
  const line = progressLine(progress) || (active ? "Working…" : "");
  const pctLabel = pct === null ? null : `${Math.round(pct)}%`;

  if (variant === "mini") {
    return (
      <div className={cn("min-w-0", className)}>
        <div className="mb-1 flex items-center gap-2 font-mono text-[10.5px]">
          <span className="min-w-0 flex-1 truncate text-white/60">{line}</span>
          {pctLabel && <span className="text-white/80 tabular-nums">{pctLabel}</span>}
        </div>
        <ProgressBar percent={pct} color={color} active={active} className="h-1" />
        {progress.subagents.length > 0 && (
          <div className="mt-1 font-mono text-[10px] text-white/40">
            {progress.subagents.length} subagent{progress.subagents.length === 1 ? "" : "s"} · {subagentCounts(progress).running} running
          </div>
        )}
      </div>
    );
  }

  const header = (
    <div className="flex items-center gap-3">
      <ProgressBar percent={pct} color={color} active={active} className={variant === "full" ? "h-2" : undefined} />
      <span className="w-9 shrink-0 text-right font-mono text-[11px] text-white/70 tabular-nums">{pctLabel ?? "—"}</span>
    </div>
  );

  if (variant === "row") {
    return (
      <div className={cn("min-w-0 space-y-1.5", className)}>
        {header}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          {active ? (
            <TypingLine text={line} color={color} className="min-w-0 flex-1 text-[11px] text-white/55" />
          ) : (
            <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-white/55">{line}</span>
          )}
          <SubagentChips subagents={progress.subagents} />
        </div>
      </div>
    );
  }

  return (
    <section className={cn("panel p-4", className)}>
      <div className="mb-2.5 flex items-center justify-between gap-3">
        <h2 className="label">progress</h2>
        <span className="font-mono text-[10.5px] text-white/35 tabular-nums">
          {progress.total > 0 ? `${progress.done}/${progress.total} steps` : "no plan yet"}
          {progress.tool_calls > 0 && ` · ${progress.tool_calls} tool calls`}
        </span>
      </div>
      {header}
      {active ? (
        <TypingLine text={line} color={color} className="mt-2 text-[12px] text-white/70" />
      ) : (
        <div className="mt-2 truncate font-mono text-[12px] text-white/70">{line}</div>
      )}
      {(progress.todos.length > 0 || progress.subagents.length > 0) && (
        <div className="mt-3.5 grid gap-4 md:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
          {progress.todos.length > 0 ? <TodoList todos={progress.todos} color={color} /> : <div />}
          {progress.subagents.length > 0 && (
            <div className="min-w-0">
              <SubagentChips subagents={progress.subagents} defaultOpen />
            </div>
          )}
        </div>
      )}
    </section>
  );
}
