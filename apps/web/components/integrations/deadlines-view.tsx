"use client";

// Deadlines: Brightspace (calendar feed) + Gradescope (extension) merged into one timeline —
// Overdue / Today / Tomorrow / This week / Later, course color chips, ✓ submitted, overdue in red, links.

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { AlertTriangle, Check, Circle, ExternalLink, Loader2, RefreshCw, Settings2 } from "lucide-react";
import { toast } from "sonner";
import { Empty, Page, PageHeader } from "@/components/common/page";
import { cn } from "@/lib/utils";
import { useNow } from "@/lib/use-now";
import {
  ago,
  courseColor,
  displayCourse,
  schoolApi,
  type DeadlinesResponse,
  type SchoolDeadline,
} from "./school/school-api";

type Group = "Overdue" | "Today" | "Tomorrow" | "This week" | "Later" | "Earlier";
const ORDER: Group[] = ["Overdue", "Today", "Tomorrow", "This week", "Later", "Earlier"];

function startOfDay(d: Date) {
  const x = new Date(d);
  x.setHours(0, 0, 0, 0);
  return x;
}

function groupOf(d: SchoolDeadline, now: Date): Group {
  const due = new Date(d.due_at);
  const sod = startOfDay(now).getTime();
  const day = 86400_000;
  if (due.getTime() < now.getTime()) return d.done ? "Earlier" : "Overdue";
  if (due.getTime() < sod + day) return "Today";
  if (due.getTime() < sod + 2 * day) return "Tomorrow";
  // through Sunday of this week
  const toSunday = (7 - now.getDay()) % 7;
  if (due.getTime() < sod + (toSunday + 1) * day) return "This week";
  return "Later";
}

function dueLabel(iso: string, now: Date): { time: string; rel: string } {
  const d = new Date(iso);
  const time = d.toLocaleString([], {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: d.getMinutes() ? "2-digit" : undefined,
  });
  const ms = d.getTime() - now.getTime();
  const abs = Math.abs(ms);
  let r: string;
  if (abs < 3600_000) r = `${Math.max(1, Math.round(abs / 60_000))} min`;
  else if (abs < 48 * 3600_000) r = `${Math.round(abs / 3600_000)} h`;
  else r = `${Math.round(abs / 86400_000)} days`;
  return { time, rel: ms < 0 ? `${r} ago` : `in ${r}` };
}

const TYPE_LABEL: Record<string, string> = {
  assignment: "Assignment",
  quiz: "Quiz",
  exam: "Exam",
  discussion: "Discussion",
  other: "Event",
};

function Row({ d, now, onToggle }: { d: SchoolDeadline; now: Date; onToggle: (d: SchoolDeadline) => void }) {
  const color = courseColor(d.course);
  const { time, rel } = dueLabel(d.due_at, now);
  const soon = !d.done && !d.overdue && new Date(d.due_at).getTime() - now.getTime() < 24 * 3600_000;
  return (
    <li
      className={cn(
        "group flex items-center gap-3 rounded-lg border px-3 py-2.5 transition-colors",
        d.overdue
          ? "border-red-400/25 bg-red-500/[0.06]"
          : d.done
            ? "border-white/[0.04] bg-transparent opacity-55"
            : "border-white/[0.06] bg-white/[0.02] hover:bg-white/[0.04]",
      )}
    >
      <button
        type="button"
        onClick={() => onToggle(d)}
        disabled={d.submitted}
        title={d.submitted ? "Submitted on Gradescope" : d.manual_done ? "Mark not done" : "Mark done (silences reminders)"}
        className={cn(
          "grid size-5 shrink-0 place-items-center rounded-full border transition-colors",
          d.done
            ? "border-emerald-400/50 bg-emerald-500/20 text-emerald-300"
            : d.overdue
              ? "border-red-400/50 text-red-300 hover:bg-red-500/10"
              : "border-white/20 text-transparent hover:border-white/40 hover:text-white/40",
        )}
      >
        {d.done ? <Check className="size-3" /> : <Circle className="size-2.5" />}
      </button>

      <span className={cn("shrink-0 rounded-full border px-2 py-0.5 font-mono text-[10.5px]", color.chip)}>
        {displayCourse(d.course)}
      </span>

      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          {d.url && d.url !== "#" ? (
            <a
              href={d.url}
              target="_blank"
              rel="noreferrer"
              className={cn(
                "truncate text-[13.5px] hover:underline",
                d.done ? "text-white/60 line-through decoration-white/25" : d.overdue ? "text-red-200" : "text-white/90",
              )}
            >
              {d.title}
            </a>
          ) : (
            <span
              className={cn(
                "truncate text-[13.5px]",
                d.done ? "text-white/60 line-through decoration-white/25" : d.overdue ? "text-red-200" : "text-white/90",
              )}
            >
              {d.title}
            </span>
          )}
          {(d.type === "exam" || d.type === "quiz") && (
            <span
              className={cn(
                "shrink-0 rounded px-1.5 py-px text-[10px] font-medium uppercase tracking-wide",
                d.type === "exam" ? "bg-rose-500/15 text-rose-300" : "bg-amber-500/15 text-amber-300",
              )}
            >
              {TYPE_LABEL[d.type]}
            </span>
          )}
        </div>
        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11.5px] text-white/40">
          <span>{d.sources.map((s) => (s === "gradescope" ? "Gradescope" : "Brightspace")).join(" + ")}</span>
          {d.submitted && <span className="text-emerald-300/80">✓ submitted</span>}
          {!d.submitted && d.manual_done && <span className="text-emerald-300/70">✓ marked done</span>}
          {d.status && !d.submitted && <span>{d.status}</span>}
          {d.links.length > 1 &&
            d.links
              .filter((l) => l.url !== d.url)
              .map((l) => (
                <a key={l.url} href={l.url} target="_blank" rel="noreferrer" className="hover:text-white/70 hover:underline">
                  {l.source === "gradescope" ? "Gradescope" : "Brightspace"} ↗
                </a>
              ))}
        </div>
      </div>

      <div className="shrink-0 text-right">
        <div
          className={cn(
            "text-[12.5px] tabular-nums",
            d.overdue ? "text-red-300" : soon ? "text-amber-200" : "text-white/70",
          )}
        >
          {time}
        </div>
        <div className={cn("text-[11px]", d.overdue ? "text-red-300/80" : "text-white/35")}>
          {d.overdue ? `overdue · ${rel}` : rel}
        </div>
      </div>
      {d.url && d.url !== "#" && (
        <a
          href={d.url}
          target="_blank"
          rel="noreferrer"
          className="hidden shrink-0 text-white/30 hover:text-white/70 sm:block"
          aria-label="Open"
        >
          <ExternalLink className="size-3.5" />
        </a>
      )}
    </li>
  );
}

export function DeadlinesView() {
  const [data, setData] = useState<DeadlinesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [course, setCourse] = useState<string | null>(null);
  const [showDone, setShowDone] = useState(true);
  const tick = useNow(); // 0 during prerender; data only loads client-side anyway
  const minute = Math.floor(tick / 60_000);
  const now = useMemo(() => new Date(minute * 60_000), [minute]);

  const load = useCallback(async () => {
    try {
      const d = await schoolApi.deadlines(90, 7);
      setData(d);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "offline");
    }
  }, []);

  const refresh = async () => {
    setLoading(true);
    await load();
    setLoading(false);
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is only set after the fetch resolves
    void load();
    const t = setInterval(() => void load(), 120_000);
    return () => clearInterval(t);
  }, [load]);

  const toggle = async (d: SchoolDeadline) => {
    if (d.submitted || !data) return;
    const done = !d.manual_done;
    const patch = (x: SchoolDeadline) =>
      x.key === d.key
        ? { ...x, manual_done: done, done, overdue: new Date(x.due_at).getTime() < Date.now() && !done }
        : x;
    setData({ ...data, deadlines: data.deadlines.map(patch) });
    try {
      await schoolApi.setDone(d.key, done);
    } catch (e) {
      toast.error(`Couldn't save: ${e instanceof Error ? e.message : "error"}`);
      void load();
    }
  };

  const groups = useMemo(() => {
    const out = new Map<Group, SchoolDeadline[]>();
    for (const d of data?.deadlines || []) {
      if (course && d.course !== course) continue;
      if (!showDone && d.done) continue;
      const g = groupOf(d, now);
      if (!out.has(g)) out.set(g, []);
      out.get(g)!.push(d);
    }
    for (const [g, list] of out) if (g === "Earlier") list.reverse();
    return ORDER.filter((g) => out.get(g)?.length).map((g) => [g, out.get(g)!] as const);
  }, [data, course, showDone, now]);

  const openCount = (data?.deadlines || []).filter(
    (d) => !d.done && new Date(d.due_at).getTime() >= now.getTime() && groupOf(d, now) !== "Later",
  ).length;
  const overdueCount = (data?.deadlines || []).filter((d) => d.overdue).length;
  const nothingConnected = data && !data.brightspace.configured && !data.gradescope.last_sync;

  return (
    <Page>
      <PageHeader
        eyebrow="School"
        title="Deadlines"
        description={
          data
            ? `${openCount} open this week${overdueCount ? ` · ${overdueCount} overdue` : ""} · Brightspace ${
                data.brightspace.configured ? `synced ${ago(data.brightspace.last_sync)}` : "not connected"
              } · Gradescope ${data.gradescope.last_sync ? `synced ${ago(data.gradescope.last_sync)}` : "not synced yet"}`
            : "Brightspace and Gradescope deadlines in one timeline."
        }
        actions={
          <>
            <button
              type="button"
              onClick={() => void refresh()}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 text-[12px] text-white/70 hover:bg-white/[0.05] hover:text-white"
            >
              {loading ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />} Refresh
            </button>
            <Link
              href="/integrations"
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 text-[12px] text-white/70 hover:bg-white/[0.05] hover:text-white"
            >
              <Settings2 className="size-3.5" /> Sources & reminders
            </Link>
          </>
        }
      />

      {error && !data && <Empty>Orchestrator offline — can&apos;t load deadlines ({error}).</Empty>}

      {data?.brightspace.configured && data.brightspace.ok === false && (
        <div className="mb-4 flex items-center gap-2 rounded-lg border border-red-400/20 bg-red-500/[0.07] px-3 py-2 text-[12.5px] text-red-200/90">
          <AlertTriangle className="size-4 shrink-0" />
          Brightspace sync failed: {data.brightspace.error}.{" "}
          <Link href="/integrations" className="underline">
            Check the link
          </Link>
        </div>
      )}

      {nothingConnected && (
        <Empty>
          No deadlines yet. Connect Brightspace (paste the calendar feed link) on{" "}
          <Link href="/integrations" className="text-white/70 underline">
            Integrations
          </Link>
          , and open Gradescope with the TanayOS extension installed.
        </Empty>
      )}

      {data && !nothingConnected && tick > 0 && (
        <>
          <div className="mb-5 flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => setCourse(null)}
              className={cn(
                "rounded-full border px-2.5 py-1 text-[12px] transition-colors",
                course === null ? "border-white/30 bg-white/10 text-white" : "border-white/[0.08] text-white/50 hover:text-white/80",
              )}
            >
              All courses
            </button>
            {data.courses.map((c) => {
              const col = courseColor(c);
              return (
                <button
                  key={c}
                  type="button"
                  onClick={() => setCourse(course === c ? null : c)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[12px] transition-all",
                    course === c ? col.chip : "border-white/[0.08] text-white/55 hover:text-white/85",
                  )}
                >
                  <span className={cn("size-1.5 rounded-full", col.dot)} />
                  {displayCourse(c)}
                </button>
              );
            })}
            <label className="ml-auto inline-flex cursor-pointer items-center gap-1.5 text-[12px] text-white/45">
              <input
                type="checkbox"
                checked={showDone}
                onChange={(e) => setShowDone(e.target.checked)}
                className="accent-emerald-400"
              />
              Show submitted
            </label>
          </div>

          {groups.length === 0 && <Empty>Nothing due{course ? ` for ${displayCourse(course)}` : ""}. Enjoy it.</Empty>}

          <div className="space-y-7">
            {groups.map(([g, list]) => (
              <section key={g}>
                <div className="mb-2 flex items-baseline gap-2">
                  <h2
                    className={cn(
                      "text-[12px] font-medium tracking-wide uppercase",
                      g === "Overdue" ? "text-red-300" : g === "Today" ? "text-amber-200" : "text-white/55",
                    )}
                  >
                    {g}
                  </h2>
                  <span className="text-[11px] text-white/30">
                    {list.filter((d) => !d.done).length} open
                    {list.some((d) => d.done) ? ` · ${list.filter((d) => d.done).length} done` : ""}
                  </span>
                </div>
                <ul className="space-y-1.5">
                  {list.map((d) => (
                    <Row key={d.key} d={d} now={now} onToggle={(x) => void toggle(x)} />
                  ))}
                </ul>
              </section>
            ))}
          </div>
          <p className="mt-8 text-[11.5px] text-white/30">
            Times in {data.tz}. Duplicates across Brightspace and Gradescope are merged by course, title and due date.
          </p>
        </>
      )}
    </Page>
  );
}
