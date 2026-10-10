"use client";

// Calendar: week view (days × hours) across every connected Google account, events colored by calendar,
// today's "now" line, click an event for details (reschedule / delete as a confirmable proposal), and a
// "Find time" box whose results appear as ghost blocks you can click to book.
// REST: /api/integrations/google/calendar/* (components/integrations/google/api.ts).

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { AnimatePresence } from "framer-motion";
import { AlertTriangle, CalendarDays, ChevronLeft, ChevronRight, Clock, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { Page, PageHeader } from "@/components/common/page";
import { useStore } from "@/lib/store";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";
import { googleApi, type CalendarInfo, type CalEvent, type CalSettings, type EventsResponse, type Proposal, type Slot } from "./google/api";
import { EventPanel } from "./google/event-panel";
import { FindTime, proposeSlot } from "./google/find-time";
import { addDays, startOfDay, WeekGrid } from "./google/week-grid";

const mondayOf = (d: Date) => addDays(startOfDay(d), -((d.getDay() + 6) % 7));

export function CalendarView() {
  const mode = useStore((s) => s.mode);
  const now = useNow();
  // weeks relative to the current one; the date itself comes from the shared clock (no `new Date()` while prerendering)
  const [offset, setOffset] = useState(0);
  const baseMonday = now ? mondayOf(new Date(now)).getTime() : 0;
  const weekStart = useMemo(() => addDays(new Date(baseMonday || 0), offset * 7), [baseMonday, offset]);
  const [data, setData] = useState<EventsResponse | null>(null);
  const [calendars, setCalendars] = useState<CalendarInfo[]>([]);
  const [settings, setSettings] = useState<CalSettings | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "no-accounts" | "offline">("loading");
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [selected, setSelected] = useState<CalEvent | null>(null);
  const [slots, setSlots] = useState<Slot[]>([]);
  const [pending, setPending] = useState<Proposal | null>(null);
  const [findTitle, setFindTitle] = useState("");

  const days = useMemo(() => Array.from({ length: 7 }, (_, i) => addDays(weekStart, i)), [weekStart]);
  const weekEnd = days[6] ? addDays(days[6], 1) : addDays(weekStart, 7);

  const load = useCallback(
    async (refresh = false) => {
      if (!baseMonday) return;
      try {
        const st = await googleApi.status();
        if (!st.accounts.some((a) => a.services.includes("calendar"))) {
          setState("no-accounts");
          return;
        }
        const [ev, cfg, cals] = await Promise.all([
          googleApi.events(weekStart.toISOString(), addDays(weekStart, 7).toISOString(), refresh),
          googleApi.settings(),
          googleApi.calendars(),
        ]);
        setData(ev);
        setSettings(cfg);
        setCalendars(cals.calendars);
        setError(null);
        setState("ready");
      } catch (e) {
        setError((e as Error).message);
        setState((s) => (s === "ready" ? s : "offline"));
      }
    },
    [weekStart, baseMonday],
  );

  useEffect(() => {
    const first = setTimeout(() => load(), 0);
    const onFocus = () => load();
    window.addEventListener("focus", onFocus);
    const t = setInterval(() => load(), 5 * 60_000);
    return () => {
      clearTimeout(first);
      window.removeEventListener("focus", onFocus);
      clearInterval(t);
    };
  }, [load, mode]);

  const refresh = async () => {
    setRefreshing(true);
    await load(true);
    setRefreshing(false);
  };

  const toggleCalendar = async (c: CalendarInfo) => {
    if (!settings) return;
    const hidden = c.hidden ? settings.hidden_calendars.filter((k) => k !== c.key) : [...settings.hidden_calendars, c.key];
    setCalendars((cs) => cs.map((x) => (x.key === c.key ? { ...x, hidden: !c.hidden } : x)));
    try {
      setSettings(await googleApi.saveSettings({ hidden_calendars: hidden }));
      load();
    } catch (e) {
      toast.error("Couldn't save", { description: (e as Error).message });
    }
  };

  const events = useMemo(() => data?.events ?? [], [data]);
  const ws = settings?.work_start ?? 9;
  const we = settings?.work_end ?? 22;
  const fromHour = Math.max(0, Math.min(7, Math.floor(ws), ...events.filter((e) => !e.all_day).map((e) => new Date(e.start).getHours())));
  const isThisWeek = offset === 0;
  const weekLast = addDays(weekStart, 6);
  const md = (d: Date) => d.toLocaleDateString([], { month: "short", day: "numeric" });
  const rangeLabel =
    weekStart.getMonth() === weekLast.getMonth() ? `${md(weekStart)} – ${weekLast.getDate()}, ${weekLast.getFullYear()}` : `${md(weekStart)} – ${md(weekLast)}, ${weekLast.getFullYear()}`;

  const busyHours = useMemo(() => {
    const iv = events
      .filter((e) => e.busy && !e.all_day)
      .map((e) => [Date.parse(e.start), Date.parse(e.end)] as [number, number])
      .sort((a, b) => a[0] - b[0]);
    let total = 0, curS = -1, curE = -1;
    for (const [s, e] of iv) {
      if (s > curE) {
        if (curE > curS) total += curE - curS;
        curS = s;
        curE = e;
      } else curE = Math.max(curE, e);
    }
    if (curE > curS) total += curE - curS;
    return total / 3600_000;
  }, [events]);

  return (
    <Page className="max-w-7xl">
      <PageHeader
        eyebrow="Google"
        title="Calendar"
        description={state === "ready" ? `${rangeLabel} · ${events.filter((e) => !e.all_day).length} events · ~${busyHours.toFixed(1)}h busy` : "Your Google Calendars, every account in one week."}
        actions={
          state === "ready" && (
            <>
              <div className="flex items-center rounded-lg border border-white/[0.08]">
                <button type="button" aria-label="Previous week" onClick={() => setOffset((o) => o - 1)} className="px-2 py-1.5 text-white/55 hover:text-white">
                  <ChevronLeft className="size-4" />
                </button>
                <button
                  type="button"
                  onClick={() => setOffset(0)}
                  className={cn("border-x border-white/[0.08] px-2.5 py-1 text-[12px]", isThisWeek ? "text-white/40" : "text-white/80 hover:text-white")}
                >
                  Today
                </button>
                <button type="button" aria-label="Next week" onClick={() => setOffset((o) => o + 1)} className="px-2 py-1.5 text-white/55 hover:text-white">
                  <ChevronRight className="size-4" />
                </button>
              </div>
              <button
                type="button"
                onClick={refresh}
                aria-label="Refresh"
                className="rounded-lg border border-white/[0.08] p-1.5 text-white/55 hover:border-white/15 hover:text-white"
              >
                <RefreshCw className={cn("size-4", refreshing && "animate-spin")} />
              </button>
            </>
          )
        }
      />

      {state === "loading" && <div className="panel h-[560px] animate-pulse" />}
      {state === "offline" && (
        <div className="panel p-6 text-sm text-white/50">Can&apos;t load your calendar{error ? ` (${error})` : ""}. Is the TanayOS backend running on :4200?</div>
      )}
      {state === "no-accounts" && (
        <div className="panel flex flex-col items-center gap-3 px-6 py-14 text-center">
          <div className="grid size-11 place-items-center rounded-full bg-[#7c9cff]/15">
            <CalendarDays className="size-5 text-[#9db2ff]" />
          </div>
          <div className="text-[15px] text-white/85">Connect Google Calendar</div>
          <p className="max-w-sm text-[12.5px] text-white/45">
            Add your Google account(s) with Calendar ticked. TanayOS reads every calendar you have, and only changes things after you confirm.
          </p>
          <Link href="/integrations" className="rounded-lg bg-[#7c9cff] px-3 py-1.5 text-[12.5px] font-medium text-black">
            Open Integrations
          </Link>
        </div>
      )}

      {state === "ready" && (
        <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_288px]">
          <div className="min-w-0 space-y-3">
            {data && data.errors.length > 0 && (
              <div className="flex items-start gap-2 rounded-lg border border-amber-300/20 bg-amber-300/[0.04] px-3 py-2 text-[12px] text-amber-100/75">
                <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-amber-300/80" />
                <span>
                  {data.errors.map((e) => `${e.account ?? ""}${e.calendar ? ` · ${e.calendar}` : ""}: ${e.error}`).join(" · ")} —{" "}
                  <Link href="/integrations" className="underline">
                    reconnect
                  </Link>
                </span>
              </div>
            )}
            <WeekGrid
              days={days}
              events={events}
              now={now}
              fromHour={fromHour}
              toHour={24}
              workStart={ws}
              workEnd={we}
              slots={slots}
              selectedKey={selected?.key}
              onSelect={(e) => setSelected(e)}
              onSlot={async (s) => {
                try {
                  setPending(await proposeSlot(s, findTitle));
                } catch (err) {
                  toast.error("Couldn't prepare that", { description: (err as Error).message });
                }
              }}
            />
          </div>
          <div className="space-y-4">
            <AnimatePresence mode="wait">
              {selected && (
                <EventPanel
                  key={selected.key}
                  event={selected}
                  onClose={() => setSelected(null)}
                  onChanged={() => {
                    setSelected(null);
                    load(true);
                  }}
                />
              )}
            </AnimatePresence>
            <FindTime
              viewStart={weekStart}
              viewEnd={weekEnd}
              slots={slots}
              setSlots={setSlots}
              pending={pending}
              setPending={setPending}
              title={findTitle}
              setTitle={setFindTitle}
              onCreated={() => load(true)}
            />
            <Legend calendars={calendars} onToggle={toggleCalendar} />
            {settings && <HoursSetting settings={settings} onSaved={(s) => setSettings(s)} />}
          </div>
        </div>
      )}
    </Page>
  );
}

function Legend({ calendars, onToggle }: { calendars: CalendarInfo[]; onToggle: (c: CalendarInfo) => void }) {
  const byAccount = useMemo(() => {
    const m = new Map<string, CalendarInfo[]>();
    for (const c of calendars) m.set(c.account, [...(m.get(c.account) ?? []), c]);
    return [...m.entries()];
  }, [calendars]);
  if (!calendars.length) return null;
  return (
    <div className="panel space-y-3 p-4">
      <h2 className="label">Calendars</h2>
      {byAccount.map(([account, cals]) => (
        <div key={account} className="space-y-1">
          <div className="truncate text-[11px] text-white/35">{account}</div>
          {cals.map((c) => (
            <button
              key={c.key}
              type="button"
              onClick={() => onToggle(c)}
              className={cn("flex w-full items-center gap-2 rounded-md px-1.5 py-1 text-left text-[12.5px] hover:bg-white/[0.03]", c.hidden ? "text-white/30" : "text-white/75")}
              title={c.hidden ? "Hidden — click to show (also excluded from chat answers and Find time)" : "Click to hide"}
            >
              <span
                className="size-3 shrink-0 rounded-[4px] border"
                style={{ background: c.hidden ? "transparent" : c.color, borderColor: c.color }}
              />
              <span className="truncate">{c.summary}</span>
              {!c.writable && <span className="ml-auto font-mono text-[9.5px] text-white/25">read-only</span>}
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}

const fmtHour = (h: number) => {
  const hh = Math.floor(h), mm = Math.round((h - hh) * 60);
  if (hh === 24 || hh === 0) return "12 AM";
  return `${hh % 12 || 12}${mm ? `:${String(mm).padStart(2, "0")}` : ""} ${hh < 12 ? "AM" : "PM"}`;
};

function HoursSetting({ settings, onSaved }: { settings: CalSettings; onSaved: (s: CalSettings) => void }) {
  const save = async (patch: Partial<CalSettings>) => {
    try {
      onSaved(await googleApi.saveSettings(patch));
    } catch (e) {
      toast.error("Couldn't save working hours", { description: (e as Error).message });
    }
  };
  const opts = Array.from({ length: 25 }, (_, h) => h);
  const sel = "rounded-md border border-white/[0.08] bg-[#0c0e13] px-1.5 py-1 text-[12px] text-white/80 outline-none";
  return (
    <div className="panel space-y-2 p-4">
      <div className="flex items-center gap-1.5">
        <Clock className="size-3.5 text-white/40" />
        <h2 className="label">Working hours</h2>
      </div>
      <div className="flex items-center gap-2 text-[12px] text-white/50">
        <select className={sel} value={Math.floor(settings.work_start)} onChange={(e) => save({ work_start: Number(e.target.value) })}>
          {opts.slice(0, 24).map((h) => (
            <option key={h} value={h} disabled={h >= settings.work_end}>
              {fmtHour(h)}
            </option>
          ))}
        </select>
        to
        <select className={sel} value={Math.ceil(settings.work_end)} onChange={(e) => save({ work_end: Number(e.target.value) })}>
          {opts.slice(1).map((h) => (
            <option key={h} value={h} disabled={h <= settings.work_start}>
              {h === 24 ? "Midnight" : fmtHour(h)}
            </option>
          ))}
        </select>
      </div>
      <p className="text-[11px] text-white/35">Find time and “find N hours for …” in chat only suggest slots inside these hours.</p>
    </div>
  );
}
