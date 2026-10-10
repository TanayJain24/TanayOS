"use client";

// Right-hand project rail: one big circle per project (status ring, agent progress arc, agent count). A project
// that needs the user (ready to push, task done, a question, a pending "Start Claude?", failures) lights up in
// its own colour, pops, pulses softly, shows why, and floats to the top. Hover (or tap) for quick actions.
// Collapsible to small circles on desktop; a slide-over from the right on narrow screens.

import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  AlertTriangle,
  ArrowRight,
  CircleCheck,
  ExternalLink,
  MessageCircleQuestion,
  Orbit,
  PanelRight,
  PanelRightClose,
  PanelRightOpen,
  Play,
  Rocket,
  Wrench,
  X,
} from "lucide-react";
import { answerProject, confirmSuggested, dismissAttention, openUrl } from "@/lib/actions";
import { mockAgentConversation } from "@/lib/live";
import { ATTENTION, ATTENTION_PRIORITY, chatConfirmations, projectAttention } from "@/lib/attention";
import { PROJECT_STATUS_COLOR } from "@/lib/format";
import { activityKind, fileFromActivity, fileFromOutput, progressPercent, projectProgress } from "@/lib/progress";
import { verifyOnStaging } from "@/lib/extension";
import { shipIsWarning, verifyTarget } from "@/lib/ship";
import { isAgentActive, projectHasFailure, useStore } from "@/lib/store";
import type { AgentProgress, AttentionKind, Project, ProjectAttention } from "@/lib/types";
import { cn } from "@/lib/utils";
import { AgentProgressView } from "@/components/agents/agent-progress";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { monogram } from "@/components/home/project-node";
import { useEffects } from "@/lib/effects";
import { BreathGlow } from "@/components/effects/breath-glow";
import { FailShake, FinishBurst, useAgentFinish } from "@/components/effects/finish-burst";
import { Moons } from "@/components/effects/moons";
import { ActivityTrail } from "@/components/effects/trail-canvas";
import { TypingLine } from "@/components/effects/typing-line";

const ACTIVITY_LABEL = { think: "exploring", edit: "editing", run: "working", commit: "committing", idle: "starting" } as const;
const COLLAPSED_KEY = "tanayos.rail.collapsed";
const SPRING = { type: "spring", stiffness: 380, damping: 30 } as const;

const KIND_ICON: Record<AttentionKind, typeof Rocket> = {
  needs_answer: MessageCircleQuestion,
  needs_confirmation: Play,
  checks_failed: AlertTriangle,
  agent_failed: AlertTriangle,
  deploy_failed: AlertTriangle,
  needs_work: Wrench,
  ready_to_push: Rocket,
  task_done: CircleCheck,
};

export interface RailItem {
  project: Project;
  color: string;
  attention: ProjectAttention[];
  agents: number;
  percent: number | null;
  progress: AgentProgress | null;
  /** the agent whose progress is shown (most recently started one with progress) */
  agentId: string | null;
  failing: boolean;
  localUrl: string | null;
  /** "Verify on staging" target when there's a report to check off (null otherwise). */
  verify: { url: string; label: string } | null;
  /** status ARCHIVED: hidden from the rail / constellation, never attention, listed last (still @-mentionable). */
  archived: boolean;
}

export const isArchived = (p: Pick<Project, "status">) => p.status === "ARCHIVED";

/** Projects with their attention + agent state, attention first (most urgent kind, newest), then busy ones.
 *  Archived projects come last with no attention (callers that draw the rail / planets filter them out). */
export function useRailItems(): RailItem[] {
  const projects = useStore((s) => s.projects);
  const agents = useStore((s) => s.agents);
  const ships = useStore((s) => s.ships);
  const chat = useStore((s) => s.chat);
  const dismissed = useStore((s) => s.attentionDismissed);
  const devServers = useStore((s) => s.devServers);
  return useMemo(() => {
    const confirmations = chatConfirmations(chat, projects);
    const order = new Map(projects.map((p, i) => [p.id, i]));
    const items = projects.map((p): RailItem => {
      const ship = ships[p.id];
      const mine = agents.filter((a) => a.project_id === p.id && isAgentActive(a));
      const progress = mine.length ? projectProgress(agents, p.id) : null;
      const lead = (progress && mine.find((a) => a.progress === progress)) || mine[0];
      const dev = devServers[p.id];
      const archived = isArchived(p);
      return {
        project: p,
        color: p.color ?? "#c9c9d6",
        attention: projectAttention(p, ship, confirmations, dismissed, (st) => mockAgentConversation(st.agent_id)),
        agents: mine.length,
        percent: mine.length ? progressPercent(progress) : null,
        progress,
        agentId: lead?.id ?? null,
        failing: !archived && (p.status === "BLOCKED" || projectHasFailure(agents, p.id) || shipIsWarning(ship?.stage)),
        localUrl: ship?.local_url ?? (dev?.running ? dev.url : null),
        verify: ship?.report?.fixed.length && !["queued", "agent_running"].includes(ship.stage) ? verifyTarget(ship, p.staging_url) : null,
        archived,
      };
    });
    const rank = (x: RailItem) => (x.archived ? 1000 : x.attention.length ? ATTENTION_PRIORITY.indexOf(x.attention[0].kind) : x.agents ? 50 : 100);
    return items.sort(
      (a, b) =>
        rank(a) - rank(b) ||
        (b.attention[0]?.created_at ?? "").localeCompare(a.attention[0]?.created_at ?? "") ||
        (order.get(a.project.id) ?? 0) - (order.get(b.project.id) ?? 0),
    );
  }, [projects, agents, ships, chat, dismissed, devServers]);
}

/** Number of projects asking for the user (for the narrow-screen toggle in the top bar). */
export function useAttentionCount(): number {
  return useRailItems().filter((x) => x.attention.length).length;
}

const subscribeLg = (cb: () => void) => {
  const mq = window.matchMedia("(min-width: 1024px)");
  mq.addEventListener("change", cb);
  return () => mq.removeEventListener("change", cb);
};
const useIsLg = () =>
  useSyncExternalStore(
    subscribeLg,
    () => window.matchMedia("(min-width: 1024px)").matches,
    () => true,
  );

export function ProjectRail() {
  const pref = useStore((s) => s.railCollapsed);
  const open = useStore((s) => s.railOpen);
  const set = useStore((s) => s.set);
  const lg = useIsLg();
  const collapsed = pref || !lg; // md..lg is tight next to the left sidebar: always slim there

  useEffect(() => {
    try {
      if (localStorage.getItem(COLLAPSED_KEY) === "1") set({ railCollapsed: true });
    } catch {
      /* storage unavailable */
    }
  }, [set]);
  const toggle = () => {
    const next = !useStore.getState().railCollapsed;
    set({ railCollapsed: next });
    try {
      localStorage.setItem(COLLAPSED_KEY, next ? "1" : "0");
    } catch {
      /* storage unavailable */
    }
  };

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && set({ railOpen: false });
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, set]);

  return (
    <>
      <aside
        aria-label="Projects"
        className={cn(
          "sticky top-0 z-30 hidden h-dvh shrink-0 border-l border-white/[0.05] bg-[#07080b] transition-[width] duration-200 md:block",
          collapsed ? "w-[76px]" : "w-[148px]",
        )}
      >
        <RailBody collapsed={collapsed} onToggle={lg ? toggle : undefined} />
      </aside>

      <AnimatePresence>
        {open && (
          <div className="fixed inset-0 z-50 md:hidden">
            <motion.div
              className="absolute inset-0 bg-black/60 backdrop-blur-sm"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => set({ railOpen: false })}
            />
            <motion.aside
              aria-label="Projects"
              className="absolute inset-y-0 right-0 w-[min(13rem,80vw)] border-l border-white/[0.08] bg-[#07080b] shadow-2xl"
              initial={{ x: "100%" }}
              animate={{ x: 0 }}
              exit={{ x: "100%" }}
              transition={{ type: "spring", stiffness: 420, damping: 40 }}
            >
              <RailBody collapsed={false} onClose={() => set({ railOpen: false })} />
            </motion.aside>
          </div>
        )}
      </AnimatePresence>
    </>
  );
}

function RailBody({ collapsed, onToggle, onClose }: { collapsed: boolean; onToggle?: () => void; onClose?: () => void }) {
  const all = useRailItems();
  const items = useMemo(() => all.filter((x) => !x.archived), [all]);
  const reduce = useReducedMotion();
  const waiting = items.filter((x) => x.attention.length).length;
  return (
    <div className="flex h-full flex-col">
      <div className={cn("flex h-14 shrink-0 items-center border-b border-white/[0.04]", collapsed ? "justify-center" : "justify-between pr-2 pl-4")}>
        {!collapsed && (
          <div className="flex items-center gap-2">
            <span className="label">Projects</span>
            {waiting > 0 && (
              <span className="rounded-full bg-[#facc15]/15 px-1.5 font-mono text-[10px] text-[#fde68a] tabular-nums" title={`${waiting} need you`}>
                {waiting}
              </span>
            )}
          </div>
        )}
        {onToggle && (
          <RailIconButton label={collapsed ? "Expand projects" : "Collapse projects"} onClick={onToggle}>
            {collapsed ? <PanelRightOpen className="size-4" /> : <PanelRightClose className="size-4" />}
          </RailIconButton>
        )}
        {onClose && (
          <RailIconButton label="Close projects" onClick={onClose}>
            <X className="size-4" />
          </RailIconButton>
        )}
      </div>

      <ul
        className={cn(
          "min-h-0 flex-1 overflow-x-hidden overflow-y-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
          collapsed ? "space-y-4 py-5" : "space-y-5 py-6",
        )}
      >
        {items.map((item) => (
          <motion.li key={item.project.id} layout={reduce ? false : "position"} transition={SPRING} className="flex justify-center">
            <RailNode item={item} collapsed={collapsed} onNavigate={onClose} />
          </motion.li>
        ))}
        {!items.length && <li className="px-3 text-center font-mono text-[10px] text-white/30">No projects</li>}
      </ul>

      <Link
        href="/projects"
        onClick={onClose}
        className="flex h-10 shrink-0 items-center justify-center gap-1.5 border-t border-white/[0.04] font-mono text-[10.5px] text-white/30 transition-colors hover:text-white/70"
        title="Open the orbit"
      >
        <Orbit className="size-3.5" />
        {!collapsed && (
          <>
            orbit <ArrowRight className="size-3" />
          </>
        )}
      </Link>
    </div>
  );
}

function RailIconButton({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={<button type="button" aria-label={label} onClick={onClick} />}
        className="flex size-8 items-center justify-center rounded-lg text-white/45 transition-colors hover:bg-white/[0.06] hover:text-white/85"
      >
        {children}
      </TooltipTrigger>
      <TooltipContent side="left">{label}</TooltipContent>
    </Tooltip>
  );
}

/* ------------------------------ node ------------------------------ */

function RailNode({ item, collapsed, onNavigate }: { item: RailItem; collapsed: boolean; onNavigate?: () => void }) {
  const { project: p, color, attention, agents, percent, failing, progress, agentId } = item;
  const router = useRouter();
  const reduce = useReducedMotion();
  const fx = useEffects();
  const finish = useAgentFinish({ projectId: p.id });
  const current = progress ? (progress.current ?? progress.todos.find((t) => t.status === "in_progress")?.content ?? null) : null;
  // the file Claude is touching: from the activity line ("Editing visualization/server.py"), else the
  // newest Read/Edit(...) in its terminal output. Only computed when the trail can show.
  const trail = !collapsed && fx.full && agents > 0;
  const fromOutput = useStore((s) => {
    if (!trail || !agentId) return null;
    const f = fileFromOutput(s.outputs[agentId]?.items);
    return f ? `${f.editing ? "w" : "r"}${f.file}` : null;
  });
  const activityFile = fileFromActivity(current);
  const file = activityFile ?? fromOutput?.slice(1) ?? null;
  const editing = activityFile ? /^\s*(edit|writ|multiedit)/i.test(current ?? "") : fromOutput?.[0] === "w";
  const [open, setOpen] = useState(false);
  const size = collapsed ? 46 : 84;
  const top = attention[0];
  const lit = !!top;
  const kind = top ? ATTENTION[top.kind] : null;
  const ring = failing && !lit ? "#fb923c" : color;
  const dim = !lit && !agents && !failing && p.status !== "ACTIVE";
  // remount the body when the reason changes so it pops again
  const popKey = attention.map((a) => `${a.kind}:${a.created_at}`).join("|") || "calm";
  const Icon = top ? KIND_ICON[top.kind] : null;

  const goProject = () => {
    onNavigate?.();
    router.push(`/projects/${p.id}`);
  };

  return (
    <div className="flex w-full flex-col items-center">
      <FailShake event={finish} className="flex justify-center">
        <Popover
          open={open}
          onOpenChange={(next, details) => {
            // desktop: a click goes to the project page; touch: a tap opens the card
            if (next && details.reason === "trigger-press" && window.matchMedia("(hover: hover)").matches) {
              goProject();
              return;
            }
            setOpen(next);
          }}
        >
          <PopoverTrigger
            openOnHover
            delay={140}
            closeDelay={160}
            aria-label={`${p.name}${kind ? ` — ${kind.label}` : ""}`}
            className="group relative shrink-0 rounded-full outline-none focus-visible:ring-2 focus-visible:ring-white/40"
            style={{ width: size, height: size }}
          >
            {/* attention: glow halo + expanding ping ring, in the project's colour */}
            {lit && (
              <>
                <span
                  aria-hidden
                  className="motion-safe:animate-attention-breathe pointer-events-none absolute rounded-full"
                  style={{
                    inset: collapsed ? -10 : -16,
                    background: `radial-gradient(circle, ${color}55 0%, ${color}22 42%, transparent 70%)`,
                  }}
                />
                <span
                  aria-hidden
                  className="motion-safe:animate-attention-ping pointer-events-none absolute inset-0 rounded-full border"
                  style={{ borderColor: `${color}aa` }}
                />
              </>
            )}
            {/* thinking pulse: breathes faster while Claude reads/searches, steady while it edits, flashes on commit */}
            {!lit && agents > 0 && <BreathGlow color={color} current={current} inset={collapsed ? -9 : -14} />}

            <motion.span
              key={popKey}
              aria-hidden
              className="absolute inset-0 rounded-full border bg-[#0b0d12] transition-[border-color,box-shadow] duration-300 group-hover:brightness-125"
              initial={lit && !reduce ? { scale: 0.86 } : false}
              animate={{ scale: lit && !reduce ? 1.05 : 1 }}
              transition={{
                type: "spring",
                stiffness: 520,
                damping: 13,
                mass: 0.9,
              }}
              style={{
                borderColor: lit ? color : `${ring}${dim ? "33" : "66"}`,
                boxShadow: lit
                  ? `0 0 0 1px ${color}66, 0 0 22px -2px ${color}aa, 0 0 56px -8px ${color}77, inset 0 0 22px -6px ${color}88`
                  : `inset 0 0 18px -6px ${ring}55`,
              }}
            />

            {/* agent progress: arc = percent of the plan, spinning arc while there's no plan yet */}
            {agents > 0 && (
              <svg
                viewBox="0 0 100 100"
                className={cn("pointer-events-none absolute -inset-[6px] h-[calc(100%+12px)] w-[calc(100%+12px)]", percent == null && "animate-orbit-spin")}
                aria-hidden
              >
                <circle cx="50" cy="50" r="47" fill="none" stroke={color} strokeOpacity="0.15" strokeWidth={collapsed ? 3 : 2} />
                <circle
                  cx="50"
                  cy="50"
                  r="47"
                  fill="none"
                  stroke={percent != null && percent >= 100 ? "#4ade80" : color}
                  strokeWidth={collapsed ? 4 : 2.75}
                  strokeLinecap="round"
                  pathLength={100}
                  strokeDasharray={percent != null ? `${Math.max(2, percent)} 100` : "22 78"}
                  transform="rotate(-90 50 50)"
                  style={{
                    transition: "stroke-dasharray 0.8s ease-out",
                    filter: `drop-shadow(0 0 3px ${color})`,
                  }}
                />
              </svg>
            )}

            <span
              className={cn("absolute inset-0 flex items-center justify-center font-mono tracking-wide", collapsed ? "text-[11px]" : "text-[15px]")}
              style={{
                color: dim ? "#ffffff66" : lit ? "#fff" : color,
                textShadow: lit ? `0 0 12px ${color}` : undefined,
              }}
            >
              {monogram(p.name)}
            </span>

            {agents > 0 && progress && progress.subagents.length > 0 && (
              <Moons subagents={progress.subagents} color={color} size={size} gap={collapsed ? 8 : 11} dot={collapsed ? 4 : 5} />
            )}
            <FinishBurst event={finish} color={color} size={size} stroke={collapsed ? 4 : 2.75} />

            {agents > 0 && (
              <span
                className={cn(
                  "absolute flex items-center justify-center rounded-full border-2 border-[#07080b] font-mono font-medium text-black tabular-nums",
                  collapsed ? "-right-1 -bottom-1 size-[18px] text-[9px]" : "right-0 bottom-0 size-6 text-[10.5px]",
                )}
                style={{ background: color }}
                title={`${agents} agent${agents === 1 ? "" : "s"} running`}
              >
                {agents}
              </span>
            )}
            {top && Icon && kind && (
              <span
                className={cn(
                  "absolute flex items-center justify-center rounded-full border-2 border-[#07080b] text-black",
                  collapsed ? "-top-1 -right-1 size-[18px]" : "top-0 right-0 size-6",
                )}
                style={{
                  background: kind.color,
                  boxShadow: `0 0 12px -1px ${kind.color}`,
                }}
              >
                <Icon className={collapsed ? "size-2.5" : "size-3.5"} strokeWidth={2.5} />
              </span>
            )}
            {failing && !lit && (
              <span
                className={cn(
                  "absolute flex items-center justify-center rounded-full border-2 border-[#07080b] bg-[#fb923c] text-black",
                  collapsed ? "-top-1 -right-1 size-[18px]" : "top-0 right-0 size-6",
                )}
              >
                <AlertTriangle className={collapsed ? "size-2.5" : "size-3.5"} />
              </span>
            )}
          </PopoverTrigger>
          <PopoverContent side="left" align="center" sideOffset={14} className="w-72 p-0">
            <NodeCard item={item} onDone={() => setOpen(false)} onNavigate={onNavigate} />
          </PopoverContent>
        </Popover>
      </FailShake>

      {trail && <ActivityTrail color={color} file={file} label={ACTIVITY_LABEL[activityKind(current)]} editing={editing} circleSize={size} gap={12} />}

      {!collapsed && (
        <div className="mt-2.5 flex w-full min-w-0 flex-col items-center px-2 text-center">
          <div className={cn("w-full truncate text-[12.5px]", dim ? "text-white/45" : lit ? "text-white" : "text-white/85")} title={p.name}>
            {p.name}
          </div>
          <AnimatePresence mode="popLayout" initial={false}>
            {top && kind ? (
              <motion.span
                key={top.kind}
                initial={reduce ? false : { opacity: 0, y: -4, scale: 0.9 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, scale: 0.9 }}
                transition={SPRING}
                className="mt-1 inline-flex max-w-full items-center gap-1 truncate rounded-full border px-2 py-px font-mono text-[9.5px] leading-[15px] whitespace-nowrap"
                style={{
                  color: kind.color,
                  borderColor: `${kind.color}55`,
                  background: `${kind.color}14`,
                  boxShadow: `0 0 14px -4px ${kind.color}`,
                }}
              >
                {kind.label}
                {attention.length > 1 && <span className="opacity-60">+{attention.length - 1}</span>}
              </motion.span>
            ) : (
              <motion.span key="status" initial={false} animate={{ opacity: 1 }} className="mt-1 flex items-center gap-1 font-mono text-[10px] text-white/40">
                {agents > 0 ? (
                  <span className="tabular-nums" style={{ color }}>
                    {percent != null ? `${Math.round(percent)}%` : "working"} · {agents} ag
                  </span>
                ) : (
                  <>
                    <span
                      className="size-1.5 rounded-full"
                      style={{
                        background: failing ? "#fb923c" : PROJECT_STATUS_COLOR[p.status],
                      }}
                    />
                    {failing && p.status === "ACTIVE" ? "failed" : p.status === "ACTIVE" ? "idle" : p.status.toLowerCase()}
                  </>
                )}
              </motion.span>
            )}
          </AnimatePresence>
          {agents > 0 && !lit && (
            <TypingLine text={current ?? "Working…"} color={color} className="mt-1 max-w-full text-[9.5px] leading-[13px] text-white/45" />
          )}
        </div>
      )}
    </div>
  );
}

/* ------------------------------ hover card ------------------------------ */

function NodeCard({ item, onDone, onNavigate }: { item: RailItem; onDone: () => void; onNavigate?: () => void }) {
  const { project: p, color, attention, progress, agents } = item;
  const router = useRouter();
  const pathname = usePathname();
  const answer = attention.find((a) => a.kind === "needs_answer");
  const confirm = attention.find((a) => a.kind === "needs_confirmation");
  const done = attention.find((a) => a.kind === "task_done");
  const url = attention.find((a) => a.url)?.url ?? item.localUrl;
  const close = () => {
    onDone();
    onNavigate?.();
  };
  const toChat = () => {
    if (pathname !== "/" && pathname !== "/chat") router.push("/");
  };

  return (
    <div className="text-left">
      <div className="flex items-center gap-2 border-b border-white/[0.06] px-3 py-2.5">
        <span className="size-2 shrink-0 rounded-full" style={{ background: color, boxShadow: `0 0 8px ${color}` }} />
        <span className="min-w-0 flex-1 truncate text-[13px] text-white">{p.name}</span>
        <span className="font-mono text-[10px]" style={{ color: PROJECT_STATUS_COLOR[p.status] }}>
          {p.status.toLowerCase()}
        </span>
      </div>

      <div className="space-y-2.5 px-3 py-2.5">
        {attention.length > 0 ? (
          <ul className="space-y-2">
            {attention.map((a) => {
              const k = ATTENTION[a.kind];
              const Icon = KIND_ICON[a.kind];
              return (
                <li key={`${a.kind}-${a.created_at}`} className="flex gap-2">
                  <span className="mt-px flex size-4 shrink-0 items-center justify-center rounded-full text-black" style={{ background: k.color }}>
                    <Icon className="size-2.5" strokeWidth={2.5} />
                  </span>
                  <div className="min-w-0">
                    <div className="text-[11.5px] font-medium" style={{ color: k.color }}>
                      {k.label}
                    </div>
                    <p className="line-clamp-3 text-[12px] leading-snug text-white/70">{a.message}</p>
                  </div>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-[12px] text-white/45">{p.description || "Nothing needs you here."}</p>
        )}
        {agents > 0 && progress && <AgentProgressView progress={progress} variant="mini" color={color} />}
      </div>

      <div className="flex flex-wrap gap-1.5 border-t border-white/[0.06] px-3 py-2.5">
        {answer && (
          <CardButton
            primary
            color={ATTENTION.needs_answer.color}
            onClick={() => {
              close();
              void answerProject(p.id, answer);
              toChat();
            }}
          >
            <MessageCircleQuestion className="size-3" /> Answer
          </CardButton>
        )}
        {confirm?.command && (
          <CardButton
            primary
            color={ATTENTION.needs_confirmation.color}
            onClick={() => {
              close();
              toChat();
              void confirmSuggested(confirm);
            }}
          >
            <Play className="size-3" /> {confirm.label ?? "Start"}
          </CardButton>
        )}
        {item.verify && (
          <CardButton
            primary={!answer && !confirm}
            color="#a78bfa"
            title={item.verify.url}
            onClick={() => {
              verifyOnStaging(item.verify!.url, p.id); // synchronous in the click handler
              if (done) void dismissAttention(p.id, attention, "task_done");
              onDone();
            }}
          >
            <PanelRight className="size-3" /> {item.verify.label}
          </CardButton>
        )}
        {url && url !== item.verify?.url && (
          <CardButton
            primary={!answer && !confirm && !item.verify}
            color="#4ade80"
            title={url}
            onClick={() => {
              openUrl(url, p.id); // via /launch, synchronous in the click handler: never opened automatically
              if (done) void dismissAttention(p.id, attention, "task_done");
              onDone();
            }}
          >
            <ExternalLink className="size-3" /> Open localhost
          </CardButton>
        )}
        <CardButton
          onClick={() => {
            close();
            router.push(`/projects/${p.id}`);
          }}
        >
          Review <ArrowRight className="size-3" />
        </CardButton>
        {attention.length > 0 && (
          <CardButton
            onClick={() => {
              onDone();
              void dismissAttention(p.id, attention);
            }}
            className="ml-auto"
          >
            Dismiss
          </CardButton>
        )}
      </div>
    </div>
  );
}

function CardButton({
  children,
  onClick,
  primary,
  color = "#ffffff",
  title,
  className,
}: {
  children: React.ReactNode;
  onClick: () => void;
  primary?: boolean;
  color?: string;
  title?: string;
  className?: string;
}) {
  return (
    <button
      type="button"
      title={title}
      onClick={onClick}
      className={cn(
        "inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-[11.5px] transition-colors",
        primary ? "font-medium text-black hover:brightness-110" : "border-white/10 text-white/70 hover:bg-white/[0.06] hover:text-white",
        className,
      )}
      style={primary ? { background: color, borderColor: color } : undefined}
    >
      {children}
    </button>
  );
}
