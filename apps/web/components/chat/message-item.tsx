"use client";

import Link from "next/link";
import { motion, type TargetAndTransition, type Transition } from "framer-motion";
import { ArrowRight, ArrowRightLeft, ExternalLink, ListChecks, Play } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useEffects } from "@/lib/effects";
import { toast } from "sonner";
import type { ChatMessage } from "@/lib/types";
import { acceptSuggestedMove, sendChat } from "@/lib/actions";
import { topicOf } from "@/lib/topics";
import { hasShipWorkflow } from "@/lib/ship";
import { useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Markdown } from "./markdown";
import { RouteChip, SourceGlyph } from "./route-chip";
import { AgentCard, detectCard } from "./agent-card";
import { isFresh, sourceOf, type Source } from "./source";

async function handoff(url: string, prompt: string) {
  try {
    await navigator.clipboard.writeText(prompt);
    toast.success("Prompt copied", { description: "Paste it into ChatGPT (attach your image there)." });
  } catch {
    toast.message("Couldn't copy automatically", { description: "Copy your prompt manually." });
  }
  window.open(url, "_blank", "noopener,noreferrer");
}

/** Project id of the agent's project when that project uses the ship workflow. */
function useShipProject(agentId: string | null, routeProject: string | null | undefined): string | null {
  return useStore((s) => {
    if (!agentId) return null;
    const pid = s.agents.find((a) => a.id === agentId)?.project_id ?? routeProject ?? null;
    return pid && hasShipWorkflow(s.shipConfigs[pid], s.ships[pid]) ? pid : null;
  });
}

const CHECKLIST = /^\s*[-*] \[[ xX]\]/m;

/** Project whose ship checklist this message summarises (route → agent → a project named in the text). */
function useChecklistProject(m: ChatMessage): string | null {
  return useStore((s) => {
    if (m.role !== "assistant" || !CHECKLIST.test(m.content)) return null;
    if (m.route?.project) return m.route.project;
    const fromAgent = m.agent_id ? s.agents.find((a) => a.id === m.agent_id)?.project_id : null;
    if (fromAgent) return fromAgent;
    const lower = m.content.toLowerCase();
    return s.projects.find((p) => lower.includes(p.id.toLowerCase()) || lower.includes(p.name.toLowerCase()))?.id ?? null;
  });
}

/** "Looks like Racing AI — Move there": TanayOS wasn't sure enough to move the exchange on its own. */
function SuggestMove({ m }: { m: ChatMessage }) {
  const sug = m.suggest_move;
  const here = useStore((s) => topicOf(s.conversations.find((c) => c.id === m.conversation_id), s.projects, s.topics));
  const [busy, setBusy] = useState(false);
  if (!sug || sug.topic === here) return null;
  return (
    <button
      type="button"
      disabled={busy}
      onClick={() => {
        setBusy(true);
        void acceptSuggestedMove(m.id).finally(() => setBusy(false));
      }}
      className="inline-flex items-center gap-1 rounded-md border border-white/15 bg-white/[0.05] px-2 py-0.5 text-[11px] text-white/75 transition-colors hover:bg-white/10 hover:text-white disabled:opacity-40"
    >
      <ArrowRightLeft className="size-3" /> {/^move to /i.test(sug.label) ? sug.label : `Looks like ${sug.label} — Move there`}
    </button>
  );
}

/** Entrance per source: Claude slides in (with a shimmer sweep), local Qwen fades up softly, system types out. */
function enterFor(source: Source | null, full: boolean): { initial: TargetAndTransition | false; animate: TargetAndTransition; transition?: Transition } {
  switch (source) {
    case "claude":
      return {
        initial: { opacity: 0, x: full ? -18 : -6 },
        animate: { opacity: 1, x: 0 },
        transition: { type: "spring", stiffness: 260, damping: 28 },
      };
    case "local":
      return {
        initial: { opacity: 0, y: full ? 14 : 6, filter: full ? "blur(6px)" : "blur(0px)" },
        animate: { opacity: 1, y: 0, filter: "blur(0px)" },
        transition: { duration: full ? 0.6 : 0.35, ease: [0.22, 1, 0.36, 1] },
      };
    case "system":
      return { initial: { opacity: 0 }, animate: { opacity: 1 }, transition: { duration: 0.12 } };
    case null:
      return { initial: { opacity: 0, y: 6 }, animate: { opacity: 1, y: 0 } };
    default:
      return { initial: { opacity: 0, y: 8 }, animate: { opacity: 1, y: 0 }, transition: { duration: 0.35 } };
  }
}

/** One diagonal light sweep across a fresh Claude reply. */
function Shimmer() {
  return (
    <span aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden rounded-[inherit]">
      <span
        className="tos-anim absolute inset-y-0 left-0 w-1/2"
        style={{
          background: "linear-gradient(100deg, transparent 0%, rgb(232 149 111 / 0.10) 35%, rgb(255 255 255 / 0.16) 50%, rgb(232 149 111 / 0.10) 65%, transparent 100%)",
          animation: "tos-shimmer 1.1s cubic-bezier(.4,0,.2,1) 0.15s 1 both",
        }}
      />
    </span>
  );
}

/** Terminal-style type-out for short system replies: ≤ ~400ms total, then the real markdown. */
function TypeOut({ text, onDone }: { text: string; onDone: () => void }) {
  const [n, setN] = useState(0);
  const done = useRef(onDone);
  useEffect(() => {
    done.current = onDone;
  });
  useEffect(() => {
    const total = Math.min(400, 80 + text.length * 3);
    const start = performance.now();
    let raf = 0;
    const step = (t: number) => {
      const k = Math.min(1, (t - start) / total);
      setN(Math.ceil(k * text.length));
      if (k < 1) raf = requestAnimationFrame(step);
      else done.current();
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [text]);
  return (
    <div className="font-mono text-[12.5px] whitespace-pre-wrap text-white/75">
      {text.slice(0, n).replace(/\*\*|`/g, "")}
      <span className="ml-px inline-block h-[1.05em] w-[0.5em] translate-y-[2px] bg-[#a5b8ff]/80" style={{ animation: "tos-blink 0.8s steps(1) infinite" }} />
    </div>
  );
}

export function MessageItem({ message: m, prompt, compact }: { message: ChatMessage; prompt?: string; compact?: boolean }) {
  const shipProject = useShipProject(m.agent_id, m.route?.project);
  const checklistProject = useChecklistProject(m);
  const [used, setUsed] = useState(false);
  const fx = useEffects();
  const source: Source = sourceOf(m);
  const cardInfo = useMemo(() => detectCard(m), [m]);
  // only messages that just arrived get the source-specific entrance; history fades in quietly
  const [animateIn] = useState(() => m.role === "assistant" && isFresh(m.created_at));
  const [typed, setTyped] = useState(false);
  const typing = animateIn && fx.on && source === "system" && !cardInfo && !typed && m.content.length <= 600;
  const entrance = enterFor(animateIn && fx.on ? source : null, fx.full);
  if (m.role === "user") {
    return (
      <motion.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} className="flex justify-end">
        <div
          data-chat-bubble="user"
          data-msg-id={m.id}
          className={cn(
            "max-w-[85%] rounded-2xl rounded-br-md border border-white/[0.08] bg-white/[0.06] px-3.5 py-2 text-sm whitespace-pre-wrap text-white/90",
            "group-data-[themed]/chat:border-white/[0.12] group-data-[themed]/chat:bg-[#0d0f16]/80 group-data-[themed]/chat:backdrop-blur-md",
            m.id.startsWith("local_") && "opacity-70",
          )}
        >
          {m.content}
        </div>
      </motion.div>
    );
  }

  if (m.role === "system") {
    return (
      <div className="rounded-lg border border-[#f87171]/20 bg-[#f87171]/[0.06] px-3 py-2 font-mono text-xs text-[#fca5a5]">{m.content}</div>
    );
  }

  const card = cardInfo;
  return (
    <motion.div initial={entrance.initial} animate={entrance.animate} transition={entrance.transition} className="flex gap-3">
      <div
        className="mt-1.5 size-1.5 shrink-0 rounded-full group-data-[themed]/chat:mt-4"
        style={{ background: "var(--chat-accent, #7c9cff)", boxShadow: "0 0 8px var(--chat-accent, #7c9cff)" }}
      />
      <div className="min-w-0 flex-1">
        {card ? (
          <AgentCard message={m} info={card} compact={compact} />
        ) : (
          <div className="relative min-w-0 overflow-hidden group-data-[themed]/chat:rounded-2xl group-data-[themed]/chat:border group-data-[themed]/chat:border-white/[0.08] group-data-[themed]/chat:bg-[#0b0d14]/72 group-data-[themed]/chat:px-3.5 group-data-[themed]/chat:py-2.5 group-data-[themed]/chat:backdrop-blur-md">
            {animateIn && source === "claude" && fx.on && <Shimmer />}
            <div className={cn("min-w-0 text-sm leading-relaxed text-white/80", compact && "text-[13px]")}>
              {typing ? <TypeOut text={m.content} onDone={() => setTyped(true)} /> : <Markdown text={m.content} />}
            </div>
          </div>
        )}
        <div className={cn("mt-2 flex flex-wrap items-center gap-2", card && "mt-1.5")}>
          <SourceGlyph message={m} />
          <RouteChip message={m} />
          <SuggestMove m={m} />
          {m.agent_id && !card && (
            <Link
              href={`/agents/${m.agent_id}`}
              className="inline-flex items-center gap-1 rounded-md border border-[#4ade80]/25 bg-[#4ade80]/[0.07] px-2 py-0.5 text-[11px] text-[#86efac] transition-colors hover:bg-[#4ade80]/15"
            >
              View agent <ArrowRight className="size-3" />
            </Link>
          )}
          {checklistProject && !card && (
            <Link
              href={`/projects/${checklistProject}`}
              className="inline-flex items-center gap-1 rounded-md border border-[#a78bfa]/30 bg-[#a78bfa]/10 px-2 py-0.5 text-[11px] text-[#c4b5fd] transition-colors hover:bg-[#a78bfa]/20"
            >
              <ListChecks className="size-3" /> Open checklist <ArrowRight className="size-3" />
            </Link>
          )}
          {shipProject && !checklistProject && !card && (
            <Link
              href={`/projects/${shipProject}`}
              className="inline-flex items-center gap-1 rounded-md border border-[#a78bfa]/25 bg-[#a78bfa]/[0.07] px-2 py-0.5 text-[11px] text-[#c4b5fd] transition-colors hover:bg-[#a78bfa]/15"
            >
              Ship status <ArrowRight className="size-3" />
            </Link>
          )}
          {m.suggested_command && (
            <button
              type="button"
              disabled={used}
              onClick={() => {
                setUsed(true);
                void sendChat(m.suggested_command!);
              }}
              className="inline-flex items-center gap-1 rounded-md border border-[#7c9cff]/30 bg-[#7c9cff]/10 px-2 py-0.5 text-[11px] text-[#b4c6ff] transition-colors hover:bg-[#7c9cff]/20 disabled:opacity-40"
            >
              <Play className="size-3" /> {used ? "Started" : (m.suggested_label ?? "Run")}
            </button>
          )}
          {m.handoff_url && (
            <button
              type="button"
              onClick={() => handoff(m.handoff_url!, prompt ?? "")}
              className="inline-flex items-center gap-1 rounded-md border border-white/15 bg-white/[0.05] px-2 py-0.5 text-[11px] text-white/80 transition-colors hover:bg-white/10"
            >
              Open in ChatGPT <ExternalLink className="size-3" />
            </button>
          )}
        </div>
      </div>
    </motion.div>
  );
}
