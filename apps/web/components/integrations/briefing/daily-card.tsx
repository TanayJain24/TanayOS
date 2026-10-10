"use client";

// Daily briefing: live preview (GET /today), "Send now" (posts to the Inbox chat + one notification) and the
// schedule/section settings for both the daily briefing and the weekly summary.

import { useCallback, useEffect, useState } from "react";
import { Bell, RefreshCw, Send, Sparkles } from "lucide-react";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { briefingApi, type Briefing, type BriefingSettings, type DailySettings, type WeeklySettings, type Writer } from "./api";
import { ActionButton, Row, Switch, fieldClass } from "./controls";
import { MarkdownDoc } from "./markdown-doc";

const SECTION_LABELS: Record<string, string> = {
  google: "Calendar",
  gmail: "Email",
  todoist: "Todoist",
  school: "Deadlines",
  classes: "Classes",
  deploys: "Deploys",
  memory: "Memory",
  doctor: "Health",
  claude: "Claude finished",
  attention: "Needs you",
  usage: "Claude usage",
};
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const WRITERS: { id: Writer; label: string }[] = [
  { id: "auto", label: "Auto (Claude → Gemini → local)" },
  { id: "claude", label: "Claude Code" },
  { id: "gemini", label: "Gemini, then local" },
  { id: "local", label: "Local qwen only" },
  { id: "facts", label: "Facts only (no model)" },
];

function timeAgo(iso?: string | null) {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

export function DailyCard() {
  const [b, setB] = useState<Briefing | null>(null);
  const [s, setS] = useState<BriefingSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback((intro = false) => {
    setLoading(true);
    briefingApi
      .today(intro)
      .then((x) => {
        setB(x);
        setError(null);
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    briefingApi
      .today()
      .then(setB)
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
    briefingApi.settings().then(setS).catch(() => {});
  }, []);

  const save = (patch: { daily?: Partial<DailySettings>; weekly?: Partial<WeeklySettings> }, reload = false) => {
    if (!s) return;
    const prev = s;
    setS({
      ...s,
      daily: { ...s.daily, ...(patch.daily ?? {}), sections: { ...s.daily.sections, ...(patch.daily?.sections ?? {}) } },
      weekly: { ...s.weekly, ...(patch.weekly ?? {}) },
    });
    briefingApi
      .saveSettings(patch)
      .then((x) => {
        setS(x);
        if (reload) load();
      })
      .catch((e: Error) => {
        setS(prev);
        toast.error("Couldn't save briefing settings", { description: e.message });
      });
  };

  const sendNow = () => {
    setSending(true);
    briefingApi
      .sendNow()
      .then((r) => {
        toast.success("Briefing sent to Inbox", { description: r.notification });
        setB((x) => (x ? { ...x, sent_today: true, last_sent_at: new Date().toISOString() } : x));
      })
      .catch((e: Error) => toast.error("Couldn't send the briefing", { description: e.message }))
      .finally(() => setSending(false));
  };

  const sources = Array.from(new Set([...(b?.available_sections ?? []), ...Object.keys(s?.own_sections ?? {})])).sort(
    (a, z) => (SECTION_LABELS[a] ?? a).localeCompare(SECTION_LABELS[z] ?? z),
  );

  return (
    <section className="panel overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.06] px-4 py-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="label">Daily briefing</span>
          <span className="truncate text-[12px] text-white/40">
            {b?.sent_today
              ? `Sent today${b.last_sent_at ? ` at ${timeAgo(b.last_sent_at)}` : ""}`
              : s
                ? s.daily.enabled
                  ? `Sends at ${s.daily.time} to the Inbox chat`
                  : "Schedule off"
                : ""}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <ActionButton onClick={() => load(true)} disabled={loading} title="Refresh the preview (with the local-model intro)">
            <RefreshCw className={cn(loading && "animate-spin")} /> Refresh
          </ActionButton>
          <ActionButton primary onClick={sendNow} disabled={sending || loading}>
            <Send /> {sending ? "Sending…" : "Send now"}
          </ActionButton>
        </div>
      </div>

      <div className="grid lg:grid-cols-[minmax(0,1fr)_300px]">
        <div className="min-w-0 px-5 py-4">
          {b && (
            <div className="mb-4 flex items-start gap-2 rounded-lg border border-white/[0.06] bg-white/[0.025] px-3 py-2 text-[12.5px] text-white/70">
              <Bell className="mt-0.5 size-3.5 shrink-0 text-[#a5b8ff]" />
              <span className="min-w-0">{b.notification}</span>
            </div>
          )}
          {error ? (
            <div className="rounded-lg border border-dashed border-white/[0.08] px-4 py-6 text-center text-sm text-white/40">
              Couldn&apos;t load the briefing: {error}
            </div>
          ) : !b ? (
            <div className="space-y-2.5 py-2">
              {[70, 92, 55, 80, 40].map((w, i) => (
                <div key={i} className="h-3 animate-pulse rounded bg-white/[0.05]" style={{ width: `${w}%` }} />
              ))}
            </div>
          ) : (
            <div className={cn("max-h-[460px] overflow-y-auto pr-1 transition-opacity", loading && "opacity-50")}>
              <MarkdownDoc>{b.markdown}</MarkdownDoc>
            </div>
          )}
        </div>

        <aside className="border-t border-white/[0.06] px-4 py-3 lg:border-t-0 lg:border-l">
          {!s ? (
            <div className="h-40 animate-pulse rounded-lg bg-white/[0.03]" />
          ) : (
            <>
              <div className="label mb-1">Morning</div>
              <Row label="Send every morning" hint={s.timezone ? `Local time (${s.timezone})` : "Local time"}>
                <input
                  type="time"
                  aria-label="Briefing time"
                  className={fieldClass}
                  value={s.daily.time}
                  onChange={(e) => e.target.value && save({ daily: { time: e.target.value } })}
                />
                <Switch small on={s.daily.enabled} label="Daily briefing" onChange={(v) => save({ daily: { enabled: v } })} />
              </Row>
              <Row label="Notification" hint="One macOS notification">
                <Switch small on={s.daily.notify} label="Notification" onChange={(v) => save({ daily: { notify: v } })} />
              </Row>
              <Row label="Intro line" hint="1–2 sentences from local qwen">
                <Sparkles className="size-3.5 text-white/30" />
                <Switch small on={s.daily.intro} label="Intro line" onChange={(v) => save({ daily: { intro: v } })} />
              </Row>
              <div className="mt-2 mb-1.5 text-[11.5px] text-white/35">Sections</div>
              <div className="flex flex-wrap gap-1.5">
                {sources.map((src) => {
                  const on = s.daily.sections[src] !== false;
                  return (
                    <button
                      key={src}
                      type="button"
                      aria-pressed={on}
                      onClick={() => save({ daily: { sections: { [src]: !on } } }, true)}
                      className={cn(
                        "rounded-full border px-2.5 py-0.5 text-[11.5px] transition-colors",
                        on
                          ? "border-[#7c9cff]/35 bg-[#7c9cff]/15 text-white/85"
                          : "border-white/[0.08] bg-transparent text-white/35 line-through decoration-white/20",
                      )}
                    >
                      {SECTION_LABELS[src] ?? src}
                    </button>
                  );
                })}
              </div>

              <div className="my-3 border-t border-white/[0.06]" />
              <div className="label mb-1">Weekly summary</div>
              <Row label="Write every week">
                <Switch small on={s.weekly.enabled} label="Weekly summary" onChange={(v) => save({ weekly: { enabled: v } })} />
              </Row>
              <div className="flex items-center gap-2 py-1.5">
                <select
                  aria-label="Weekday"
                  className={cn(fieldClass, "min-w-0 flex-1 font-sans")}
                  value={s.weekly.weekday}
                  onChange={(e) => save({ weekly: { weekday: Number(e.target.value) } })}
                >
                  {WEEKDAYS.map((d, i) => (
                    <option key={d} value={i}>
                      {d}
                    </option>
                  ))}
                </select>
                <input
                  type="time"
                  aria-label="Weekly time"
                  className={fieldClass}
                  value={s.weekly.time}
                  onChange={(e) => e.target.value && save({ weekly: { time: e.target.value } })}
                />
              </div>
              <div className="py-1.5">
                <select
                  aria-label="Writer"
                  className={cn(fieldClass, "w-full font-sans")}
                  value={s.weekly.writer}
                  onChange={(e) => save({ weekly: { writer: e.target.value as Writer } })}
                >
                  {WRITERS.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.label}
                    </option>
                  ))}
                </select>
              </div>
              <Row label="Allow Gemini fallback" hint="Free tier, if Claude is unavailable">
                <Switch small on={s.weekly.allow_gemini} label="Allow Gemini" onChange={(v) => save({ weekly: { allow_gemini: v } })} />
              </Row>
              <Row label="Spare Claude above" hint="Skip Claude when the 5h window is this full">
                <select
                  aria-label="Skip Claude threshold"
                  className={fieldClass}
                  value={s.weekly.skip_claude_above_percent}
                  onChange={(e) => save({ weekly: { skip_claude_above_percent: Number(e.target.value) } })}
                >
                  {[60, 75, 90, 100].map((p) => (
                    <option key={p} value={p}>
                      {p === 100 ? "never" : `${p}%`}
                    </option>
                  ))}
                </select>
              </Row>
            </>
          )}
        </aside>
      </div>
    </section>
  );
}
