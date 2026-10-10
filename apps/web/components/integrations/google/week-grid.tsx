"use client";

// Week grid: days × hours, events colored by calendar, overlapping events side by side, an all-day row,
// the "now" line on today, and optional ghost slots (Find time results) you can click to block.

import { useEffect, useMemo, useRef } from "react";
import { motion } from "framer-motion";
import { cn } from "@/lib/utils";
import type { CalEvent, Slot } from "./api";

export const HOUR_PX = 44;
const DAY_MS = 86_400_000;

export const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
export const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
export const sameDay = (a: Date, b: Date) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
export const clock = (t: number | Date) => new Date(t).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).replace(":00", "");

interface Placed {
  ev: CalEvent;
  top: number;
  height: number;
  lane: number;
  lanes: number;
  startsBefore: boolean;
}

function layoutDay(events: CalEvent[], day: Date, fromHour: number, toHour: number): Placed[] {
  const lo = day.getTime() + fromHour * 3600_000;
  const hi = day.getTime() + toHour * 3600_000;
  const items = events
    .filter((e) => !e.all_day)
    .map((ev) => ({ ev, s: Date.parse(ev.start), e: Date.parse(ev.end) }))
    .filter((x) => x.s < hi && x.e > lo)
    .sort((a, b) => a.s - b.s || b.e - a.e);
  const out: Placed[] = [];
  let cluster: { item: (typeof items)[number]; lane: number }[] = [];
  let clusterEnd = -Infinity;
  const flush = () => {
    const lanes = Math.max(1, ...cluster.map((c) => c.lane + 1));
    for (const { item, lane } of cluster) {
      const s = Math.max(item.s, lo), e = Math.min(item.e, hi);
      out.push({
        ev: item.ev,
        top: ((s - lo) / 3600_000) * HOUR_PX,
        height: Math.max(18, ((e - s) / 3600_000) * HOUR_PX - 2),
        lane,
        lanes,
        startsBefore: item.s < lo,
      });
    }
    cluster = [];
  };
  for (const item of items) {
    if (cluster.length && item.s >= clusterEnd) {
      flush();
      clusterEnd = -Infinity;
    }
    const laneEnds: number[] = [];
    for (const c of cluster) laneEnds[c.lane] = Math.max(laneEnds[c.lane] ?? -Infinity, c.item.e);
    let lane = laneEnds.findIndex((end) => end <= item.s);
    if (lane < 0) lane = laneEnds.length;
    cluster.push({ item, lane });
    clusterEnd = Math.max(clusterEnd, item.e);
  }
  if (cluster.length) flush();
  return out;
}

export function WeekGrid({
  days,
  events,
  now,
  fromHour,
  toHour,
  workStart,
  workEnd,
  slots = [],
  selectedKey,
  onSelect,
  onSlot,
}: {
  days: Date[];
  events: CalEvent[];
  now: number;
  fromHour: number;
  toHour: number;
  workStart: number;
  workEnd: number;
  slots?: Slot[];
  selectedKey?: string | null;
  onSelect: (e: CalEvent) => void;
  onSlot?: (s: Slot, i: number) => void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const hours = useMemo(() => Array.from({ length: toHour - fromHour }, (_, i) => fromHour + i), [fromHour, toHour]);
  const today = now ? new Date(now) : null;

  // open scrolled to just before the working day (or the earliest event, if one starts sooner)
  const earliest = Math.min(
    workStart,
    ...events.filter((e) => !e.all_day).map((e) => new Date(e.start).getHours() + new Date(e.start).getMinutes() / 60),
  );
  const scrollHour = Math.max(fromHour, earliest - 0.5);
  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = (scrollHour - fromHour) * HOUR_PX;
  }, [scrollHour, fromHour, days[0]?.getTime()]); // eslint-disable-line react-hooks/exhaustive-deps

  const allDay = events.filter((e) => e.all_day);
  const cols = `52px repeat(${days.length}, minmax(0, 1fr))`;

  return (
    <div className="panel overflow-hidden">
      <div className="overflow-x-auto">
        <div className="min-w-[600px]">
          {/* header */}
          <div className="grid border-b border-white/[0.06]" style={{ gridTemplateColumns: cols }}>
            <div />
            {days.map((d) => {
              const isToday = today && sameDay(d, today);
              return (
                <div key={d.toISOString()} className="flex items-baseline gap-1.5 border-l border-white/[0.04] px-2 py-2">
                  <span className={cn("font-mono text-[10px] tracking-[0.14em] uppercase", isToday ? "text-[#9db2ff]" : "text-white/35")}>
                    {d.toLocaleDateString([], { weekday: "short" })}
                  </span>
                  <span
                    className={cn(
                      "grid size-6 place-items-center rounded-full text-[13px]",
                      isToday ? "bg-[#7c9cff] font-medium text-black" : "text-white/75",
                    )}
                  >
                    {d.getDate()}
                  </span>
                </div>
              );
            })}
          </div>
          {/* all-day row */}
          {allDay.length > 0 && (
            <div className="grid border-b border-white/[0.06]" style={{ gridTemplateColumns: cols }}>
              <div className="py-1.5 pr-2 text-right font-mono text-[9.5px] tracking-wider text-white/30 uppercase">all day</div>
              {days.map((d) => {
                const lo = d.getTime(), hi = lo + DAY_MS;
                const list = allDay.filter((e) => Date.parse(e.start) < hi && Date.parse(e.end) > lo);
                return (
                  <div key={d.toISOString()} className="space-y-0.5 border-l border-white/[0.04] p-1">
                    {list.map((e) => (
                      <button
                        key={e.key}
                        type="button"
                        onClick={() => onSelect(e)}
                        className="block w-full truncate rounded px-1.5 py-0.5 text-left text-[11px] text-white/85"
                        style={{ background: `${e.color}33`, boxShadow: `inset 2px 0 0 ${e.color}` }}
                      >
                        {e.title}
                      </button>
                    ))}
                  </div>
                );
              })}
            </div>
          )}
          {/* hours */}
          <div ref={scroller} className="relative max-h-[640px] overflow-y-auto" style={{ scrollbarWidth: "thin" }}>
            <div className="grid" style={{ gridTemplateColumns: cols, height: hours.length * HOUR_PX }}>
              <div className="relative">
                {hours.map((h, i) => (
                  <div key={h} className="absolute right-2 -translate-y-1/2 font-mono text-[10px] text-white/30" style={{ top: i * HOUR_PX }}>
                    {i === 0 ? "" : clock(new Date(2000, 0, 1, h % 24))}
                  </div>
                ))}
              </div>
              {days.map((d) => {
                const isToday = today && sameDay(d, today);
                const placed = layoutDay(events, d, fromHour, toHour);
                const daySlots = slots.map((s, i) => ({ s, i })).filter(({ s }) => sameDay(new Date(s.start), d));
                const nowTop = isToday && today ? ((now - d.getTime()) / 3600_000 - fromHour) * HOUR_PX : null;
                return (
                  <div key={d.toISOString()} className={cn("relative border-l border-white/[0.04]", isToday && "bg-[#7c9cff]/[0.025]")}>
                    {/* hour lines + off-hours shading */}
                    {hours.map((h, i) => (
                      <div
                        key={h}
                        className={cn("absolute inset-x-0 border-t border-white/[0.035]", (h < workStart || h >= workEnd) && "bg-black/25")}
                        style={{ top: i * HOUR_PX, height: HOUR_PX }}
                      />
                    ))}
                    {placed.map((p) => {
                      const e = p.ev;
                      const short = p.height < 34;
                      const selected = selectedKey === e.key;
                      return (
                        <motion.button
                          key={e.key}
                          type="button"
                          layout
                          initial={{ opacity: 0 }}
                          animate={{ opacity: 1 }}
                          onClick={() => onSelect(e)}
                          title={`${e.title} · ${clock(Date.parse(e.start))}–${clock(Date.parse(e.end))} · ${e.calendar}`}
                          className={cn(
                            "absolute overflow-hidden rounded-md px-1.5 text-left transition-[filter] hover:brightness-125",
                            short ? "py-0" : "py-1",
                            !e.busy && "opacity-70",
                            selected && "ring-1 ring-white/60",
                          )}
                          style={{
                            top: p.top + 1,
                            height: p.height,
                            left: `calc(${(p.lane / p.lanes) * 100}% + 2px)`,
                            width: `calc(${100 / p.lanes}% - 4px)`,
                            background: `linear-gradient(180deg, ${e.color}40, ${e.color}26)`,
                            boxShadow: `inset 2px 0 0 ${e.color}`,
                            border: e.busy ? `1px solid ${e.color}30` : `1px dashed ${e.color}80`,
                          }}
                        >
                          <div className={cn("truncate text-[11.5px] leading-tight font-medium text-white/90", e.response === "declined" && "line-through opacity-60")}>
                            {e.title}
                            {short && <span className="ml-1 font-normal text-white/50">{clock(Date.parse(e.start))}</span>}
                          </div>
                          {!short && (
                            <div className="truncate text-[10.5px] text-white/50">
                              {clock(Date.parse(e.start))}–{clock(Date.parse(e.end))}
                              {e.location ? ` · ${e.location}` : ""}
                            </div>
                          )}
                        </motion.button>
                      );
                    })}
                    {daySlots.map(({ s, i }) => {
                      const top = ((Date.parse(s.start) - d.getTime()) / 3600_000 - fromHour) * HOUR_PX;
                      const height = ((Date.parse(s.end) - Date.parse(s.start)) / 3600_000) * HOUR_PX - 2;
                      return (
                        <motion.button
                          key={s.start}
                          type="button"
                          initial={{ opacity: 0, scale: 0.97 }}
                          animate={{ opacity: 1, scale: 1 }}
                          onClick={() => onSlot?.(s, i)}
                          className="absolute inset-x-1 rounded-md border border-dashed border-[#7c9cff]/70 bg-[#7c9cff]/10 px-1.5 py-1 text-left text-[10.5px] text-[#c8d4ff] hover:bg-[#7c9cff]/20"
                          style={{ top: top + 1, height }}
                        >
                          Option {i + 1} · {clock(Date.parse(s.start))}
                        </motion.button>
                      );
                    })}
                    {nowTop !== null && nowTop >= 0 && nowTop <= hours.length * HOUR_PX && (
                      <div className="pointer-events-none absolute inset-x-0 z-10" style={{ top: nowTop }}>
                        <div className="relative h-px bg-[#ff6b6b] shadow-[0_0_8px_#ff6b6b]">
                          <span className="absolute -top-[3px] -left-[3px] size-[7px] rounded-full bg-[#ff6b6b]" />
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
