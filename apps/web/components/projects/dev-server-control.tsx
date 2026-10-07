"use client";

// Dev server status + controls (project page and Settings): Running · managed/external · uptime, Starting…,
// Stopped, Crashed (+ log tail), with Open (via /launch), Start, Restart and Stop.

import { useState } from "react";
import { ExternalLink, Loader2 } from "lucide-react";
import { devServerAction, openUrl } from "@/lib/actions";
import { notifyError } from "@/lib/notify";
import { hostOf } from "@/lib/ship";
import { useStore } from "@/lib/store";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Dot } from "@/components/common/status";
import type { DevServerStatus } from "@/lib/types";

type Action = "start" | "stop" | "restart";

export function devState(s: DevServerStatus | undefined): "running" | "starting" | "stopped" | "crashed" {
  if (!s) return "stopped";
  if (s.state) return s.state;
  return s.running ? "running" : "stopped";
}

function uptime(sec: number): string {
  if (sec < 60) return `${Math.max(0, Math.floor(sec))}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m`;
  if (sec < 86400) return `${Math.floor(sec / 3600)}h ${Math.floor((sec % 3600) / 60)}m`;
  return `${Math.floor(sec / 86400)}d ${Math.floor((sec % 86400) / 3600)}h`;
}

const COLOR = { running: "#4ade80", starting: "#facc15", stopped: "#52525b", crashed: "#f87171" } as const;

export function DevServerControl({ projectId, className }: { projectId: string; className?: string }) {
  const status = useStore((s) => s.devServers[projectId]);
  const [busy, setBusy] = useState<Action | null>(null);
  const [showLog, setShowLog] = useState(false);
  const now = useNow();
  const state = devState(status);
  const managed = !!status?.managed;
  const up = status?.started_at && now ? now / 1000 - status.started_at : (status?.uptime_s ?? null);

  const run = async (a: Action) => {
    setBusy(a);
    try {
      await devServerAction(projectId, a);
    } catch (err) {
      notifyError(`Couldn't ${a} the dev server`, err);
    } finally {
      setBusy(null);
    }
  };

  const label =
    state === "running"
      ? `Running · ${managed ? "managed" : "external"}${managed && up != null ? ` · up ${uptime(up)}` : ""}`
      : state === "starting"
        ? "Starting…"
        : state === "crashed"
          ? "Crashed"
          : "Stopped";

  return (
    <div className={cn("rounded-lg border border-white/[0.06] bg-black/20", className)}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 py-1 pr-1 pl-2.5">
        <Dot color={COLOR[state]} className="size-1.5 [&>span]:size-1.5" />
        <span className="font-mono text-[11px] text-white/55">
          dev server <span className="text-white/75">{status?.url ? hostOf(status.url) : ""}</span>{" "}
          <span style={{ color: state === "crashed" ? "#fca5a5" : undefined }} className={state === "crashed" ? "" : "text-white/40"}>
            {label}
          </span>
          {state === "running" && status?.pid ? <span className="text-white/25"> · pid {status.pid}</span> : null}
        </span>
        <span className="ml-auto flex items-center">
          {status?.url && (
            <Button size="xs" variant="ghost" className="text-[#86efac]" onClick={() => openUrl(status.url, projectId)} title={`Open ${status.url} (starts it if needed)`}>
              <ExternalLink /> Open
            </Button>
          )}
          {state === "stopped" || state === "crashed" ? (
            <Button size="xs" variant="ghost" disabled={!!busy} onClick={() => void run("start")}>
              {busy === "start" && <Loader2 className="animate-spin" />} Start
            </Button>
          ) : (
            <>
              <Button
                size="xs"
                variant="ghost"
                disabled={!!busy || !managed}
                title={!managed ? "Started outside TanayOS — restart it where it runs" : undefined}
                onClick={() => void run("restart")}
              >
                {busy === "restart" && <Loader2 className="animate-spin" />} Restart
              </Button>
              <Button
                size="xs"
                variant="ghost"
                disabled={!!busy || !managed}
                title={!managed ? "Started outside TanayOS — stop it where it runs" : undefined}
                onClick={() => void run("stop")}
              >
                {busy === "stop" && <Loader2 className="animate-spin" />} Stop
              </Button>
            </>
          )}
        </span>
      </div>
      {state === "crashed" && (
        <div className="border-t border-white/[0.05] px-2.5 py-1.5">
          <button type="button" onClick={() => setShowLog((v) => !v)} className="text-[11px] text-[#fca5a5]/80 hover:text-[#fca5a5]">
            {status?.crashed?.detail || "The dev server exited"} · {showLog ? "hide log" : "show log"}
          </button>
          {showLog && (
            <pre className="mt-1.5 max-h-48 overflow-auto rounded-md bg-black/40 p-2 font-mono text-[10.5px] leading-relaxed whitespace-pre-wrap text-white/60">
              {status?.log_tail || "(empty log)"}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
