"use client";

// Weekly technical summaries: list (latest first), the selected week rendered with collapsible per-project sections,
// "Regenerate" (background job, polled) and "Copy as markdown".

import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Check, ChevronDown, ChevronsDownUp, ChevronsUpDown, Copy, FileText, RotateCw } from "lucide-react";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { briefingApi, type JobStatus, type Summary, type SummaryEntry, type WeeklyList } from "./api";
import { ActionButton } from "./controls";
import { MarkdownDoc, splitSections } from "./markdown-doc";

const PROVIDER_LABEL: Record<string, string> = {
  claude: "Claude",
  gemini: "Gemini",
  local: "Local qwen",
  facts: "Facts only",
};

function weekFromUrl(): string | null {
  if (typeof window === "undefined") return null;
  const w = new URLSearchParams(window.location.search).get("week");
  return w && /^\d{4}-W\d{2}$/.test(w) ? w : null;
}

function fmtDate(iso?: string) {
  if (!iso) return "";
  return new Date(iso).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

export function WeeklySummaries() {
  const [list, setList] = useState<SummaryEntry[] | null>(null);
  const [current, setCurrent] = useState<string>("");
  const [selected, setSelected] = useState<string | null>(null);
  const [doc, setDoc] = useState<Summary | null>(null);
  const [status, setStatus] = useState<JobStatus>({ running: false });
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const poll = useRef<ReturnType<typeof setInterval> | null>(null);

  const apply = useCallback((r: WeeklyList, prefer?: string | null) => {
    setList(r.summaries);
    setCurrent(r.current_week);
    setStatus(r.status);
    setError(null);
    setSelected((cur) => {
      const want = prefer ?? cur ?? weekFromUrl();
      if (want && r.summaries.some((s) => s.week === want)) return want;
      return r.summaries[0]?.week ?? null;
    });
  }, []);

  const fail = useCallback((e: Error) => {
    setError(e.message);
    setList([]);
  }, []);

  const refresh = useCallback(
    (prefer?: string | null) =>
      briefingApi
        .weekly()
        .then((r) => apply(r, prefer))
        .catch(fail),
    [apply, fail],
  );

  useEffect(() => {
    briefingApi
      .weekly()
      .then((r) => apply(r, weekFromUrl()))
      .catch(fail);
  }, [apply, fail]);

  useEffect(() => {
    if (!selected) return;
    let alive = true;
    briefingApi
      .summary(selected)
      .then((d) => {
        if (!alive) return;
        setDoc(d);
        setCollapsed({});
      })
      .catch((e: Error) => {
        if (alive) toast.error("Couldn't open the summary", { description: e.message });
      });
    return () => {
      alive = false;
    };
  }, [selected]);

  // poll while a generation is running; reload the list + open the new week when it finishes
  useEffect(() => {
    if (!status.running) return;
    poll.current = setInterval(async () => {
      try {
        const st = await briefingApi.status();
        setStatus(st);
        if (!st.running) {
          if (st.ok === false) toast.error("Weekly summary failed", { description: st.error });
          else toast.success("Weekly summary ready", { description: st.provider ? `Written by ${PROVIDER_LABEL[st.provider] ?? st.provider}` : undefined });
          await refresh(st.week ?? null);
          if (st.week) {
            briefingApi.summary(st.week).then(setDoc).catch(() => {});
          }
        }
      } catch {
        /* keep polling */
      }
    }, 3000);
    return () => {
      if (poll.current) clearInterval(poll.current);
    };
  }, [status.running, refresh]);

  const regenerate = (week?: string) => {
    briefingApi
      .generate(week)
      .then((r) => setStatus(r.status))
      .catch((e: Error) => toast.error("Couldn't start the summary", { description: e.message }));
  };

  const shown = doc && doc.week === selected ? doc : null;

  const copy = async () => {
    if (!shown) return;
    try {
      await navigator.clipboard.writeText(shown.markdown);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      toast.error("Clipboard unavailable");
    }
  };

  const parts = shown ? splitSections(shown.markdown) : null;
  const allCollapsed = parts ? parts.sections.every((s) => collapsed[s.title]) : false;
  const hasCurrent = !!list?.some((s) => s.week === current);

  return (
    <section className="panel overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.06] px-4 py-3">
        <div className="flex items-center gap-2.5">
          <span className="label">Weekly technical summary</span>
          <span className="text-[12px] text-white/40">Interview-ready write-ups of what you built</span>
        </div>
        {!hasCurrent && current && (
          <ActionButton onClick={() => regenerate(current)} disabled={status.running}>
            <FileText /> Write this week ({current})
          </ActionButton>
        )}
      </div>

      <AnimatePresence>
        {status.running && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            className="overflow-hidden border-b border-white/[0.06] bg-[#7c9cff]/[0.06]"
          >
            <div className="px-4 py-2.5 text-[12.5px] text-white/70">
              Writing {status.week ?? "this week"}
              {status.stage === "gathering" ? " — gathering commits, Claude runs and deploys…" : " — Claude is drafting it (no tools); this takes a few minutes."}
            </div>
            <div className="relative h-0.5 overflow-hidden bg-white/[0.04]">
              <div className="animate-indeterminate absolute inset-y-0 w-1/3 bg-[#7c9cff]/70" />
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {error ? (
        <div className="px-4 py-8 text-center text-sm text-white/40">Couldn&apos;t load summaries: {error}</div>
      ) : list === null ? (
        <div className="h-48 animate-pulse bg-white/[0.02]" />
      ) : list.length === 0 ? (
        <div className="px-4 py-10 text-center">
          <p className="text-sm text-white/55">No weekly summaries yet.</p>
          <p className="mt-1 text-[12.5px] text-white/35">The first one is written on the schedule above — or write this week&apos;s now.</p>
        </div>
      ) : (
        <div className="grid md:grid-cols-[200px_minmax(0,1fr)]">
          <nav aria-label="Weeks" className="flex gap-1.5 overflow-x-auto border-b border-white/[0.06] p-2 md:flex-col md:overflow-visible md:border-r md:border-b-0">
            {list.map((s) => (
              <button
                key={s.week}
                type="button"
                onClick={() => setSelected(s.week)}
                aria-current={s.week === selected}
                className={cn(
                  "shrink-0 rounded-lg px-3 py-2 text-left transition-colors",
                  s.week === selected ? "bg-white/[0.07] text-white" : "text-white/55 hover:bg-white/[0.04] hover:text-white/80",
                )}
              >
                <div className="font-mono text-[11px] text-white/40">{s.week}</div>
                <div className="truncate text-[12.5px]">{s.title.replace(/^Week \d+ · /, "")}</div>
                <div className="mt-0.5 truncate text-[11px] text-white/35">
                  {s.totals ? `${s.totals.commits} commits · ${s.totals.runs} runs` : ""}
                </div>
              </button>
            ))}
          </nav>

          <div className="min-w-0 px-5 py-4">
            {!shown || !parts ? (
              <div className="h-40 animate-pulse rounded-lg bg-white/[0.02]" />
            ) : (
              <>
                <div className="mb-4 flex flex-wrap items-center gap-2">
                  {shown.provider && (
                    <span className="rounded-full border border-white/[0.08] bg-white/[0.03] px-2 py-0.5 font-mono text-[10.5px] text-white/55">
                      {PROVIDER_LABEL[shown.provider] ?? shown.provider}
                      {shown.model ? ` · ${shown.model}` : ""}
                    </span>
                  )}
                  {typeof shown.cost_usd === "number" && shown.cost_usd > 0 && (
                    <span className="rounded-full border border-white/[0.08] px-2 py-0.5 font-mono text-[10.5px] text-white/45">
                      ${shown.cost_usd.toFixed(2)}
                    </span>
                  )}
                  {shown.generated_at && <span className="text-[11px] text-white/35">{fmtDate(shown.generated_at)}</span>}
                  <div className="ml-auto flex items-center gap-2">
                    <ActionButton
                      onClick={() => setCollapsed(Object.fromEntries(parts.sections.map((s) => [s.title, !allCollapsed])))}
                      title={allCollapsed ? "Expand all" : "Collapse all"}
                    >
                      {allCollapsed ? <ChevronsUpDown /> : <ChevronsDownUp />}
                    </ActionButton>
                    <ActionButton onClick={copy}>
                      {copied ? <Check /> : <Copy />} {copied ? "Copied" : "Copy as markdown"}
                    </ActionButton>
                    <ActionButton onClick={() => regenerate(shown.week)} disabled={status.running}>
                      <RotateCw className={cn(status.running && status.week === shown.week && "animate-spin")} /> Regenerate
                    </ActionButton>
                  </div>
                </div>

                <MarkdownDoc>{parts.preamble}</MarkdownDoc>

                <div className="mt-4 space-y-2">
                  {parts.sections.map((sec) => {
                    const closed = !!collapsed[sec.title];
                    const glossary = /^glossary$/i.test(sec.title);
                    return (
                      <div key={sec.title} className={cn("rounded-xl border border-white/[0.06]", glossary ? "bg-transparent" : "bg-white/[0.015]")}>
                        <button
                          type="button"
                          aria-expanded={!closed}
                          onClick={() => setCollapsed((c) => ({ ...c, [sec.title]: !closed }))}
                          className="flex w-full items-center gap-2 px-4 py-2.5 text-left"
                        >
                          <ChevronDown className={cn("size-4 text-white/35 transition-transform", closed && "-rotate-90")} />
                          <span className={cn("text-[14.5px] font-medium", glossary ? "text-white/70" : "text-white")}>{sec.title}</span>
                        </button>
                        <AnimatePresence initial={false}>
                          {!closed && (
                            <motion.div
                              initial={{ height: 0, opacity: 0 }}
                              animate={{ height: "auto", opacity: 1 }}
                              exit={{ height: 0, opacity: 0 }}
                              transition={{ duration: 0.18 }}
                              className="overflow-hidden"
                            >
                              <div className="px-4 pt-0.5 pb-4 pl-10">
                                <MarkdownDoc>{sec.body}</MarkdownDoc>
                              </div>
                            </motion.div>
                          )}
                        </AnimatePresence>
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
