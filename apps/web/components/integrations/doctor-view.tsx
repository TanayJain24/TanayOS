"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, Copy, Loader2, RefreshCw, Wrench } from "lucide-react";
import { toast } from "sonner";
import { Empty, Page, PageHeader, Section } from "@/components/common/page";
import { relTime } from "@/lib/format";
import { useStore } from "@/lib/store";
import { useNow } from "@/lib/use-now";
import {
  STATUS_COLOR,
  STATUS_LABEL,
  fetchChecks,
  fetchModels,
  postFix,
  type CheckStatus,
  type DoctorCheck,
  type DoctorRun,
  type ProviderHealth,
} from "./doctor/api";
import { mockFix, mockModels, mockRun } from "./doctor/mock";
import { fallbackHeadline } from "./doctor/use-doctor-status";

const RANK: Record<CheckStatus, number> = { fail: 0, warn: 1, ok: 2 };

function StatusDot({ status }: { status: CheckStatus }) {
  const c = STATUS_COLOR[status];
  return <span className="mt-1.5 size-2 shrink-0 rounded-full" style={{ background: c, boxShadow: `0 0 8px ${c}88` }} aria-label={STATUS_LABEL[status]} />;
}

function CopyCommand({ command }: { command: string }) {
  const [done, setDone] = useState(false);
  return (
    <div className="mt-2 flex min-w-0 items-center gap-2 rounded-md border border-white/[0.06] bg-black/30 px-2 py-1">
      <code className="min-w-0 flex-1 truncate font-mono text-[11px] text-white/70" title={command}>{command}</code>
      <button
        type="button"
        aria-label="Copy command"
        onClick={() => {
          void navigator.clipboard?.writeText(command).then(() => {
            setDone(true);
            setTimeout(() => setDone(false), 1500);
          });
        }}
        className="shrink-0 rounded p-1 text-white/40 transition-colors hover:bg-white/[0.06] hover:text-white"
      >
        {done ? <Check className="size-3" /> : <Copy className="size-3" />}
      </button>
    </div>
  );
}

function CheckRow({ c, fixing, onFix }: { c: DoctorCheck; fixing: boolean; onFix: (c: DoctorCheck) => void }) {
  const showCommand = c.fix?.command && (c.status !== "ok" || !c.fix.action);
  return (
    <li className="flex gap-3 py-3 first:pt-0 last:pb-0" data-check={c.id} data-status={c.status}>
      <StatusDot status={c.status} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="text-[13.5px] text-white/90">{c.name}</span>
          {c.critical && <span className="rounded border border-white/10 px-1 font-mono text-[9px] tracking-wider text-white/35 uppercase">critical</span>}
          {c.source !== "core" && <span className="font-mono text-[10px] text-white/30">{c.source}</span>}
        </div>
        <p className="mt-0.5 text-[12.5px] leading-relaxed break-words text-white/50">{c.detail}</p>
        {c.fix && showCommand && c.status !== "ok" && <CopyCommand command={c.fix.command!} />}
      </div>
      {c.fix?.action && (
        <button
          type="button"
          disabled={fixing}
          onClick={() => onFix(c)}
          className="h-7 shrink-0 self-start rounded-lg border px-2.5 text-[12px] transition-colors disabled:opacity-60"
          style={
            c.status === "ok"
              ? { borderColor: "rgba(255,255,255,0.08)", color: "rgba(255,255,255,0.55)" }
              : { borderColor: `${STATUS_COLOR[c.status]}44`, color: STATUS_COLOR[c.status], background: `${STATUS_COLOR[c.status]}0d` }
          }
        >
          <span className="flex items-center gap-1.5">
            {fixing ? <Loader2 className="size-3 animate-spin" /> : <Wrench className="size-3" />}
            {c.fix.label}
          </span>
        </button>
      )}
    </li>
  );
}

function SummaryPills({ run }: { run: DoctorRun }) {
  return (
    <div className="flex flex-wrap gap-2">
      {(["fail", "warn", "ok"] as CheckStatus[]).map((s) => (
        <span
          key={s}
          className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-[11px]"
          style={{ borderColor: `${STATUS_COLOR[s]}33`, color: STATUS_COLOR[s], background: `${STATUS_COLOR[s]}0d` }}
        >
          <span className="tabular-nums">{run.summary[s] ?? 0}</span> {s === "ok" ? "ok" : s === "warn" ? "warnings" : "failing"}
        </span>
      ))}
    </div>
  );
}

const GEMINI_STATUS: Record<string, CheckStatus> = { ok: "ok", overloaded: "warn", quota: "warn", timeout: "warn", retired: "fail", error: "fail", unreachable: "warn" };
const OLLAMA_STATUS: Record<string, CheckStatus> = { up: "ok", slow: "warn", down: "fail", error: "fail" };

function ModelsCard({ h, now }: { h: ProviderHealth | null; now: number }) {
  if (!h) return null;
  const gemini = Object.values(h.gemini ?? {});
  const configured = h.configured?.gemini ?? [];
  const names = Array.from(new Set([...configured, ...gemini.map((g) => g.model)]));
  const o = h.ollama ?? { status: "unknown" };
  return (
    <Section title="Model health" right={<span className="font-mono text-[10px] text-white/30">from real answers + checks</span>}>
      {h.falling_back && h.fallback && (
        <div className="mb-3 rounded-lg border border-[#facc15]/20 bg-[#facc15]/[0.05] px-3 py-2">
          <div className="text-[13px] text-[#fde68a]">{fallbackHeadline(h.fallback)}</div>
          <div className="mt-0.5 font-mono text-[11px] text-white/45">{h.fallback.note} · {relTime(h.fallback.at, now)}</div>
        </div>
      )}
      <ul className="space-y-1.5 font-mono text-[11.5px]">
        {names.map((n, i) => {
          const g = h.gemini?.[n];
          const st = g ? (GEMINI_STATUS[g.status] ?? "warn") : null;
          return (
            <li key={n} className="flex items-center gap-2">
              <span className="size-1.5 shrink-0 rounded-full" style={{ background: st ? STATUS_COLOR[st] : "#52525b" }} />
              <span className="text-white/75">{n}</span>
              {i === 0 && <span className="text-[9.5px] text-white/30">preferred</span>}
              <span className="ml-auto text-white/40">
                {g ? `${g.status}${g.http_status && g.http_status >= 400 ? ` ${g.http_status}` : ""}${g.latency_ms != null ? ` · ${g.latency_ms} ms` : ""} · ${relTime(g.at, now)}` : "not used yet"}
              </span>
            </li>
          );
        })}
        <li className="flex items-center gap-2 border-t border-white/[0.05] pt-1.5">
          <span className="size-1.5 shrink-0 rounded-full" style={{ background: OLLAMA_STATUS[o.status] ? STATUS_COLOR[OLLAMA_STATUS[o.status]] : "#52525b" }} />
          <span className="text-white/75">local {o.model ?? h.configured?.local ?? "model"}</span>
          <span className="ml-auto text-white/40">
            {o.status}
            {o.latency_ms != null ? ` · last answer ${(o.latency_ms / 1000).toFixed(1)} s` : ""}
            {o.at ? ` · ${relTime(o.at, now)}` : ""}
          </span>
        </li>
      </ul>
      {h.recent_fallbacks?.length > 0 && (
        <div className="mt-4">
          <div className="label mb-2">Recent fallbacks</div>
          <ul className="space-y-1.5">
            {h.recent_fallbacks.slice(0, 5).map((f) => (
              <li key={f.id} className="text-[11.5px] leading-snug text-white/50">
                <span className="font-mono text-white/30">{relTime(f.at, now)}</span> {f.note}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Section>
  );
}

export function DoctorView() {
  const mode = useStore((s) => s.mode);
  const now = useNow();
  const [run, setRun] = useState<DoctorRun | null>(null);
  const [models, setModels] = useState<ProviderHealth | null>(null);
  const [loading, setLoading] = useState<"fast" | "full" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fixing, setFixing] = useState<string | null>(null);
  const isMock = mode === "mock";

  const load = useCallback(
    async (fast: boolean) => {
      setLoading(fast ? "fast" : "full");
      setError(null);
      try {
        if (isMock) {
          await new Promise((r) => setTimeout(r, fast ? 300 : 900));
          setRun(mockRun(fast));
          setModels(mockModels());
        } else {
          const [r, m] = await Promise.all([fetchChecks(fast), fetchModels().catch(() => null)]);
          setRun(r);
          setModels(m);
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setLoading(null);
      }
    },
    [isMock],
  );

  useEffect(() => {
    if (mode !== "live" && mode !== "mock") return;
    const t = setTimeout(() => void load(true), 0);
    return () => clearTimeout(t);
  }, [mode, load]);

  const onFix = useCallback(
    async (c: DoctorCheck) => {
      setFixing(c.id);
      try {
        const res = isMock ? await mockFix(c.id) : await postFix(c.id);
        (res.ok ? toast.success : toast.error)(c.fix?.label ?? "Fix", { description: res.message });
        await load(true);
      } catch (e) {
        toast.error(`${c.fix?.label ?? "Fix"} failed`, { description: e instanceof Error ? e.message : String(e) });
      } finally {
        setFixing(null);
      }
    },
    [isMock, load],
  );

  const groups = run ? Array.from(new Set([...(run.groups ?? []), ...run.checks.map((c) => c.group)])) : [];

  return (
    <Page>
      <PageHeader
        eyebrow="doctor"
        title="Doctor"
        description="Self-check: is everything TanayOS needs working?"
        actions={
          <>
            {run && (
              <span className="font-mono text-[11px] text-white/35">
                {run.fast ? "quick check" : "full check"} · {relTime(run.ran_at, now)} · {(run.duration_ms / 1000).toFixed(1)} s
              </span>
            )}
            <button
              type="button"
              onClick={() => void load(true)}
              disabled={!!loading}
              className="flex h-8 items-center gap-1.5 rounded-lg border border-white/10 px-3 text-[12.5px] text-white/75 transition-colors hover:border-white/20 hover:text-white disabled:opacity-60"
            >
              <RefreshCw className={`size-3.5 ${loading === "fast" ? "animate-spin" : ""}`} /> Run again
            </button>
            <button
              type="button"
              onClick={() => void load(false)}
              disabled={!!loading}
              title="Also tests Gemini live, times the local model and asks Docker (slower)"
              className="flex h-8 items-center gap-1.5 rounded-lg border border-[#7c9cff]/30 bg-[#7c9cff]/[0.07] px-3 text-[12.5px] text-[#a5b8ff] transition-colors hover:border-[#7c9cff]/50 disabled:opacity-60"
            >
              {loading === "full" ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />} Full check
            </button>
          </>
        }
      />

      {error && (
        <div className="mb-4 rounded-lg border border-[#f87171]/25 bg-[#f87171]/[0.06] px-3 py-2 text-[13px] text-[#fca5a5]">
          Couldn&apos;t run the checks: {error}
        </div>
      )}
      {mode !== "live" && mode !== "mock" && !run && <Empty>The TanayOS API is offline — start it, then run the doctor.</Empty>}
      {!run && !error && (mode === "live" || mode === "mock") && (
        <div className="flex items-center gap-2 text-sm text-white/40">
          <Loader2 className="size-4 animate-spin" /> Running checks…
        </div>
      )}

      {run && (
        <div className="space-y-4">
          <SummaryPills run={run} />
          <div className="grid gap-4 lg:grid-cols-5">
            <div className="space-y-4 lg:col-span-3">
              {groups.map((g) => {
                const items = run.checks.filter((c) => c.group === g).sort((a, b) => RANK[a.status] - RANK[b.status]);
                if (!items.length) return null;
                const worst = items[0].status;
                return (
                  <Section
                    key={g}
                    title={g}
                    right={<span className="font-mono text-[10px]" style={{ color: STATUS_COLOR[worst] }}>{items.filter((c) => c.status === "ok").length}/{items.length} ok</span>}
                  >
                    <ul className="divide-y divide-white/[0.05]">
                      {items.map((c) => (
                        <CheckRow key={c.id} c={c} fixing={fixing === c.id} onFix={onFix} />
                      ))}
                    </ul>
                  </Section>
                );
              })}
            </div>
            <div className="space-y-4 lg:col-span-2">
              <ModelsCard h={models} now={now} />
              <Section title="How this works">
                <p className="text-[12.5px] leading-relaxed text-white/45">
                  Quick checks run every 5 minutes in the background; you get a macOS notification only when the API,
                  Ollama or the Claude CLI newly fails. <span className="text-white/65">Full check</span> also sends one tiny
                  Gemini request (cached 10 min), times the local model and asks Docker directly. Fix buttons only do safe
                  things (start an app, pull a model, back up, restart a crashed dev server); anything else shows the command
                  to run yourself.
                </p>
              </Section>
            </div>
          </div>
        </div>
      )}
    </Page>
  );
}
