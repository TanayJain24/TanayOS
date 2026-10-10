"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import { ArrowLeft, CornerDownLeft, FileDiff, Loader2, RotateCcw, Square, X } from "lucide-react";
import { fetchDiff, loadAgentOutput, restartAgent, sendAgentInput, stopAgent } from "@/lib/actions";
import { duration } from "@/lib/format";
import { notifyError } from "@/lib/notify";
import { isAgentActive, useStore } from "@/lib/store";
import { useNow } from "@/lib/use-now";
import { Button } from "@/components/ui/button";
import { AgentStatusPill } from "@/components/common/status";
import { Page } from "@/components/common/page";
import { AgentTerminal } from "./terminal";
import { DiffView } from "./diff-view";
import { ShipPanel } from "@/components/projects/ship-panel";
import { hasProgress } from "@/lib/progress";
import { AgentProgressView } from "./agent-progress";
import { AgentOrb } from "@/components/effects/agent-orb";
import { monogram } from "@/components/home/project-node";

export function AgentDetail({ id }: { id: string }) {
  const agent = useStore((s) => s.agents.find((a) => a.id === id));
  const project = useStore((s) => s.projects.find((p) => p.id === agent?.project_id));
  const mode = useStore((s) => s.mode);
  const now = useNow();
  const [busy, setBusy] = useState<null | "stop" | "restart">(null);
  const [diff, setDiff] = useState<{ open: boolean; loading: boolean; text: string }>({ open: false, loading: false, text: "" });

  useEffect(() => {
    if (mode === "live") void loadAgentOutput(id);
  }, [id, mode]);

  if (!agent) {
    return (
      <Page>
        <BackLink />
        <div className="mt-16 text-center text-sm text-white/40">
          {mode === "connecting" ? (
            "Loading…"
          ) : (
            <>
              Agent <span className="font-mono">{id}</span> not found.
            </>
          )}
        </div>
      </Page>
    );
  }

  const active = isAgentActive(agent);
  const end = agent.finished_at ? new Date(agent.finished_at).getTime() : now;

  const run = async (kind: "stop" | "restart") => {
    setBusy(kind);
    try {
      if (kind === "stop") await stopAgent(id);
      else await restartAgent(id);
    } catch (err) {
      notifyError(`Couldn't ${kind} agent`, err);
    } finally {
      setBusy(null);
    }
  };

  const toggleDiff = async () => {
    if (diff.open) return setDiff((d) => ({ ...d, open: false }));
    setDiff({ open: true, loading: true, text: "" });
    try {
      setDiff({ open: true, loading: false, text: await fetchDiff(id) });
    } catch (err) {
      setDiff({ open: true, loading: false, text: "" });
      notifyError("Couldn't load diff", err);
    }
  };

  return (
    <Page className="max-w-7xl">
      <BackLink />
      <header className="mt-4 mb-5 flex flex-wrap items-start justify-between gap-4">
        <div className="flex min-w-0 items-start gap-5">
          <AgentOrb agent={agent} color={project?.color ?? "#7c9cff"} label={project ? monogram(project.name) : "AI"} className="mt-1.5 ml-1.5" />
          <div className="min-w-0">
            <div className="mb-2 flex items-center gap-2">
              <AgentStatusPill status={agent.status} />
              {project && (
                <Link href={`/projects/${project.id}`} className="flex items-center gap-1.5 text-xs text-white/50 hover:text-white/80">
                  <span className="size-1.5 rounded-full" style={{ background: project.color ?? "#c9c9d6" }} />
                  {project.name}
                </Link>
              )}
            </div>
            <h1 className="max-w-3xl text-lg leading-snug text-white">{agent.task || "(no task)"}</h1>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-white/35">
              <span>{agent.id}</span>
              <span>{agent.type}</span>
              {agent.model && <span>{agent.model}</span>}
              {agent.git_branch && <span>⎇ {agent.git_branch}</span>}
              {agent.process_id && <span>pid {agent.process_id}</span>}
              <span className="tabular-nums">{duration(agent.started_at, active ? now : end)}</span>
              {agent.exit_code !== null && <span>exit {agent.exit_code}</span>}
            </div>
          </div>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={() => void toggleDiff()}>
            <FileDiff /> {diff.open ? "Hide diff" : "View diff"}
          </Button>
          <Button variant="outline" size="sm" onClick={() => void run("restart")} disabled={!!busy}>
            {busy === "restart" ? <Loader2 className="animate-spin" /> : <RotateCcw />} Restart
          </Button>
          <Button variant="destructive" size="sm" onClick={() => void run("stop")} disabled={!active || !!busy}>
            {busy === "stop" ? <Loader2 className="animate-spin" /> : <Square />} Stop
          </Button>
        </div>
      </header>

      {agent.project_id && <ShipPanel projectId={agent.project_id} compact className="mb-4" />}

      {agent.summary && !active && (
        <div className="mb-4 rounded-lg border border-white/[0.07] bg-white/[0.02] px-3 py-2 text-sm text-white/65">{agent.summary}</div>
      )}

      {hasProgress(agent.progress) && (
        <AgentProgressView progress={agent.progress} variant="full" color={project?.color ?? "#7c9cff"} active={active} className="mb-4" />
      )}

      <div className={diff.open ? "grid gap-4 lg:grid-cols-2" : "grid gap-4"}>
        <div className="panel flex h-[58vh] min-h-[340px] flex-col overflow-hidden">
          <div className="flex items-center gap-2 border-b border-white/[0.06] px-3 py-2">
            <span className="flex gap-1.5">
              <span className="size-2.5 rounded-full bg-white/10" />
              <span className="size-2.5 rounded-full bg-white/10" />
              <span className="size-2.5 rounded-full bg-white/10" />
            </span>
            <span className="ml-2 truncate font-mono text-[11px] text-white/35">{agent.working_directory}</span>
            {active && <span className="ml-auto font-mono text-[10px] text-[#4ade80]">● live</span>}
          </div>
          <div className="min-h-0 flex-1 bg-black/30 p-3">
            <AgentTerminal agentId={id} />
          </div>
          <InputBar agentId={id} disabled={!active} />
        </div>

        <AnimatePresence>
          {diff.open && (
            <motion.div
              initial={{ opacity: 0, x: 12 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: 12 }}
              className="panel flex h-[58vh] min-h-[340px] flex-col overflow-hidden"
            >
              <div className="flex items-center justify-between border-b border-white/[0.06] px-3 py-2">
                <span className="label">diff</span>
                <button
                  type="button"
                  onClick={() => setDiff((d) => ({ ...d, open: false }))}
                  className="text-white/40 hover:text-white"
                  aria-label="Close diff"
                >
                  <X className="size-4" />
                </button>
              </div>
              <div className="min-h-0 flex-1 overflow-auto p-3">
                {diff.loading ? <div className="py-10 text-center font-mono text-xs text-white/35">loading diff…</div> : <DiffView diff={diff.text} />}
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </Page>
  );
}

function BackLink() {
  return (
    <Link href="/agents" className="inline-flex items-center gap-1.5 text-xs text-white/40 transition-colors hover:text-white/80">
      <ArrowLeft className="size-3.5" /> Agents
    </Link>
  );
}

function InputBar({ agentId, disabled }: { agentId: string; disabled: boolean }) {
  const [text, setText] = useState("");
  const send = async () => {
    if (!text) return;
    const value = text;
    setText("");
    try {
      await sendAgentInput(agentId, value + "\r");
    } catch (err) {
      setText(value);
      notifyError("Couldn't send input", err);
    }
  };
  return (
    <form
      className="flex items-center gap-2 border-t border-white/[0.06] px-3 py-2"
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
    >
      <span className="font-mono text-xs text-[#7c9cff]">›</span>
      <input
        value={text}
        onChange={(e) => setText(e.target.value)}
        disabled={disabled}
        placeholder={disabled ? "agent is not running" : "send input to the agent…"}
        className="flex-1 bg-transparent font-mono text-xs text-white/85 outline-none placeholder:text-white/25 disabled:opacity-50"
      />
      <Button type="submit" variant="ghost" size="xs" disabled={disabled || !text}>
        <CornerDownLeft /> Send
      </Button>
    </form>
  );
}
