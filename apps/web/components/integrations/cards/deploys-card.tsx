"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, GitBranch, KeyRound, Pencil, RefreshCw, Rocket, X } from "lucide-react";
import { toast } from "sonner";
import { Section } from "@/components/common/page";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { relTime } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";
import { deploysApi, NOTIFY_TOGGLES, type DeploysStatus, type NotifyKey, type TrackedRepo } from "../deploys/api";

const errText = (err: unknown) => (err instanceof Error ? err.message : String(err));

/** Integrations → GitHub & Vercel deploys: tracked repos per project, notification toggles, optional Vercel token. */
export function DeploysCard() {
  const [s, setS] = useState<DeploysStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const now = useNow();

  const load = useCallback(async () => {
    try {
      setS(await deploysApi.status());
      setError(null);
    } catch (err) {
      setError(errText(err));
    }
  }, []);

  useEffect(() => {
    let alive = true;
    const tick = () => alive && void load();
    tick();
    const t = setInterval(tick, 60_000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [load]);

  const toggle = async (key: NotifyKey, v: boolean) => {
    if (!s) return;
    setS({ ...s, settings: { ...s.settings, notify: { ...s.settings.notify, [key]: v } } });
    try {
      await deploysApi.updateSettings({ notify: { [key]: v } });
    } catch (err) {
      toast.error("Couldn't save", { description: errText(err) });
      void load();
    }
  };

  const refresh = async () => {
    setBusy(true);
    try {
      const r = await deploysApi.refresh(false);
      if (r.throttled) toast.message("Checked moments ago — try again in a few seconds");
    } catch (err) {
      toast.error("Refresh failed", { description: errText(err) });
    }
    await load();
    setBusy(false);
  };

  const header = (
    <Button variant="ghost" size="xs" onClick={() => void refresh()} disabled={busy}>
      <RefreshCw className={cn(busy && "animate-spin")} /> Check now
    </Button>
  );

  if (!s) {
    return (
      <Section title="GitHub & Vercel deploys" right={header}>
        <p className="text-xs text-white/40">{error ? `Couldn't reach the deploys integration: ${error}` : "Loading…"}</p>
      </Section>
    );
  }

  const rate = s.rate;
  const tracked = s.repos.filter((r) => !r.archived);
  return (
    <Section title="GitHub & Vercel deploys" right={header}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs">
        <span className="flex items-center gap-1.5">
          <span className="size-1.5 rounded-full" style={{ background: s.gh.authed ? "#4ade80" : "#f87171" }} />
          <span className="text-white/75">
            {!s.gh.installed ? "gh CLI not installed" : s.gh.authed ? `GitHub via gh${s.gh.login ? ` · ${s.gh.login}` : ""}` : "gh not logged in — run `gh auth login`"}
          </span>
        </span>
        {rate.remaining != null && (
          <span className="font-mono text-[11px] text-white/40">
            rate {rate.remaining.toLocaleString()}/{(rate.limit ?? 5000).toLocaleString()}
          </span>
        )}
        {s.requests > 0 && (
          <span className="font-mono text-[11px] text-white/40" title="Conditional requests answered 304 don't count against the rate limit">
            {s.not_modified}/{s.requests} requests free (ETag)
          </span>
        )}
        <span className="font-mono text-[11px] text-white/30">checked {s.last_poll_at ? relTime(s.last_poll_at, now) : "—"}</span>
      </div>

      {/* ------------------------------------------------------------ notify toggles */}
      <div className="mt-4 grid gap-2 sm:grid-cols-2">
        {NOTIFY_TOGGLES.map((t) => (
          <label key={t.key} className="flex items-center justify-between gap-3 rounded-lg border border-white/[0.06] px-3 py-2">
            <span className="min-w-0">
              <span className="block text-[12.5px] text-white/80">{t.label}</span>
              <span className="block text-[11px] text-white/35">{t.hint}</span>
            </span>
            <Switch on={s.settings.notify[t.key]} label={t.label} onChange={(v) => void toggle(t.key, v)} />
          </label>
        ))}
      </div>

      {/* ------------------------------------------------------------ repos */}
      <div className="mt-4">
        <h3 className="mb-2 flex items-center gap-1.5 text-[11px] font-medium tracking-wide text-white/45 uppercase">
          <GitBranch className="size-3" /> Repos tracked
        </h3>
        <ul className="divide-y divide-white/[0.05] rounded-lg border border-white/[0.06]">
          {tracked.map((r) => (
            <RepoRow key={r.project_id} r={r} onSaved={load} />
          ))}
        </ul>
        <p className="mt-1.5 text-[11px] text-white/30">
          Detected from each project&apos;s <span className="font-mono">origin</span> remote. Watches the default branch plus main/staging; git status every 2 min, fetch every 10 min, GitHub every ~2.5 min.
        </p>
      </div>

      {/* ------------------------------------------------------------ vercel */}
      <VercelToken has={s.vercel_token} team={s.settings.vercel_team} onSaved={load} />

      {s.recent_notifications.length > 0 && (
        <div className="mt-4">
          <h3 className="mb-1.5 flex items-center gap-1.5 text-[11px] font-medium tracking-wide text-white/45 uppercase">
            <Rocket className="size-3" /> Recent alerts
          </h3>
          <ul className="space-y-1">
            {s.recent_notifications.slice(0, 5).map((n, i) => (
              <li key={i} className="flex gap-2 text-xs">
                <span className="min-w-0 flex-1 truncate text-white/65">{n.message}</span>
                <span className="shrink-0 font-mono text-[10px] text-white/30">{relTime(n.ts, now)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Section>
  );
}

function RepoRow({ r, onSaved }: { r: TrackedRepo; onSaved: () => Promise<void> | void }) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(r.repo ?? "");
  const save = async (repo: string | null) => {
    try {
      await deploysApi.updateSettings({ repos: { [r.project_id]: repo } });
      setEditing(false);
      await onSaved();
    } catch (err) {
      toast.error("Couldn't save repo", { description: errText(err) });
    }
  };
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-xs">
      <span className="w-28 shrink-0 truncate text-white/80">{r.name}</span>
      {editing ? (
        <form
          className="flex min-w-0 flex-1 items-center gap-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            void save(value.trim());
          }}
        >
          <Input value={value} onChange={(e) => setValue(e.target.value)} placeholder="owner/repo (empty = don't track)" className="h-7 font-mono text-xs" autoFocus />
          <Button type="submit" size="icon-xs" aria-label="Save">
            <Check />
          </Button>
          <Button type="button" variant="ghost" size="icon-xs" aria-label="Cancel" onClick={() => setEditing(false)}>
            <X />
          </Button>
        </form>
      ) : (
        <>
          <span className="min-w-0 flex-1 truncate font-mono text-[11px]">
            {r.repo ? (
              <a href={`https://github.com/${r.repo}`} target="_blank" rel="noreferrer" className="text-white/60 hover:text-white">
                {r.repo}
              </a>
            ) : (
              <span className="text-white/30">{r.source === "disabled" ? "not tracked" : r.is_git ? "no GitHub remote" : "not a git repo"}</span>
            )}
            {r.branches.length > 0 && <span className="text-white/30"> · {r.branches.join(", ")}</span>}
          </span>
          {r.alerts > 0 && <span className="rounded bg-[#f87171]/15 px-1.5 py-0.5 text-[10px] text-[#fca5a5]">prod deploy failed</span>}
          {r.error && (
            <span className="max-w-56 truncate text-[10px] text-[#fb923c]" title={r.error}>
              {r.error}
            </span>
          )}
          {r.source === "settings" || r.source === "disabled" ? (
            <button type="button" className="text-[10px] text-white/35 hover:text-white/75" onClick={() => void save(null)}>
              reset
            </button>
          ) : null}
          <button type="button" aria-label={`Edit repo for ${r.name}`} className="text-white/30 hover:text-white/75" onClick={() => setEditing(true)}>
            <Pencil className="size-3" />
          </button>
        </>
      )}
    </li>
  );
}

function VercelToken({ has, team, onSaved }: { has: boolean; team: string; onSaved: () => Promise<void> | void }) {
  const [token, setToken] = useState("");
  const [teamValue, setTeamValue] = useState(team);
  const [open, setOpen] = useState(false);
  const save = async () => {
    try {
      if (token.trim()) await deploysApi.setVercelToken(token.trim());
      if (teamValue.trim() !== team) await deploysApi.updateSettings({ vercel_team: teamValue.trim() });
      setToken("");
      setOpen(false);
      toast.success("Vercel settings saved", { description: "The token is stored in your macOS Keychain." });
      await onSaved();
    } catch (err) {
      toast.error("Couldn't save the Vercel token", { description: errText(err) });
    }
  };
  const remove = async () => {
    try {
      await deploysApi.clearVercelToken();
      await onSaved();
    } catch (err) {
      toast.error("Couldn't remove the token", { description: errText(err) });
    }
  };
  return (
    <div className="mt-4 rounded-lg border border-white/[0.06] px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <KeyRound className="size-3.5 text-white/35" />
        <span className="text-white/80">Vercel token</span>
        <span className="text-white/35">
          {has ? "saved in Keychain — failed deploys include Vercel's error message" : "optional — deploys are tracked through GitHub without it"}
        </span>
        <span className="ml-auto flex gap-1.5">
          {has && (
            <Button variant="ghost" size="xs" onClick={() => void remove()}>
              Remove
            </Button>
          )}
          <Button
            variant="outline"
            size="xs"
            onClick={() => {
              setTeamValue(team);
              setOpen((o) => !o);
            }}
          >
            {has ? "Change" : "Add"}
          </Button>
        </span>
      </div>
      {open && (
        <form
          className="mt-2 flex flex-wrap gap-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <Input type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder="Vercel access token" className="h-7 min-w-48 flex-1 text-xs" autoComplete="off" />
          <Input value={teamValue} onChange={(e) => setTeamValue(e.target.value)} placeholder="team slug (optional)" className="h-7 w-40 font-mono text-xs" />
          <Button type="submit" size="xs">
            Save
          </Button>
        </form>
      )}
    </div>
  );
}

function Switch({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={(e) => {
        e.preventDefault();
        onChange(!on);
      }}
      className={cn(
        "relative h-5 w-9 shrink-0 rounded-full border transition-colors",
        on ? "border-[#7c9cff]/50 bg-[#7c9cff]/35" : "border-white/10 bg-white/[0.06]",
      )}
    >
      <span className={cn("absolute top-0.5 left-0.5 size-[14px] rounded-full bg-white shadow transition-transform", on && "translate-x-4")} />
    </button>
  );
}
