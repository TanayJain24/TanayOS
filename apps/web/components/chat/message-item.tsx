"use client";

import Link from "next/link";
import { motion } from "framer-motion";
import { ArrowRight, ArrowRightLeft, ExternalLink, ListChecks, Play } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import type { ChatMessage } from "@/lib/types";
import { acceptSuggestedMove, sendChat } from "@/lib/actions";
import { topicOf } from "@/lib/topics";
import { hasShipWorkflow } from "@/lib/ship";
import { useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Markdown } from "./markdown";
import { RouteChip } from "./route-chip";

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
      <ArrowRightLeft className="size-3" /> Looks like {sug.label} — Move there
    </button>
  );
}

export function MessageItem({ message: m, prompt, compact }: { message: ChatMessage; prompt?: string; compact?: boolean }) {
  const shipProject = useShipProject(m.agent_id, m.route?.project);
  const checklistProject = useChecklistProject(m);
  const [used, setUsed] = useState(false);
  if (m.role === "user") {
    return (
      <motion.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} className="flex justify-end">
        <div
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

  return (
    <motion.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} className="flex gap-3">
      <div
        className="mt-1.5 size-1.5 shrink-0 rounded-full group-data-[themed]/chat:mt-4"
        style={{ background: "var(--chat-accent, #7c9cff)", boxShadow: "0 0 8px var(--chat-accent, #7c9cff)" }}
      />
      <div className="min-w-0 flex-1 group-data-[themed]/chat:rounded-2xl group-data-[themed]/chat:border group-data-[themed]/chat:border-white/[0.08] group-data-[themed]/chat:bg-[#0b0d14]/72 group-data-[themed]/chat:px-3.5 group-data-[themed]/chat:py-2.5 group-data-[themed]/chat:backdrop-blur-md">
        <div className={cn("min-w-0 text-sm leading-relaxed text-white/80", compact && "text-[13px]")}>
          <Markdown text={m.content} />
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <RouteChip message={m} />
          <SuggestMove m={m} />
          {m.agent_id && (
            <Link
              href={`/agents/${m.agent_id}`}
              className="inline-flex items-center gap-1 rounded-md border border-[#4ade80]/25 bg-[#4ade80]/[0.07] px-2 py-0.5 text-[11px] text-[#86efac] transition-colors hover:bg-[#4ade80]/15"
            >
              View agent <ArrowRight className="size-3" />
            </Link>
          )}
          {checklistProject && (
            <Link
              href={`/projects/${checklistProject}`}
              className="inline-flex items-center gap-1 rounded-md border border-[#a78bfa]/30 bg-[#a78bfa]/10 px-2 py-0.5 text-[11px] text-[#c4b5fd] transition-colors hover:bg-[#a78bfa]/20"
            >
              <ListChecks className="size-3" /> Open checklist <ArrowRight className="size-3" />
            </Link>
          )}
          {shipProject && !checklistProject && (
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
