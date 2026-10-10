"use client";

// "Find time": duration + what it's for + when → free slots (respecting every connected calendar and your
// working hours). Pick one → a pending "create" you confirm. Slots also show as ghost blocks on the grid.

import { useState } from "react";
import { Loader2, Search, Sparkles } from "lucide-react";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { googleApi, type Proposal, type Slot } from "./api";
import { ProposalCard } from "./proposal-card";
import { addDays, startOfDay } from "./week-grid";

const DURATIONS = [30, 60, 90, 120, 180];
const RANGES = [
  { id: "today", label: "Today" },
  { id: "tomorrow", label: "Tomorrow" },
  { id: "week", label: "Next 7 days" },
  { id: "shown", label: "This view" },
] as const;
type RangeId = (typeof RANGES)[number]["id"];

const fmtDur = (m: number) => (m < 60 ? `${m}m` : m % 60 ? `${Math.floor(m / 60)}h${m % 60}` : `${m / 60}h`);

export function FindTime({
  viewStart,
  viewEnd,
  slots,
  setSlots,
  pending,
  setPending,
  title,
  setTitle,
  onCreated,
}: {
  viewStart: Date;
  viewEnd: Date;
  slots: Slot[];
  setSlots: (s: Slot[]) => void;
  pending: Proposal | null;
  setPending: (p: Proposal | null) => void;
  title: string;
  setTitle: (t: string) => void;
  onCreated: () => void;
}) {
  const [minutes, setMinutes] = useState(120);
  const [range, setRange] = useState<RangeId>("week");
  const [loading, setLoading] = useState(false);
  const [searched, setSearched] = useState(false);

  const search = async () => {
    const today = startOfDay(new Date());
    const [s, e] =
      range === "today" ? [today, addDays(today, 1)] : range === "tomorrow" ? [addDays(today, 1), addDays(today, 2)] : range === "week" ? [today, addDays(today, 7)] : [viewStart, viewEnd];
    setLoading(true);
    setPending(null);
    try {
      const r = await googleApi.findTime({ duration_minutes: minutes, start: s.toISOString(), end: e.toISOString(), max_slots: 6 });
      setSlots(r.slots);
      setSearched(true);
    } catch (err) {
      toast.error("Couldn't search your calendar", { description: (err as Error).message });
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="panel space-y-3 p-4">
      <div className="flex items-center gap-2">
        <Sparkles className="size-3.5 text-[#9db2ff]" />
        <h2 className="label">Find time</h2>
      </div>
      <input
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && search()}
        placeholder="What for? e.g. Pantheon lesson prep"
        className="h-8 w-full rounded-lg border border-white/[0.08] bg-white/[0.03] px-2.5 text-[12.5px] text-white/85 outline-none placeholder:text-white/25 focus:border-[#7c9cff]/50"
      />
      <div className="flex flex-wrap gap-1">
        {DURATIONS.map((m) => (
          <button
            key={m}
            type="button"
            onClick={() => setMinutes(m)}
            className={cn(
              "rounded-md border px-2 py-1 font-mono text-[11px]",
              m === minutes ? "border-[#7c9cff]/45 bg-[#7c9cff]/15 text-white" : "border-white/[0.07] text-white/45 hover:text-white/75",
            )}
          >
            {fmtDur(m)}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap gap-1">
        {RANGES.map((r) => (
          <button
            key={r.id}
            type="button"
            onClick={() => setRange(r.id)}
            className={cn(
              "rounded-md border px-2 py-1 text-[11.5px]",
              r.id === range ? "border-white/20 bg-white/[0.06] text-white/90" : "border-white/[0.06] text-white/40 hover:text-white/70",
            )}
          >
            {r.label}
          </button>
        ))}
      </div>
      <button
        type="button"
        onClick={search}
        disabled={loading}
        className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-[#7c9cff] py-1.5 text-[12.5px] font-medium text-black disabled:opacity-60"
      >
        {loading ? <Loader2 className="size-3.5 animate-spin" /> : <Search className="size-3.5" />} Find {fmtDur(minutes)}
      </button>

      {pending ? (
        <ProposalCard
          proposal={pending}
          onDone={() => {
            setPending(null);
            setSlots([]);
            setSearched(false);
            onCreated();
          }}
          onDismiss={() => setPending(null)}
        />
      ) : (
        searched && (
          <div className="space-y-1">
            {slots.length === 0 ? (
              <p className="text-[12px] text-white/40">No free {fmtDur(minutes)} in your working hours for that range.</p>
            ) : (
              slots.map((s, i) => <SlotRow key={s.start} slot={s} i={i} title={title} onPending={setPending} />)
            )}
          </div>
        )
      )}
    </div>
  );
}

export function SlotRow({ slot, i, title, onPending }: { slot: Slot; i: number; title: string; onPending: (p: Proposal) => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="flex items-center justify-between gap-2 rounded-md border border-white/[0.05] px-2.5 py-1.5">
      <span className="text-[12px] text-white/70">
        <span className="mr-1.5 font-mono text-[10px] text-white/30">{i + 1}</span>
        {slot.label}
      </span>
      <button
        type="button"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          try {
            onPending(await proposeSlot(slot, title));
          } catch (err) {
            toast.error("Couldn't prepare that", { description: (err as Error).message });
          } finally {
            setBusy(false);
          }
        }}
        className="rounded-md border border-[#7c9cff]/35 px-2 py-0.5 text-[11px] text-[#c8d4ff] hover:bg-[#7c9cff]/15 disabled:opacity-50"
      >
        {busy ? "…" : "Block"}
      </button>
    </div>
  );
}

export const proposeSlot = (slot: Slot, title: string) =>
  googleApi.propose({ action: "create", event: { title: title.trim() || "Focus time", start: slot.start, end: slot.end } });
