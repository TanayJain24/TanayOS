"use client";

// Details for a clicked event + two-step Reschedule / Delete (a proposal you confirm).

import { useState } from "react";
import { motion } from "framer-motion";
import { CalendarClock, ExternalLink, Loader2, MapPin, Repeat, Trash2, Users, Video, X } from "lucide-react";
import { toast } from "sonner";
import { googleApi, type CalEvent, type Proposal } from "./api";
import { ProposalCard } from "./proposal-card";
import { clock } from "./week-grid";

const pad = (n: number) => String(n).padStart(2, "0");
/** value for <input type="datetime-local"> in local time */
const toLocalInput = (iso: string) => {
  const d = new Date(iso);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

export function EventPanel({ event, onClose, onChanged }: { event: CalEvent; onClose: () => void; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const [start, setStart] = useState(toLocalInput(event.start));
  const [end, setEnd] = useState(toLocalInput(event.end));
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [busy, setBusy] = useState(false);

  const s = new Date(event.start), e = new Date(event.end);
  const when = event.all_day
    ? s.toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" }) + " · all day"
    : `${s.toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" })} · ${clock(s)}–${clock(e)}`;

  const propose = async (action: "update" | "delete") => {
    setBusy(true);
    try {
      const p = await googleApi.propose({
        action,
        account: event.account,
        calendar_id: event.calendar_id,
        event_id: event.id,
        ...(action === "update" ? { event: { start: new Date(start).toISOString(), end: new Date(end).toISOString() } } : {}),
      });
      setProposal(p);
    } catch (err) {
      toast.error("Couldn't prepare that change", { description: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  return (
    <motion.aside
      initial={{ opacity: 0, x: 12 }}
      animate={{ opacity: 1, x: 0 }}
      exit={{ opacity: 0, x: 12 }}
      className="panel relative space-y-3 p-4"
      style={{ boxShadow: `inset 0 2px 0 ${event.color}` }}
    >
      <button type="button" onClick={onClose} aria-label="Close" className="absolute top-3 right-3 text-white/35 hover:text-white/80">
        <X className="size-4" />
      </button>
      <div className="pr-6">
        <div className="flex items-center gap-1.5 text-[11px] text-white/45">
          <span className="size-2 rounded-full" style={{ background: event.color }} />
          {event.calendar}
          <span className="text-white/25">·</span>
          <span className="truncate">{event.account}</span>
        </div>
        <h3 className={`mt-1 text-[15px] font-medium text-white ${event.response === "declined" ? "line-through opacity-60" : ""}`}>{event.title}</h3>
        <div className="mt-0.5 text-[12.5px] text-white/60">{when}</div>
      </div>
      <div className="space-y-1.5 text-[12px] text-white/55">
        {event.location && (
          <div className="flex items-start gap-1.5">
            <MapPin className="mt-0.5 size-3.5 shrink-0 text-white/35" /> {event.location}
          </div>
        )}
        {event.meet_link && (
          <a href={event.meet_link} target="_blank" rel="noreferrer" className="flex items-center gap-1.5 text-[#9db2ff] hover:underline">
            <Video className="size-3.5" /> Join video call
          </a>
        )}
        {event.attendees > 0 && (
          <div className="flex items-center gap-1.5">
            <Users className="size-3.5 text-white/35" /> {event.attendees} guest{event.attendees === 1 ? "" : "s"}
            {event.response && <span className="text-white/35">· you: {event.response.replace("needsAction", "not answered")}</span>}
          </div>
        )}
        {event.recurring && (
          <div className="flex items-center gap-1.5">
            <Repeat className="size-3.5 text-white/35" /> Repeating — changes here affect only this occurrence
          </div>
        )}
        {!event.busy && <div className="text-white/40">Shows as free (doesn&apos;t block Find time)</div>}
        {event.description && <p className="max-h-32 overflow-y-auto rounded-md bg-white/[0.02] p-2 text-[11.5px] whitespace-pre-wrap text-white/50">{event.description}</p>}
        {event.html_link && (
          <a href={event.html_link} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-white/45 hover:text-white/80">
            Open in Google Calendar <ExternalLink className="size-3" />
          </a>
        )}
      </div>

      {proposal ? (
        <ProposalCard
          proposal={proposal}
          onDone={() => {
            setProposal(null);
            onChanged();
            if (proposal.action === "delete") onClose();
            setEditing(false);
          }}
          onDismiss={() => setProposal(null)}
        />
      ) : !event.writable ? (
        <p className="text-[11.5px] text-white/35">Read-only calendar — you can&apos;t change this event from here.</p>
      ) : editing ? (
        <div className="space-y-2 rounded-lg border border-white/[0.06] p-2.5">
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="label">Start</span>
              <input
                type="datetime-local"
                value={start}
                onChange={(ev) => {
                  const dur = new Date(end).getTime() - new Date(start).getTime();
                  setStart(ev.target.value);
                  if (ev.target.value && dur > 0) setEnd(toLocalInput(new Date(new Date(ev.target.value).getTime() + dur).toISOString()));
                }}
                className="h-8 w-full rounded-md border border-white/[0.08] bg-white/[0.03] px-2 text-[12px] text-white/85 [color-scheme:dark] outline-none focus:border-[#7c9cff]/50"
              />
            </label>
            <label className="space-y-1">
              <span className="label">End</span>
              <input
                type="datetime-local"
                value={end}
                onChange={(ev) => setEnd(ev.target.value)}
                className="h-8 w-full rounded-md border border-white/[0.08] bg-white/[0.03] px-2 text-[12px] text-white/85 [color-scheme:dark] outline-none focus:border-[#7c9cff]/50"
              />
            </label>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => propose("update")}
              className="flex items-center gap-1.5 rounded-lg bg-[#7c9cff] px-3 py-1.5 text-[12px] font-medium text-black disabled:opacity-50"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />} Preview change
            </button>
            <button type="button" onClick={() => setEditing(false)} className="px-2 text-[12px] text-white/45 hover:text-white/80">
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <div className="flex gap-2">
          {!event.all_day && (
            <button
              type="button"
              onClick={() => setEditing(true)}
              className="flex items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 py-1.5 text-[12px] text-white/65 hover:border-white/15 hover:text-white"
            >
              <CalendarClock className="size-3.5" /> Reschedule
            </button>
          )}
          <button
            type="button"
            disabled={busy}
            onClick={() => propose("delete")}
            className="flex items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 py-1.5 text-[12px] text-white/55 hover:border-red-400/30 hover:text-red-300 disabled:opacity-50"
          >
            <Trash2 className="size-3.5" /> Delete…
          </button>
        </div>
      )}
    </motion.aside>
  );
}
