"use client";

// Integrations → School: Brightspace calendar feed (secret iCal link, stored in the Keychain), Gradescope via the
// TanayOS extension (syncs whenever you open Gradescope), reminder times, optional Todoist push.
// TanayOS never asks for your Purdue or Gradescope password.

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { BellRing, CalendarClock, ExternalLink, Link2, Loader2, Lock, RefreshCw, Trash2, X } from "lucide-react";
import { toast } from "sonner";
import { Section } from "@/components/common/page";
import { cn } from "@/lib/utils";
import { ago, courseColor, displayCourse, hoursLabel, schoolApi, type SchoolStatus } from "../school/school-api";

const PRESETS = [168, 72, 48, 24, 12, 6, 3, 1];

function Toggle({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={() => onChange(!on)}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors",
        on ? "border-emerald-400/40 bg-emerald-500/30" : "border-white/[0.1] bg-white/[0.05]",
      )}
    >
      <span
        className={cn(
          "inline-block size-3.5 rounded-full bg-white shadow transition-transform",
          on ? "translate-x-[18px]" : "translate-x-[3px] bg-white/60",
        )}
      />
    </button>
  );
}

const btn =
  "inline-flex h-7 items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 text-[12px] text-white/70 hover:bg-white/[0.05] hover:text-white disabled:opacity-40";

export function SchoolCard() {
  const [st, setSt] = useState<SchoolStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [url, setUrl] = useState("");
  const [saving, setSaving] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [showSteps, setShowSteps] = useState(false);
  const [custom, setCustom] = useState("");

  const load = useCallback(async () => {
    try {
      setSt(await schoolApi.status());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "offline");
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state is only set after the fetch resolves
    void load();
    const t = setInterval(() => void load(), 60_000); // picks up Gradescope syncs from the extension
    return () => clearInterval(t);
  }, [load]);

  const connect = async () => {
    if (!url.trim()) return;
    setSaving(true);
    try {
      const s = await schoolApi.setIcal(url.trim());
      setSt(s);
      setUrl("");
      toast.success(`Brightspace connected — ${s.brightspace.count} deadlines`);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Couldn't save the link");
    } finally {
      setSaving(false);
    }
  };

  const syncNow = async () => {
    setSyncing(true);
    try {
      const s = await schoolApi.syncBrightspace();
      setSt(s);
      if (s.brightspace.ok === false) toast.error(`Brightspace sync failed: ${s.brightspace.error}`);
      else toast.success(`Brightspace synced — ${s.brightspace.count} deadlines`);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Sync failed");
    } finally {
      setSyncing(false);
    }
  };

  const disconnect = async () => {
    if (!window.confirm("Remove the Brightspace calendar link and its deadlines from TanayOS?")) return;
    try {
      setSt(await schoolApi.removeIcal());
      toast.success("Brightspace disconnected");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Couldn't disconnect");
    }
  };

  const save = async (patch: Partial<SchoolStatus["settings"]>) => {
    if (!st) return;
    const prev = st;
    setSt({ ...st, settings: { ...st.settings, ...patch } });
    try {
      const settings = await schoolApi.settings(patch);
      setSt((cur) => (cur ? { ...cur, settings } : cur));
    } catch (e) {
      setSt(prev);
      toast.error(`Couldn't save: ${e instanceof Error ? e.message : "error"}`);
    }
  };

  const hours = st?.settings.reminders_hours || [];
  const toggleHour = (h: number) => {
    const next = hours.includes(h) ? hours.filter((x) => x !== h) : [...hours, h].sort((a, b) => b - a);
    if (next.length > 6) {
      toast.error("At most 6 reminder times");
      return;
    }
    void save({ reminders_hours: next });
  };
  const addCustom = () => {
    const v = Number(custom);
    if (!Number.isFinite(v) || v <= 0 || v > 336) {
      toast.error("Enter hours between 0 and 336");
      return;
    }
    setCustom("");
    if (!hours.includes(v)) toggleHour(v);
  };

  const bs = st?.brightspace;
  const gs = st?.gradescope;

  return (
    <Section
      title="School · Brightspace & Gradescope"
      right={
        <div className="flex items-center gap-2">
          <span className="inline-flex items-center gap-1 rounded-full border border-white/[0.08] px-2 py-0.5 text-[10.5px] text-white/50">
            <Lock className="size-3" /> no passwords
          </span>
          <Link href="/deadlines" className={btn}>
            <CalendarClock className="size-3.5" /> Deadlines
          </Link>
        </div>
      }
    >
      {error && !st && (
        <p className="text-[12.5px] text-white/40">Orchestrator offline — school status unavailable ({error}).</p>
      )}
      {st && (
        <div className="space-y-6">
          {/* ---------------- Brightspace */}
          <div className="space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span
                  className={cn(
                    "size-2 rounded-full",
                    bs?.configured ? (bs.ok === false ? "bg-red-400" : "bg-emerald-400") : "bg-white/20",
                  )}
                />
                <h3 className="text-[13px] font-medium text-white/85">Brightspace calendar</h3>
                {bs?.configured && (
                  <span className="text-[11.5px] text-white/40">
                    {bs.count} deadlines · synced {ago(bs.last_sync)} · every 30 min
                  </span>
                )}
              </div>
              {bs?.configured && (
                <div className="flex items-center gap-1.5">
                  <button type="button" className={btn} onClick={() => void syncNow()} disabled={syncing}>
                    {syncing ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />} Sync
                    now
                  </button>
                  <button type="button" className={btn} onClick={() => void disconnect()} title="Disconnect">
                    <Trash2 className="size-3.5" />
                  </button>
                </div>
              )}
            </div>

            {bs?.configured && bs.ok === false && bs.error && (
              <p className="rounded-lg border border-red-400/20 bg-red-500/[0.07] px-3 py-2 text-[12px] text-red-200/90">
                Last sync failed: {bs.error}. If you reset the link in Brightspace, paste the new one below.
              </p>
            )}
            {bs?.configured && (
              <p className="text-[12px] text-white/40">
                Link saved in your Keychain: <span className="font-mono text-white/55">{bs.url_hint}</span>
                {!bs.host_ok && " (not a brightspace.com link — double-check it)"}
              </p>
            )}

            <div className="flex gap-2">
              <input
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && void connect()}
                type="url"
                spellCheck={false}
                autoComplete="off"
                placeholder={
                  bs?.configured
                    ? "Paste a new link to replace it…"
                    : "https://purdue.brightspace.com/d2l/le/calendar/feed/user/feed.ics?token=…"
                }
                className="h-8 min-w-0 flex-1 rounded-lg border border-white/[0.08] bg-white/[0.03] px-2.5 font-mono text-[12px] text-white/85 outline-none placeholder:text-white/25 focus:border-white/20"
              />
              <button
                type="button"
                onClick={() => void connect()}
                disabled={saving || !url.trim()}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-white/90 px-3 text-[12px] font-medium text-black hover:bg-white disabled:opacity-40"
              >
                {saving ? <Loader2 className="size-3.5 animate-spin" /> : <Link2 className="size-3.5" />}
                {bs?.configured ? "Replace" : "Connect"}
              </button>
            </div>

            <button
              type="button"
              onClick={() => setShowSteps((v) => !v)}
              className="text-[12px] text-white/45 underline-offset-2 hover:text-white/75 hover:underline"
            >
              {showSteps || !bs?.configured ? "Where do I find this link?" : "Show steps"}
            </button>
            {(showSteps || !bs?.configured) && (
              <ol className="list-decimal space-y-1 rounded-lg border border-white/[0.06] bg-white/[0.02] py-2.5 pr-3 pl-8 text-[12.5px] text-white/60">
                <li>
                  Open{" "}
                  <a
                    href="https://purdue.brightspace.com/d2l/home"
                    target="_blank"
                    rel="noreferrer"
                    className="text-sky-300/90 hover:underline"
                  >
                    purdue.brightspace.com
                  </a>{" "}
                  and go to the Calendar (Calendar widget on the homepage → “Go to Calendar”).
                </li>
                <li>
                  Pick <b className="text-white/80">All Courses</b> in the course dropdown at the top so every class is
                  included.
                </li>
                <li>
                  Click <b className="text-white/80">Subscribe</b> (next to the date range), keep “All Courses”, and copy
                  the link that appears.
                </li>
                <li>Paste it above and click Connect. TanayOS checks it before saving.</li>
              </ol>
            )}
            <p className="text-[11.5px] text-white/35">
              The link is private and read-only. It shows your calendar but can&apos;t log in or submit anything. It
              lives in your macOS Keychain and is never shown in full again. Reset it in Brightspace if it leaks.
            </p>
          </div>

          {/* ---------------- Gradescope */}
          <div className="space-y-2.5 border-t border-white/[0.06] pt-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className={cn("size-2 rounded-full", gs?.last_sync ? "bg-emerald-400" : "bg-white/20")} />
                <h3 className="text-[13px] font-medium text-white/85">Gradescope</h3>
                <span className="text-[11.5px] text-white/40">
                  {gs?.last_sync ? `${gs.count} assignments · last sync ${ago(gs.last_sync)}` : "never synced"}
                </span>
              </div>
              <a href="https://www.gradescope.com/" target="_blank" rel="noreferrer" className={btn}>
                <ExternalLink className="size-3.5" /> Open Gradescope to sync
              </a>
            </div>
            <p className="text-[12.5px] text-white/50">
              The TanayOS Chrome extension reads your assignment list (name, due date, submitted or not) whenever you
              open Gradescope while logged in, and sends it only to TanayOS on this Mac. Opening the dashboard syncs all
              current-term courses (at most every 20 min). Submitted assignments get no reminders. The extension badge
              on Gradescope tabs shows how long ago the last sync was.
            </p>
            {!gs?.last_sync && (
              <p className="text-[12px] text-white/40">
                First time? Reload the extension in <span className="font-mono">chrome://extensions</span> (it needs the
                new Gradescope permission), then open Gradescope.
              </p>
            )}
            {!!gs?.courses?.length && (
              <div className="flex flex-wrap gap-1.5">
                {gs.courses.map((c) => (
                  <span
                    key={c.id}
                    title={`${c.name}${c.term ? ` · ${c.term}` : ""}${c.synced_at ? ` · synced ${ago(c.synced_at)}` : " · not read yet"}`}
                    className={cn(
                      "rounded-full border px-2 py-0.5 text-[11px]",
                      courseColor(c.code).chip,
                      !c.synced_at && "opacity-50",
                    )}
                  >
                    {displayCourse(c.code) || c.name}
                  </span>
                ))}
              </div>
            )}
          </div>

          {/* ---------------- Reminders */}
          <div className="space-y-3 border-t border-white/[0.06] pt-5">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <BellRing className="size-3.5 text-white/50" />
                <h3 className="text-[13px] font-medium text-white/85">Reminders</h3>
                <span className="text-[11.5px] text-white/40">macOS notifications for unsubmitted deadlines</span>
              </div>
              <Toggle
                on={st.settings.notifications}
                onChange={(v) => void save({ notifications: v })}
                label="Deadline notifications"
              />
            </div>
            <div className={cn("flex flex-wrap items-center gap-1.5", !st.settings.notifications && "opacity-40")}>
              {[...new Set([...PRESETS, ...hours])]
                .sort((a, b) => b - a)
                .map((h) => {
                  const on = hours.includes(h);
                  return (
                    <button
                      key={h}
                      type="button"
                      onClick={() => toggleHour(h)}
                      disabled={!st.settings.notifications}
                      className={cn(
                        "inline-flex h-7 items-center gap-1 rounded-full border px-2.5 text-[12px] transition-colors",
                        on
                          ? "border-sky-400/40 bg-sky-500/15 text-sky-200"
                          : "border-white/[0.08] text-white/45 hover:text-white/75",
                      )}
                    >
                      {hoursLabel(h)} before
                      {on && !PRESETS.includes(h) && <X className="size-3" />}
                    </button>
                  );
                })}
              <span className="ml-1 inline-flex items-center gap-1">
                <input
                  value={custom}
                  onChange={(e) => setCustom(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && addCustom()}
                  inputMode="decimal"
                  placeholder="hrs"
                  disabled={!st.settings.notifications}
                  className="h-7 w-14 rounded-lg border border-white/[0.08] bg-white/[0.03] px-2 text-[12px] text-white/80 outline-none placeholder:text-white/25"
                />
                <button type="button" className={btn} onClick={addCustom} disabled={!st.settings.notifications}>
                  Add
                </button>
              </span>
            </div>
            <p className="text-[11.5px] text-white/35">
              Each reminder fires once (remembered across restarts). If TanayOS was off, you get only the most urgent
              one. Mark Brightspace-only items done on the Deadlines page to silence them.
            </p>

            <div className="flex items-center justify-between gap-3 pt-1">
              <div className="min-w-0">
                <div className="text-[13px] text-white/80">Add deadlines to Todoist</div>
                <div className="text-[11.5px] text-white/40">
                  {st.todoist_available
                    ? "One task per upcoming unsubmitted deadline (next 30 days), labelled “school” + the course."
                    : "Connect Todoist on its card first."}
                </div>
              </div>
              <Toggle on={st.settings.todoist} onChange={(v) => void save({ todoist: v })} label="Push to Todoist" />
            </div>
          </div>
        </div>
      )}
    </Section>
  );
}
