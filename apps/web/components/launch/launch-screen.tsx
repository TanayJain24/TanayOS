"use client";

// /launch?project=<id>[&url=<full url>|&path=</x>] — make the site come up, then go there.
// POST /dev-server/ensure starts it if it's down; GET /dev-server/status is polled every second until the target
// URL answers (< 500). Then location.replace(target) so Back returns to TanayOS, not to this screen.

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Loader2, RotateCw, ExternalLink } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { knownOrigins, validateLaunchTarget } from "@/lib/launch";
import { useStore } from "@/lib/store";
import type { DevServerProbe } from "@/lib/types";

type Phase = "starting" | "ready" | "failed" | "invalid" | "offline";

const POLL_MS = 1000;
const MOCK_COMPILE_MS = 4000;

interface Props {
  project: string | null;
  url: string | null;
  path: string | null;
}

export function LaunchScreen({ project, url, path }: Props) {
  const mode = useStore((s) => s.mode);
  const name = useStore((s) => s.projects.find((p) => p.id === project)?.name) ?? project ?? "site";
  const [phase, setPhase] = useState<Phase>(project ? "starting" : "invalid");
  const [detail, setDetail] = useState<string>(project ? "Checking the dev server…" : "Missing ?project=");
  const [logTail, setLogTail] = useState<string>("");
  const [target, setTarget] = useState<string | null>(null);
  const [startedAt, setStartedAt] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());
  const [attempt, setAttempt] = useState(0);
  const done = useRef(false);

  const go = useCallback((to: string) => {
    if (done.current) return;
    done.current = true;
    window.location.replace(to);
  }, []);

  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    // offline: the connection manager keeps probing; when it's back `mode` flips to live and this re-runs
    if (!project || mode === "connecting" || mode === "offline") return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    done.current = false;
    const target0 = { path, url };

    const apply = (p: DevServerProbe): boolean => {
      if (cancelled) return true;
      if (p.url) setTarget(p.url);
      setDetail(p.detail || "");
      if (p.state === "ready" && p.url) {
        setPhase("ready");
        go(p.url);
        return true;
      }
      if (p.state === "failed") {
        setPhase("failed");
        setLogTail(p.log_tail || "");
        return true;
      }
      setPhase("starting");
      return false;
    };

    const runMock = () => {
      // explicit demo mode only (?mock=1 / NEXT_PUBLIC_TANAYOS_MOCK=1): validate against the mock store's origins, pretend Next compiles for a few seconds
      const allowed = knownOrigins(project);
      const base = [...allowed].find((o) => o.includes("//localhost:")) ?? "http://localhost:3000";
      const dest = url ? validateLaunchTarget(url, allowed) : new URL(path || "/", base).toString();
      if (!dest || (path && new URL(dest).origin !== new URL(base).origin)) {
        setPhase("invalid");
        setDetail("That link isn't this project's local or staging site.");
        return;
      }
      setTarget(dest);
      setDetail("compiling (mock)");
      timer = setTimeout(() => apply({ project_id: project, state: "ready", url: dest, detail: "ready (mock)" }), MOCK_COMPILE_MS);
    };

    const poll = async (first: boolean) => {
      try {
        let p = first ? await api.devServerEnsure(project, target0) : await api.devServerProbe(project, target0);
        if (!first && p.state === "stopped") p = await api.devServerEnsure(project, target0); // died meanwhile
        if (apply(p)) return;
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && (err.status === 400 || err.status === 404)) {
          setPhase("invalid");
          setDetail(err.message);
          return;
        }
        if (useStore.getState().mode === "mock") {
          runMock();
          return;
        }
        setPhase("offline");
        setDetail("");
        timer = setTimeout(() => void poll(true), 1500);
        return;
      }
      timer = setTimeout(() => void poll(false), POLL_MS);
    };

    if (mode === "mock") runMock();
    else void poll(true);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [project, url, path, mode, attempt, go]);

  const retry = () => {
    setPhase("starting");
    setLogTail("");
    setDetail("Restarting…");
    setStartedAt(Date.now());
    setAttempt((a) => a + 1);
  };

  const secs = Math.max(0, Math.round((now - startedAt) / 1000));
  // backend unreachable (or still being probed): wait, never fake it
  const waiting = !!project && (mode === "offline" || mode === "connecting" || phase === "offline") && phase !== "invalid";
  const fallbackTarget = target; // only ever a URL the server (or the mock validator) accepted

  return (
    <div className="fixed inset-0 z-[200] flex items-center justify-center bg-[#07080b] px-4 text-white">
      <div className="w-full max-w-md">
        {waiting ? (
          <div className="flex flex-col items-center text-center">
            <Loader2 className="size-6 animate-spin text-[#93c5fd]" />
            <h1 className="mt-4 text-[17px] font-medium">{mode === "connecting" ? "Connecting to TanayOS…" : "Waiting for TanayOS backend…"}</h1>
            {mode !== "connecting" && (
              <p className="mt-1.5 text-[13px] text-white/55" aria-live="polite">
                Start it with <code className="font-mono text-white/70">scripts/dev.sh</code> — {name} opens as soon as it&apos;s back.
              </p>
            )}
          </div>
        ) : phase === "starting" || phase === "ready" ? (
          <div className="flex flex-col items-center text-center">
            <Loader2 className="size-6 animate-spin text-[#86efac]" />
            <h1 className="mt-4 text-[17px] font-medium">
              {phase === "ready" ? `Opening ${name}…` : `Starting ${name}…`}
            </h1>
            <p className="mt-1.5 text-[13px] text-white/55" aria-live="polite">
              {`${detail && detail !== "ready" ? detail : "compiling"} (${secs}s)`}
            </p>
            {fallbackTarget && <p className="mt-3 truncate font-mono text-[11.5px] text-white/30">{fallbackTarget}</p>}
            {secs >= 15 && phase !== "ready" && fallbackTarget && (
              <button onClick={() => go(fallbackTarget)} className="mt-5 text-[12px] text-white/45 underline-offset-2 hover:text-white/70 hover:underline">
                Open anyway
              </button>
            )}
          </div>
        ) : (
          <div className="rounded-xl border border-white/10 bg-white/[0.03] p-4">
            <div className="flex items-center gap-2 text-[15px] font-medium">
              <AlertTriangle className="size-4 text-[#fbbf24]" />
              {phase === "invalid" ? "Can't open that link" : `${name} didn't come up`}
            </div>
            <p className="mt-1.5 text-[12.5px] text-white/60">{detail}</p>
            {logTail && (
              <pre className="mt-3 max-h-64 overflow-auto rounded-lg border border-white/[0.06] bg-black/50 p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-white/70">
                {logTail}
              </pre>
            )}
            {phase === "failed" && (
              <div className="mt-3 flex gap-2">
                <button onClick={retry} className="inline-flex items-center gap-1.5 rounded-md bg-[#4ade80] px-3 py-1.5 text-[12.5px] font-medium text-black hover:bg-[#4ade80]/85">
                  <RotateCw className="size-3.5" /> Retry
                </button>
                {fallbackTarget && (
                  <button onClick={() => go(fallbackTarget)} className="inline-flex items-center gap-1.5 rounded-md border border-white/15 px-3 py-1.5 text-[12.5px] text-white/80 hover:bg-white/5">
                    <ExternalLink className="size-3.5" /> Open anyway
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
