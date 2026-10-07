"use client";

import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import type { TanayEvent } from "@/lib/types";
import { relTime } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { useStore } from "@/lib/store";
import { Empty } from "./page";

const COLOR: Record<string, string> = {
  agent: "#4ade80",
  task: "#7c9cff",
  project: "#c9c9d6",
  model: "#5ce1c8",
  chat: "#a5b8ff",
  usage: "#facc15",
  git: "#ff8a5c",
  server: "#71717a",
  ship: "#a78bfa",
};

function describe(e: TanayEvent): string {
  const d = (e.data ?? {}) as Record<string, unknown>;
  const s = (k: string) => (typeof d[k] === "string" || typeof d[k] === "number" ? String(d[k]) : "");
  switch (e.type) {
    case "agent.started":
      return s("task") || "agent started";
    case "agent.status":
      return `status → ${s("status").toLowerCase()}${d.exit_code != null ? ` (exit ${s("exit_code")})` : ""}`;
    case "agent.completed":
      return s("summary") || "agent completed";
    case "agent.failed":
      return s("error") || `agent failed${d.exit_code != null ? ` (exit ${s("exit_code")})` : ""}`;
    case "usage.warning":
      return s("message") || `Claude ${s("window")} at ${s("percent")}%`;
    case "chat.message":
      return `${s("role")}: ${s("content").slice(0, 120)}`;
    case "model.request":
    case "model.response":
      return [s("provider"), s("model"), s("kind")].filter(Boolean).join(" · ");
    case "git.commit":
      return s("message") || "commit";
    case "git.branch.created":
      return s("branch") || "branch created";
    case "ship.updated":
      return s("stage") ? `ship → ${s("stage").replace(/_/g, " ")}` : "ship updated";
    case "project.updated":
    case "project.created":
      return s("status") ? `status → ${s("status").toLowerCase()}` : s("name") || "updated";
    default:
      return s("title") || s("message") || s("status") || "";
  }
}

export function EventFeed({ events, empty = "No activity yet." }: { events: TanayEvent[]; empty?: string }) {
  const now = useNow();
  const projects = useStore((s) => s.projects);
  if (!events.length) return <Empty>{empty}</Empty>;
  return (
    <ol className="relative">
      <AnimatePresence initial={false}>
        {events.map((e) => {
          const color = COLOR[e.type.split(".")[0]] ?? "#a1a1aa";
          const project = projects.find((p) => p.id === e.project_id);
          return (
            <motion.li
              key={e.id}
              layout
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              className="group flex items-start gap-3 border-b border-white/[0.04] py-2.5 last:border-0"
            >
              <span className="mt-1.5 size-1.5 shrink-0 rounded-full" style={{ background: color, boxShadow: `0 0 6px ${color}` }} />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                  <span className="font-mono text-[11px]" style={{ color }}>
                    {e.type}
                  </span>
                  {project && (
                    <Link href={`/projects/${project.id}`} className="text-[11px] text-white/45 hover:text-white/80">
                      {project.name}
                    </Link>
                  )}
                  {e.agent_id && (
                    <Link href={`/agents/${e.agent_id}`} className="font-mono text-[10px] text-white/30 hover:text-white/70">
                      {e.agent_id}
                    </Link>
                  )}
                </div>
                {describe(e) && <p className="mt-0.5 truncate text-[13px] text-white/65">{describe(e)}</p>}
              </div>
              <time className="shrink-0 font-mono text-[10px] text-white/30 tabular-nums">{relTime(e.ts, now)}</time>
            </motion.li>
          );
        })}
      </AnimatePresence>
    </ol>
  );
}
