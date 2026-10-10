"use client";

// Integrations → Todoist: API token (Keychain), sync options, TanayOS → Todoist project mapping, last sync, and
// Claude ship-report blockers offered as tasks. Backend: /api/integrations/todoist/* (integrations/todoist.py).

import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, CircleAlert, ExternalLink, KeyRound, ListChecks, RefreshCw, Stethoscope } from "lucide-react";
import { toast } from "sonner";
import { Section } from "@/components/common/page";
import { relTime } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";
import {
  todoistApi,
  type ReportOffer,
  type SyncMode,
  type TodoistProject,
  type TodoistSettings,
  type TodoistStatus,
} from "../todoist/api";
import { MappingTable, ReportOffers, SmallButton, Switch } from "../todoist/parts";

const TOKEN_URL = "https://app.todoist.com/app/settings/integrations/developer";

const MODES: { id: SyncMode; label: string; hint: string }[] = [
  { id: "remind", label: "Chat reminders", hint: "Only “remind me…” / “add … to todoist” from chat" },
  { id: "all", label: "All tasks", hint: "Every new TanayOS task also goes to Todoist" },
  { id: "off", label: "Off", hint: "Nothing is mirrored automatically" },
];

const TOGGLES: { id: keyof TodoistSettings; label: string; hint: string }[] = [
  { id: "complete_two_way", label: "Two-way completion", hint: "Done in TanayOS ⇄ completed in Todoist (checked every 2 min)" },
  { id: "notify_report_offers", label: "Offer Claude's blockers", hint: "Notify when a ship report has items Claude couldn't fix" },
  { id: "auto_from_report", label: "Auto-add Claude's blockers", hint: "Create the tasks without asking" },
  { id: "auto_map_projects", label: "Auto-create projects", hint: "“TanayOS / <Project>” in Todoist on first use" },
];

export function TodoistCard() {
  const now = useNow();
  const [status, setStatus] = useState<TodoistStatus | null>(null);
  const [offline, setOffline] = useState(false);
  const [projects, setProjects] = useState<TodoistProject[]>([]);
  const [offers, setOffers] = useState<ReportOffer[]>([]);
  const [token, setToken] = useState("");
  const [editingToken, setEditingToken] = useState(false);
  const [busy, setBusy] = useState<"token" | "test" | "sync" | null>(null);

  const loadExtras = useCallback((connected: boolean) => {
    todoistApi.reportOffers().then(setOffers).catch(() => setOffers([]));
    if (connected) todoistApi.projects().then(setProjects).catch(() => setProjects([]));
    else setProjects([]);
  }, []);

  const load = useCallback(() => {
    todoistApi
      .status()
      .then((s) => {
        setStatus(s);
        setOffline(false);
        loadExtras(s.connected);
      })
      .catch(() => setOffline(true));
  }, [loadExtras]);

  useEffect(() => {
    load();
  }, [load]);

  const saveToken = async () => {
    if (!token.trim()) return;
    setBusy("token");
    try {
      const s = await todoistApi.setToken(token.trim());
      setStatus(s);
      setToken("");
      setEditingToken(false);
      loadExtras(true);
      toast.success("Todoist connected", { description: "Token saved to your macOS Keychain." });
    } catch (e) {
      toast.error("Couldn't connect Todoist", { description: String((e as Error).message) });
    } finally {
      setBusy(null);
    }
  };

  const disconnect = async () => {
    try {
      setStatus(await todoistApi.deleteToken());
      setProjects([]);
      toast.message("Todoist disconnected", { description: "Token removed from the Keychain." });
    } catch (e) {
      toast.error("Couldn't disconnect", { description: String((e as Error).message) });
    }
  };

  const test = async () => {
    setBusy("test");
    try {
      const r = await todoistApi.test();
      if (r.ok) toast.success("Todoist works", { description: `${r.detail}${r.due_today != null ? ` · ${r.due_today} due today/overdue` : ""}` });
      else toast.error("Todoist check failed", { description: r.detail });
      load();
    } catch (e) {
      toast.error("Todoist check failed", { description: String((e as Error).message) });
    } finally {
      setBusy(null);
    }
  };

  const syncNow = async () => {
    setBusy("sync");
    try {
      const r = await todoistApi.sync();
      if (r.ok) toast.success("Synced with Todoist", { description: r.detail });
      else toast.error("Sync failed", { description: r.detail });
      load();
    } catch (e) {
      toast.error("Sync failed", { description: String((e as Error).message) });
    } finally {
      setBusy(null);
    }
  };

  const saveSettings = (patch: Partial<TodoistSettings>) => {
    if (!status) return;
    const prev = status;
    setStatus({ ...status, settings: { ...status.settings, ...patch } });
    todoistApi
      .saveSettings(patch)
      .then(setStatus)
      .catch((e) => {
        setStatus(prev);
        toast.error("Couldn't save Todoist settings", { description: String((e as Error).message) });
      });
  };

  const header = (
    <div className="flex items-center gap-2">
      {status?.connected ? (
        <span className="flex items-center gap-1 rounded-full bg-emerald-400/10 px-2 py-0.5 text-[11px] text-emerald-300">
          <CheckCircle2 className="size-3" /> Connected {status.token_hint}
        </span>
      ) : (
        status && <span className="rounded-full bg-white/[0.06] px-2 py-0.5 text-[11px] text-white/45">Not connected</span>
      )}
    </div>
  );

  return (
    <Section title="Todoist" right={header}>
      {offline ? (
        <p className="text-[12.5px] text-white/45">Can&apos;t reach the TanayOS backend for Todoist settings.</p>
      ) : !status ? (
        <p className="text-[12.5px] text-white/35">Loading…</p>
      ) : (
        <div className="space-y-5">
          <div className="flex flex-wrap items-start gap-3">
            <ListChecks className="mt-0.5 size-5 shrink-0 text-[#e44332]" />
            <p className="min-w-0 flex-1 text-[12.5px] text-white/50">
              Say “remind me to … tomorrow at 5pm”, “add … to todoist”, “what&apos;s on my todo list today” or “mark … done” in chat.
              School deadlines, Gmail and Claude&apos;s blockers can land here too. Everything TanayOS adds gets the{" "}
              <code className="rounded bg-white/[0.06] px-1 text-white/70">{status.settings.label}</code> label.
            </p>
          </div>

          {/* token */}
          {!status.connected || editingToken ? (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-2">
                <div className="relative min-w-[240px] flex-1">
                  <KeyRound className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-white/30" />
                  <input
                    type="password"
                    autoComplete="off"
                    spellCheck={false}
                    value={token}
                    onChange={(e) => setToken(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && saveToken()}
                    placeholder="Paste your Todoist API token"
                    aria-label="Todoist API token"
                    className="h-8 w-full rounded-lg border border-white/[0.08] bg-white/[0.03] pr-2 pl-8 font-mono text-[12.5px] text-white/85 outline-none placeholder:font-sans placeholder:text-white/30 focus:border-[#7c9cff]/50"
                  />
                </div>
                <SmallButton tone="primary" disabled={!token.trim() || busy === "token"} onClick={saveToken}>
                  {busy === "token" ? "Checking…" : "Save & connect"}
                </SmallButton>
                {editingToken && <SmallButton onClick={() => setEditingToken(false)}>Cancel</SmallButton>}
              </div>
              <p className="text-[11.5px] text-white/40">
                Find it in{" "}
                <a href={TOKEN_URL} target="_blank" rel="noreferrer" className="inline-flex items-center gap-0.5 text-[#9db3ff] hover:underline">
                  Todoist Settings → Integrations → Developer <ExternalLink className="size-3" />
                </a>
                . It&apos;s verified, then stored only in your macOS Keychain.
              </p>
            </div>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2.5">
              <div className="grid min-w-0 gap-1 text-[12px]">
                <StatusLine label="Token" check={status.token_check} now={now} />
                <StatusLine label="Last sync" check={status.last_sync} now={now} empty="not synced yet" />
                <div className="text-white/35">
                  {status.counts.open} open · {status.counts.total} tracked · {status.counts.linked} linked to TanayOS tasks
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <SmallButton onClick={test} disabled={busy !== null}>
                  <Stethoscope className="size-3.5" /> {busy === "test" ? "Testing…" : "Test"}
                </SmallButton>
                <SmallButton onClick={syncNow} disabled={busy !== null}>
                  <RefreshCw className={cn("size-3.5", busy === "sync" && "animate-spin")} /> Sync now
                </SmallButton>
                <SmallButton onClick={() => setEditingToken(true)}>Change token</SmallButton>
                <SmallButton tone="danger" onClick={disconnect}>
                  Disconnect
                </SmallButton>
              </div>
            </div>
          )}

          {/* Claude blockers */}
          {offers.length > 0 && (
            <div>
              <div className="label mb-2">Claude&apos;s blockers</div>
              <ReportOffers offers={offers} connected={status.connected} onChanged={load} />
            </div>
          )}

          {/* sync options */}
          <div className={cn("space-y-3", !status.connected && "opacity-50")}>
            <div className="label">Sync</div>
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-[12.5px] text-white/65">Send TanayOS tasks to Todoist</span>
              <div role="radiogroup" aria-label="Which TanayOS tasks go to Todoist" className="flex rounded-lg border border-white/[0.08] p-0.5">
                {MODES.map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    role="radio"
                    aria-checked={status.settings.sync_mode === m.id}
                    title={m.hint}
                    onClick={() => saveSettings({ sync_mode: m.id })}
                    className={cn(
                      "rounded-md px-2.5 py-1 text-[12px] transition-colors",
                      status.settings.sync_mode === m.id ? "bg-[#7c9cff]/20 text-white" : "text-white/50 hover:text-white/80",
                    )}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            </div>
            <p className="-mt-1 text-[11.5px] text-white/35">{MODES.find((m) => m.id === status.settings.sync_mode)?.hint}</p>
            <div className="grid gap-2 sm:grid-cols-2">
              {TOGGLES.map((t) => (
                <div key={t.id} className="flex items-center justify-between gap-3 rounded-lg border border-white/[0.05] px-3 py-2">
                  <div className="min-w-0">
                    <div className="text-[12.5px] text-white/75">{t.label}</div>
                    <div className="text-[11px] text-white/35">{t.hint}</div>
                  </div>
                  <Switch on={Boolean(status.settings[t.id])} label={t.label} onChange={(v) => saveSettings({ [t.id]: v } as Partial<TodoistSettings>)} />
                </div>
              ))}
            </div>
          </div>

          {/* project mapping */}
          <div className="space-y-2">
            <div className="label">Project mapping</div>
            <MappingTable status={status} projects={projects} onStatus={setStatus} />
          </div>
        </div>
      )}
    </Section>
  );
}

function StatusLine({
  label,
  check,
  now,
  empty = "not checked yet",
}: {
  label: string;
  check: { at: string; ok: boolean; detail: string } | null;
  now: number;
  empty?: string;
}) {
  if (!check)
    return (
      <div className="text-white/45">
        <span className="text-white/60">{label}:</span> {empty}
      </div>
    );
  return (
    <div className={cn("flex min-w-0 items-center gap-1.5", check.ok ? "text-white/55" : "text-red-300/90")}>
      {check.ok ? <CheckCircle2 className="size-3.5 shrink-0 text-emerald-300" /> : <CircleAlert className="size-3.5 shrink-0" />}
      <span className="text-white/70">{label}:</span>
      <span className="truncate">
        {check.detail} · {relTime(check.at, now)}
      </span>
    </div>
  );
}
