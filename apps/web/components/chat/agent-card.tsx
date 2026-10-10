"use client";

// Inline mini-cards for agent lifecycle messages in chat (started / finished / ready to push / checks failed /
// pushed / sent back). Detected from the backend's summary wording (services/orchestrator report.py, ship.py,
// chat.py) + agent_id/provider; anything that doesn't match stays plain markdown.

import { useEffect, useState } from "react";
import Link from "next/link";
import { motion } from "framer-motion";
import { ArrowRight, CircleCheck, CircleX, ExternalLink, FileDiff, ListChecks, Loader2, Rocket, Send, Sparkles } from "lucide-react";
import { openUrl } from "@/lib/actions";
import { useEffects } from "@/lib/effects";
import { progressPercent } from "@/lib/progress";
import { hostOf } from "@/lib/ship";
import { play } from "@/lib/sound";
import { isAgentActive, useStore } from "@/lib/store";
import { themeFxOf } from "@/lib/themes";
import type { ChatMessage, Project } from "@/lib/types";
import { cn } from "@/lib/utils";
import { ShipPushAction } from "@/components/projects/ship-panel";
import { VerifyDialog, shipLinks } from "@/components/projects/ship-report";
import { cachedDiffStats, getDiffStats, type DiffStats } from "./diff-cache";
import { LazyDiffSheet } from "./diff-sheet-lazy";
import { Markdown } from "./markdown";
import { isFresh } from "./source";

export type CardKind = "started" | "finished" | "ready" | "checks_failed" | "pushed" | "sent_back";

export interface CardInfo {
  kind: CardKind;
  /** Project name as written in the message (bold), when present. */
  name: string | null;
  /** First line minus the recognised prefix — shown as the card's subtitle. */
  lead: string;
  /** Everything after the first line (lists, links, questions) — rendered as compact markdown. */
  body: string;
  branch?: string;
  task?: string;
}

const RE_STARTED = /^Started (?:a )?Claude Code agent(?: `[^`]+`)? on \*\*(.+?)\*\*/;
const RE_FINISHED = /^\*\*(.+?)\*\*(?::| —| -) Claude finished/;
const RE_PUSHED = /^Pushed \*\*(.+?)\*\* to `([^`]+)`\.?/;
const RE_SENT = /^Sent (\d+) items? back to Claude on \*\*(.+?)\*\*/;

/** Recognise an agent lifecycle summary; null → render as plain markdown. */
export function detectCard(m: ChatMessage): CardInfo | null {
  if (m.role !== "assistant") return null;
  const text = m.content.trim();
  const nl = text.indexOf("\n");
  const first = nl === -1 ? text : text.slice(0, nl);
  const body = nl === -1 ? "" : text.slice(nl + 1).trim();
  let r: RegExpExecArray | null;
  if ((r = RE_STARTED.exec(first))) {
    const task = /for(?: task)?:? (?:[“"](.+?)[”"]|\*\*(.+?)\*\*)/.exec(first);
    return { kind: "started", name: r[1], lead: first, body, task: task?.[1] ?? task?.[2] };
  }
  if ((r = RE_FINISHED.exec(first))) {
    const kind: CardKind = /Checks failed/.test(text) ? "checks_failed" : /Checks passed\. Review then click \*\*Push\*\*/.test(text) ? "ready" : "finished";
    return { kind, name: r[1], lead: first.slice(r[0].length).replace(/^[.\s]+/, ""), body };
  }
  if ((r = RE_PUSHED.exec(first))) return { kind: "pushed", name: r[1], branch: r[2], lead: first.slice(r[0].length).trim(), body };
  if ((r = RE_SENT.exec(first))) return { kind: "sent_back", name: r[2], lead: first.slice(r[0].length).replace(/^[:\s]+/, ""), body };
  return null;
}

function useCardProject(m: ChatMessage, info: CardInfo): Project | null {
  return useStore((s) => {
    const byRoute = m.route?.project ? s.projects.find((p) => p.id === m.route!.project) : null;
    if (byRoute) return byRoute;
    const agentPid = m.agent_id ? s.agents.find((a) => a.id === m.agent_id)?.project_id : null;
    const byAgent = agentPid ? s.projects.find((p) => p.id === agentPid) : null;
    if (byAgent) return byAgent;
    const n = info.name?.toLowerCase();
    return (n && s.projects.find((p) => p.name.toLowerCase() === n || p.id.toLowerCase() === n)) || null;
  });
}

const TITLE: Record<CardKind, string> = {
  started: "Agent started",
  finished: "Claude finished",
  ready: "Ready to push",
  checks_failed: "Checks failed",
  pushed: "Pushed",
  sent_back: "Sent back to Claude",
};

const played = new Set<string>();

const BTN =
  "inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] transition-colors disabled:opacity-40";
const BTN_GHOST = `${BTN} border-white/12 bg-white/[0.04] text-white/75 hover:bg-white/10 hover:text-white`;

export function AgentCard({ message: m, info, compact }: { message: ChatMessage; info: CardInfo; compact?: boolean }) {
  const fx = useEffects();
  const project = useCardProject(m, info);
  const pid = project?.id ?? null;
  const ship = useStore((s) => (pid ? s.ships[pid] : undefined));
  const agentId = m.agent_id ?? (info.kind !== "started" && info.kind !== "sent_back" ? (ship?.agent_id ?? null) : null);
  const agent = useStore((s) => (agentId ? s.agents.find((a) => a.id === agentId) : undefined));
  const running = !!agent && isAgentActive(agent);
  const pct = running ? progressPercent(agent.progress) : null;
  const color = project?.color ?? "#7c9cff";
  const [diffOpen, setDiffOpen] = useState(false);
  const [verifyOpen, setVerifyOpen] = useState(false);
  const [fresh] = useState(() => isFresh(m.created_at));

  // diff stats once the run is over (one cached fetch per agent)
  const wantsStats = !!agentId && !running && info.kind !== "sent_back" && (info.kind !== "started" || agent?.status === "COMPLETED");
  const [stats, setStats] = useState<DiffStats | null>(() => (agentId ? cachedDiffStats(agentId) : null));
  useEffect(() => {
    if (!wantsStats || !agentId || stats) return;
    let alive = true;
    getDiffStats(agentId)
      .then((s) => alive && setStats(s))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [wantsStats, agentId, stats]);

  // Racing AI run finished → engine rev (once, only for a message that just arrived)
  useEffect(() => {
    if (!fresh || played.has(m.id) || !pid) return;
    if ((info.kind === "finished" || info.kind === "ready") && themeFxOf(pid) === "racing") {
      played.add(m.id);
      play("rev");
    }
  }, [fresh, m.id, pid, info.kind]);

  const links = ship && project ? shipLinks(ship, project) : [];
  const siteUrl = info.kind === "pushed" ? (links[0]?.url ?? ship?.local_url) : (ship?.local_url ?? links[0]?.url);
  const canVerify = !!ship && !!project && (info.kind === "pushed" || info.kind === "ready") && ["pushed", "promoting", "promoted"].includes(ship.stage) && !!(ship.report?.fixed.length || links.length);

  let title = TITLE[info.kind];
  if (info.kind === "started" && agent) {
    if (running) title = "Agent working";
    else if (agent.status === "COMPLETED") title = "Agent finished";
    else if (agent.status === "FAILED") title = "Agent failed";
    else if (agent.status === "STOPPED") title = "Agent stopped";
  }
  if (info.kind === "pushed") title = `Pushed to ${info.branch ?? "remote"}`;
  const tone =
    info.kind === "checks_failed" || agent?.status === "FAILED" ? "#fb923c" : info.kind === "ready" || info.kind === "pushed" ? "#4ade80" : color;

  return (
    <motion.div
      initial={fx.on && fresh ? { opacity: 0, y: 8, scale: 0.985 } : false}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={{ type: "spring", stiffness: 380, damping: 32 }}
      className="relative overflow-hidden rounded-xl border border-white/[0.08] bg-[#0b0d14]/80 backdrop-blur-md"
      style={{ boxShadow: `0 10px 40px -24px ${color}` }}
    >
      <span aria-hidden className="absolute inset-y-0 left-0 w-[3px]" style={{ background: `linear-gradient(180deg, ${color}, ${color}55)`, boxShadow: `0 0 12px ${color}` }} />
      <span aria-hidden className="pointer-events-none absolute inset-0" style={{ background: `radial-gradient(120% 80% at 0% 0%, ${color}14, transparent 55%)` }} />
      <div className={cn("relative py-2.5 pr-3 pl-4", compact && "py-2")}>
        <div className="flex items-center gap-2.5">
          <StatusMark kind={info.kind} running={running} pct={pct} color={color} failed={agent?.status === "FAILED"} />
          <div className="min-w-0 flex-1">
            <div className="flex min-w-0 items-center gap-2">
              <span className="truncate text-[13px] font-medium text-white/92" style={{ color: tone === color ? undefined : tone }}>
                {title}
              </span>
              {project && (
                <span
                  className="shrink-0 rounded-full border px-1.5 py-px font-mono text-[10px]"
                  style={{ borderColor: `${color}40`, color, background: `${color}12` }}
                >
                  {project.name}
                </span>
              )}
              {running && pct != null && <span className="font-mono text-[10.5px] text-white/40 tabular-nums">{pct}%</span>}
            </div>
            {running && agent?.progress?.current ? (
              <div className="truncate font-mono text-[11px] text-white/40">{agent.progress.current}</div>
            ) : info.kind === "started" && info.task ? (
              <div className="truncate text-[12px] text-white/55">“{info.task}”</div>
            ) : info.lead ? (
              <div className="line-clamp-2 text-[12px] leading-snug text-white/60 [&_p]:my-0">
                <Markdown text={info.lead} />
              </div>
            ) : null}
          </div>
          {stats && stats.files > 0 && (
            <button
              type="button"
              onClick={() => setDiffOpen(true)}
              className="shrink-0 rounded-md px-1.5 py-0.5 font-mono text-[11px] text-white/45 tabular-nums transition-colors hover:bg-white/[0.06] hover:text-white/80"
              title="View diff"
            >
              <span className="text-[#86efac]">+{stats.adds}</span> <span className="text-[#fca5a5]">−{stats.dels}</span> · {stats.files} file{stats.files === 1 ? "" : "s"}
            </button>
          )}
        </div>

        {info.body && info.kind !== "started" && (
          <div className="mt-2 border-t border-white/[0.05] pt-2 text-[12.5px] leading-relaxed text-white/70">
            <Markdown text={info.body} />
          </div>
        )}

        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          {agentId && (
            <Link href={`/agents/${agentId}`} className={`${BTN} border-[#4ade80]/25 bg-[#4ade80]/[0.07] text-[#86efac] hover:bg-[#4ade80]/15`}>
              View agent <ArrowRight className="size-3" />
            </Link>
          )}
          {agentId && !running && info.kind !== "sent_back" && (
            <button type="button" onClick={() => setDiffOpen(true)} className={BTN_GHOST}>
              <FileDiff className="size-3" /> View diff
            </button>
          )}
          {siteUrl && info.kind !== "started" && info.kind !== "sent_back" && (
            <button type="button" onClick={() => openUrl(siteUrl, pid)} className={BTN_GHOST} title={siteUrl}>
              <ExternalLink className="size-3" /> Open {hostOf(siteUrl)}
            </button>
          )}
          {canVerify && (
            <button type="button" onClick={() => setVerifyOpen(true)} className={`${BTN} border-[#a78bfa]/30 bg-[#a78bfa]/10 text-[#c4b5fd] hover:bg-[#a78bfa]/20`}>
              <ListChecks className="size-3" /> Verify
            </button>
          )}
          {info.kind === "ready" && pid && (
            <ShipPushAction projectId={pid} className={`${BTN} border-[#4ade80]/35 bg-[#4ade80]/15 text-[#bbf7d0] hover:bg-[#4ade80]/25`} />
          )}
          {pid && (info.kind === "checks_failed" || info.kind === "finished") && (
            <Link href={`/projects/${pid}`} className={BTN_GHOST}>
              Ship status <ArrowRight className="size-3" />
            </Link>
          )}
        </div>
      </div>
      <LazyDiffSheet open={diffOpen} onOpenChange={setDiffOpen} agentId={agentId} title={`${project?.name ?? "Agent"} · ${agentId ?? ""}`} color={color} />
      {canVerify && ship && project && <VerifyDialog open={verifyOpen} onOpenChange={setVerifyOpen} project={project} ship={ship} />}
    </motion.div>
  );
}

/** Progress ring while running, else a status icon. */
function StatusMark({ kind, running, pct, color, failed }: { kind: CardKind; running: boolean; pct: number | null; color: string; failed?: boolean }) {
  if (running) return <ProgressRing pct={pct} color={color} />;
  const box = "flex size-7 shrink-0 items-center justify-center rounded-full border";
  if (failed || kind === "checks_failed")
    return (
      <span className={box} style={{ borderColor: "#fb923c55", background: "#fb923c14" }}>
        <CircleX className="size-3.5 text-[#fb923c]" />
      </span>
    );
  const Icon = kind === "pushed" ? Rocket : kind === "ready" ? CircleCheck : kind === "sent_back" ? Send : kind === "started" ? Sparkles : CircleCheck;
  const c = kind === "ready" || kind === "pushed" ? "#4ade80" : color;
  return (
    <span className={box} style={{ borderColor: `${c}50`, background: `${c}14` }}>
      <Icon className="size-3.5" style={{ color: c }} />
    </span>
  );
}

function ProgressRing({ pct, color }: { pct: number | null; color: string }) {
  const r = 11;
  const C = 2 * Math.PI * r;
  return (
    <span className="relative flex size-7 shrink-0 items-center justify-center">
      <svg viewBox="0 0 28 28" className={cn("absolute inset-0 size-7 -rotate-90", pct == null && "animate-spin")}>
        <circle cx="14" cy="14" r={r} fill="none" stroke="rgb(255 255 255 / 0.08)" strokeWidth="2.5" />
        <motion.circle
          cx="14"
          cy="14"
          r={r}
          fill="none"
          stroke={color}
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeDasharray={C}
          initial={false}
          animate={{ strokeDashoffset: C * (1 - (pct == null ? 0.25 : Math.max(0.04, pct / 100))) }}
          transition={{ type: "spring", stiffness: 120, damping: 20 }}
          style={{ filter: `drop-shadow(0 0 3px ${color})` }}
        />
      </svg>
      <Loader2 className="size-3 animate-spin text-white/40" style={{ animationDuration: "2.4s" }} />
    </span>
  );
}
