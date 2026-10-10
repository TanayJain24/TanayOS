"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, ExternalLink, GitBranch, GitMerge, RefreshCw, Rocket, Upload, Users } from "lucide-react";
import { Section } from "@/components/common/page";
import { relTime } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";
import { deploysApi, stateTone, type Deploy, type ProjectDeploys } from "./api";

const POLL_MS = 60_000;

/** "Git & deploys" section of the project page: local branch state + GitHub pushes/merges/checks + deploy timeline. */
export function GitDeploysSection({ projectId, className }: { projectId: string; className?: string }) {
  const [data, setData] = useState<ProjectDeploys | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const now = useNow();

  const load = useCallback(async () => {
    try {
      setData(await deploysApi.project(projectId));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [projectId]);

  useEffect(() => {
    let alive = true;
    const tick = () => alive && void load();
    tick();
    const t = setInterval(tick, POLL_MS);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [load]);

  const refresh = async () => {
    setBusy(true);
    try {
      await deploysApi.refresh(true);
    } catch {
      /* throttled or offline: just reload what we have */
    }
    await load();
    setBusy(false);
  };

  const right = (
    <button
      type="button"
      onClick={() => void refresh()}
      disabled={busy}
      className="inline-flex items-center gap-1 font-mono text-[10px] text-white/35 hover:text-white/75 disabled:opacity-50"
      title="Fetch + check GitHub now"
    >
      <RefreshCw className={cn("size-3", busy && "animate-spin")} />
      {data?.last_poll_at ? `checked ${relTime(data.last_poll_at, now)}` : "refresh"}
    </button>
  );

  if (error && !data) {
    return (
      <Section title="Git & deploys" right={right} className={className}>
        <p className="text-xs text-white/40">Couldn&apos;t load git &amp; deploy info: {error}</p>
      </Section>
    );
  }
  if (!data) {
    return (
      <Section title="Git & deploys" right={right} className={className}>
        <p className="text-xs text-white/35">Loading…</p>
      </Section>
    );
  }

  const g = data.git;
  const others = data.pushes.filter((p) => p.by_others);
  return (
    <Section title="Git & deploys" right={right} className={className}>
      {data.alerts.map((a) => (
        <a
          key={a.message}
          href={a.url ?? undefined}
          target="_blank"
          rel="noreferrer"
          className="mb-3 flex items-center gap-2 rounded-lg border border-[#f87171]/30 bg-[#f87171]/[0.07] px-3 py-2 text-xs text-[#fca5a5] hover:border-[#f87171]/50"
        >
          <AlertTriangle className="size-3.5 shrink-0" />
          <span className="min-w-0 flex-1">{a.message}</span>
          <span className="font-mono text-[10px] text-white/40">{relTime(a.created_at, now)}</span>
        </a>
      ))}

      <div className="grid gap-4 md:grid-cols-2">
        {/* ---------------- local */}
        <div className="min-w-0">
          <h3 className="mb-2 flex items-center gap-1.5 text-[11px] font-medium tracking-wide text-white/45 uppercase">
            <GitBranch className="size-3" /> Local
          </h3>
          {g?.is_repo ? (
            <div className="space-y-2.5">
              <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                <Chip>{g.branch ?? "detached"}</Chip>
                {g.upstream && <span className="text-white/30">→ {g.upstream}</span>}
                <Chip tone={g.ahead ? "#facc15" : undefined}>↑{g.ahead ?? 0}</Chip>
                <Chip tone={g.behind ? "#93c5fd" : undefined}>↓{g.behind ?? 0}</Chip>
                <Chip tone={g.changed_files ? "#facc15" : undefined}>
                  {g.changed_files ?? 0} changed
                </Chip>
              </div>
              {(g.branches ?? []).filter((b) => !b.current && (b.ahead || b.behind)).length > 0 && (
                <ul className="space-y-0.5 font-mono text-[11px] text-white/50">
                  {(g.branches ?? [])
                    .filter((b) => !b.current && (b.ahead || b.behind))
                    .map((b) => (
                      <li key={b.name} className="truncate">
                        {b.name}: {b.ahead ? `${b.ahead} unpushed` : ""}
                        {b.ahead && b.behind ? " · " : ""}
                        {b.behind ? `behind ${b.upstream ?? "origin"} by ${b.behind}` : ""}
                      </li>
                    ))}
                </ul>
              )}
              {(g.unpushed ?? []).length > 0 && (
                <div>
                  <div className="mb-1 text-[11px] text-white/40">Unpushed commits</div>
                  <ul className="space-y-1">
                    {(g.unpushed ?? []).slice(0, 8).map((c) => (
                      <li key={c.sha} className="flex gap-2 text-xs">
                        <span className="shrink-0 font-mono text-white/35">{c.sha}</span>
                        <span className="min-w-0 truncate text-white/75">{c.subject}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <p className="font-mono text-[10px] text-white/30">
                fetched {g.last_fetch_at ? relTime(g.last_fetch_at, now) : "—"}
                {g.fetch_error && <span className="text-[#fb923c]"> · fetch failed</span>}
              </p>
            </div>
          ) : (
            <p className="text-xs text-white/35">Not a git repository.</p>
          )}

          {data.checks.length > 0 && (
            <div className="mt-4">
              <h3 className="mb-2 text-[11px] font-medium tracking-wide text-white/45 uppercase">Checks on branch heads</h3>
              <ul className="space-y-1">
                {data.checks.map((c) => {
                  const tone = stateTone(c.state);
                  return (
                    <li key={c.branch} className="flex items-center gap-2 font-mono text-[11px]">
                      <Dot color={tone.color} />
                      <span className="text-white/70">{c.branch}</span>
                      <span className="text-white/30">{c.sha.slice(0, 7)}</span>
                      <span className="truncate text-white/45">
                        {c.state ?? "no checks"}
                        {c.state === "failure" &&
                          ` · ${c.summary
                            .filter((s) => ["failure", "error", "timed_out", "cancelled"].includes(s.state))
                            .map((s) => s.name)
                            .join(", ")}`}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </div>

        {/* ---------------- deploys */}
        <div className="min-w-0">
          <h3 className="mb-2 flex items-center gap-1.5 text-[11px] font-medium tracking-wide text-white/45 uppercase">
            <Rocket className="size-3" /> Deploys
            {data.repo && (
              <a href={data.repo_url ?? undefined} target="_blank" rel="noreferrer" className="ml-auto font-mono normal-case tracking-normal text-white/30 hover:text-white/70">
                {data.repo}
              </a>
            )}
          </h3>
          {!data.repo ? (
            <p className="text-xs text-white/35">No GitHub repo linked — set one in Integrations → Deploys.</p>
          ) : data.deploys.length === 0 ? (
            <p className="text-xs text-white/35">{data.error ? data.error : "No deploys seen in the last 3 days."}</p>
          ) : (
            <ol className="relative space-y-2.5 border-l border-white/[0.08] pl-3.5">
              {data.deploys.slice(0, 8).map((d) => (
                <DeployItem key={d.id} d={d} now={now} />
              ))}
            </ol>
          )}
        </div>
      </div>

      {(others.length > 0 || data.merges.length > 0) && (
        <div className="mt-4 grid gap-4 border-t border-white/[0.05] pt-3 md:grid-cols-2">
          <div className="min-w-0">
            <h3 className="mb-2 flex items-center gap-1.5 text-[11px] font-medium tracking-wide text-white/45 uppercase">
              <Users className="size-3" /> Pushes by others
            </h3>
            {others.length ? (
              <ul className="space-y-1.5">
                {others.slice(0, 6).map((p) => (
                  <li key={p.id} className="text-xs">
                    <div className="flex items-baseline gap-1.5">
                      <Upload className="size-3 shrink-0 translate-y-0.5 text-white/30" />
                      <span className="text-white/80">{[...new Set(p.commits.filter((c) => !c.mine).map((c) => c.author))].join(", ") || p.authors.join(", ")}</span>
                      <span className="text-white/45">
                        pushed {p.count}
                        {p.more ? "+" : ""} to <span className="font-mono">{p.branch}</span>
                      </span>
                      <span className="ml-auto shrink-0 font-mono text-[10px] text-white/30">{relTime(p.detected_at, now)}</span>
                    </div>
                    {p.commits[0] && <div className="truncate pl-[18px] text-white/40">“{p.commits[0].message}”</div>}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-white/35">Nobody else pushed recently.</p>
            )}
          </div>
          <div className="min-w-0">
            <h3 className="mb-2 flex items-center gap-1.5 text-[11px] font-medium tracking-wide text-white/45 uppercase">
              <GitMerge className="size-3" /> Merged PRs
            </h3>
            {data.merges.length ? (
              <ul className="space-y-1">
                {data.merges.slice(0, 5).map((m) => (
                  <li key={m.number} className="flex items-baseline gap-1.5 text-xs">
                    <a href={m.url ?? undefined} target="_blank" rel="noreferrer" className="shrink-0 font-mono text-white/45 hover:text-white">
                      #{m.number}
                    </a>
                    <span className="min-w-0 truncate text-white/75">{m.title}</span>
                    <span className="shrink-0 font-mono text-[10px] text-white/30">→ {m.base}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-white/35">No merges seen.</p>
            )}
          </div>
        </div>
      )}
    </Section>
  );
}

function DeployItem({ d, now }: { d: Deploy; now: number }) {
  const tone = stateTone(d.state);
  const failed = d.state === "failure" || d.state === "error";
  return (
    <li className="relative">
      <span
        className="absolute top-1 -left-[18.5px] size-2 rounded-full ring-2 ring-[#0b0d12]"
        style={{ background: tone.color, boxShadow: failed ? `0 0 10px ${tone.color}` : undefined }}
      />
      <div className="flex flex-wrap items-baseline gap-x-1.5 text-xs">
        <span className={cn("font-medium", d.production ? "text-white/90" : "text-white/65")}>{d.production ? "Production" : d.environment}</span>
        <span style={{ color: tone.color }}>{tone.label}</span>
        <span className="font-mono text-[11px] text-white/35">{d.short_sha}</span>
        {d.branch && <span className="font-mono text-[11px] text-white/35">{d.branch}</span>}
        <span className="ml-auto font-mono text-[10px] text-white/30">{relTime(d.finished_at ?? d.created_at, now)}</span>
      </div>
      <div className="flex items-center gap-2 text-[11px] text-white/40">
        <span>by {d.author ?? "?"}</span>
        {d.url && (
          <a href={d.url} target="_blank" rel="noreferrer" className="inline-flex min-w-0 items-center gap-0.5 truncate hover:text-white/80">
            <ExternalLink className="size-2.5 shrink-0" />
            <span className="truncate">{d.url.replace(/^https?:\/\//, "")}</span>
          </a>
        )}
        {failed && d.log_url && d.log_url !== d.url && (
          <a href={d.log_url} target="_blank" rel="noreferrer" className="shrink-0 text-[#fca5a5] hover:text-white">
            logs
          </a>
        )}
      </div>
      {d.error && <div className="mt-0.5 truncate font-mono text-[10px] text-[#fca5a5]/80">{d.error}</div>}
    </li>
  );
}

function Chip({ children, tone }: { children: React.ReactNode; tone?: string }) {
  return (
    <span
      className="rounded border border-white/[0.08] px-1.5 py-0.5 text-white/65"
      style={tone ? { color: tone, borderColor: `${tone}44` } : undefined}
    >
      {children}
    </span>
  );
}

function Dot({ color }: { color: string }) {
  return <span className="inline-block size-1.5 shrink-0 rounded-full" style={{ background: color }} />;
}
