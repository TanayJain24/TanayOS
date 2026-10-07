"use client";

import { useEffect } from "react";
import { motion } from "framer-motion";
import { HardDrive, Sparkles } from "lucide-react";
import { refreshModels } from "@/lib/actions";
import { LEVEL_STYLE, bytes, compact, levelFor, relTime } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { ModelInfo } from "@/lib/types";
import { useNow } from "@/lib/use-now";
import { Empty, Page, PageHeader, Section } from "@/components/common/page";
import { UsageBar } from "@/components/common/usage-bar";

export function ModelsView() {
  const models = useStore((s) => s.models);
  const usage = useStore((s) => s.usage);
  const projects = useStore((s) => s.projects);
  const mode = useStore((s) => s.mode);
  const now = useNow();

  useEffect(() => {
    if (mode !== "live") return;
    void refreshModels();
    const t = setInterval(() => void refreshModels(), 30_000);
    return () => clearInterval(t);
  }, [mode]);

  const local = models.filter((m) => m.provider === "ollama" || m.size_bytes != null);
  const gemini = models.filter((m) => m.provider === "gemini");
  const other = models.filter((m) => !local.includes(m) && !gemini.includes(m));
  const byProject = Object.entries(usage?.by_project ?? {}).sort((a, b) => b[1] - a[1]);
  const maxProj = Math.max(1, ...byProject.map(([, v]) => v));

  return (
    <Page>
      <PageHeader eyebrow="models" title="Models & usage" description="Local models, external quotas, and Claude Code usage." />

      <div className="grid gap-4 lg:grid-cols-5">
        <Section
          title="Claude Code usage"
          className="lg:col-span-3"
          right={usage && <span className="font-mono text-[10px] text-white/30">computed {relTime(usage.computed_at, now)}</span>}
        >
          {usage ? (
            <div className="space-y-6">
              {usage.windows.map((w) => (
                <UsageBar key={w.window} w={w} />
              ))}
              <div className="flex flex-wrap gap-x-6 gap-y-1 font-mono text-[11px] text-white/40">
                <span>{usage.active_sessions} active session{usage.active_sessions === 1 ? "" : "s"}</span>
                <span>thresholds: 60 / 80 / 95%</span>
              </div>
              <p className="rounded-lg border border-[#facc15]/15 bg-[#facc15]/[0.04] px-3 py-2 text-[12px] leading-relaxed text-white/55">
                Anthropic doesn&apos;t publish exact plan limits. These percentages are{" "}
                <span className="text-white/80">self-calibrated estimates</span> from local Claude Code logs against
                <span className="font-mono"> CLAUDE_LIMIT_5H_TOKENS</span> / <span className="font-mono">CLAUDE_LIMIT_7D_TOKENS</span>.
              </p>
            </div>
          ) : (
            <Empty>No usage snapshot yet.</Empty>
          )}
        </Section>

        <div className="space-y-4 lg:col-span-2">
          <Section title="Gemini quota (today)">
            {gemini.length ? gemini.map((m) => <QuotaRow key={m.name} m={m} />) : <Empty>Gemini not configured.</Empty>}
          </Section>
          <Section title="Claude by project (5h)">
            {byProject.length ? (
              <div className="space-y-2.5">
                {byProject.map(([pid, v]) => {
                  // keys may be project ids or working-directory paths
                  const p = projects.find((x) => x.id === pid || x.path === pid);
                  const label = p?.name ?? pid.split("/").filter(Boolean).pop() ?? pid;
                  return (
                    <div key={pid}>
                      <div className="mb-1 flex justify-between font-mono text-[11px]">
                        <span className="truncate pr-2 text-white/65" title={pid}>{label}</span>
                        <span className="text-white/40">{compact(v)}</span>
                      </div>
                      <div className="h-1 overflow-hidden rounded-full bg-white/[0.05]">
                        <motion.div
                          className="h-full rounded-full"
                          style={{ background: p?.color ?? "#c9c9d6" }}
                          initial={{ width: 0 }}
                          animate={{ width: `${(v / maxProj) * 100}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <Empty>No per-project data.</Empty>
            )}
          </Section>
        </div>

        <Section title="Local models" className="lg:col-span-5">
          {local.length || other.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="label border-b border-white/[0.06]">
                    <th className="py-2 pr-4 font-normal">model</th>
                    <th className="py-2 pr-4 font-normal">provider</th>
                    <th className="py-2 pr-4 font-normal">disk</th>
                    <th className="py-2 pr-4 font-normal">state</th>
                    <th className="py-2 pr-4 text-right font-normal">requests today</th>
                    <th className="py-2 text-right font-normal">tokens today</th>
                  </tr>
                </thead>
                <tbody>
                  {[...local, ...other].map((m) => (
                    <ModelRow key={`${m.provider}:${m.name}`} m={m} />
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty>No models reported.</Empty>
          )}
        </Section>
      </div>
    </Page>
  );
}

function ModelRow({ m }: { m: ModelInfo }) {
  const state = !m.available ? { c: "#f87171", t: "unavailable" } : m.loaded ? { c: "#4ade80", t: "loaded" } : { c: "#71717a", t: "idle" };
  return (
    <tr className="border-b border-white/[0.04] last:border-0">
      <td className="py-2.5 pr-4">
        <div className="flex items-center gap-2 font-mono text-[13px] text-white/85">
          {m.size_bytes != null ? <HardDrive className="size-3.5 text-white/30" /> : <Sparkles className="size-3.5 text-white/30" />}
          {m.name}
        </div>
      </td>
      <td className="py-2.5 pr-4 font-mono text-xs text-white/45">{m.provider}</td>
      <td className="py-2.5 pr-4 font-mono text-xs text-white/60 tabular-nums">{bytes(m.size_bytes)}</td>
      <td className="py-2.5 pr-4">
        <span className="inline-flex items-center gap-1.5 font-mono text-[11px]" style={{ color: state.c }}>
          <span className="size-1.5 rounded-full" style={{ background: state.c, boxShadow: m.loaded ? `0 0 6px ${state.c}` : undefined }} />
          {state.t}
        </span>
      </td>
      <td className="py-2.5 pr-4 text-right font-mono text-xs text-white/70 tabular-nums">{m.requests_today}</td>
      <td className="py-2.5 text-right font-mono text-xs text-white/70 tabular-nums">{compact(m.tokens_today)}</td>
    </tr>
  );
}

function QuotaRow({ m }: { m: ModelInfo }) {
  const used = m.quota_used_today ?? m.requests_today;
  const limit = m.quota_limit;
  const pct = limit ? (used / limit) * 100 : 0;
  const style = LEVEL_STYLE[levelFor(pct)];
  return (
    <div className="mb-3 last:mb-0">
      <div className="mb-1.5 flex items-baseline justify-between">
        <span className="font-mono text-[13px] text-white/80">{m.name}</span>
        <span className="font-mono text-sm tabular-nums" style={{ color: style.color }}>
          {used}
          <span className="text-white/30"> / {limit ?? "∞"}</span>
        </span>
      </div>
      {limit ? (
        <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
          <motion.div className="h-full rounded-full" style={{ background: style.color }} initial={{ width: 0 }} animate={{ width: `${Math.min(100, pct)}%` }} />
        </div>
      ) : null}
      <div className="mt-1.5 font-mono text-[10px] text-white/30">
        {compact(m.tokens_today)} tokens · falls through to local qwen3 at the limit
      </div>
    </div>
  );
}
