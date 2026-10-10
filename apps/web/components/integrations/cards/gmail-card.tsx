"use client";

// Integrations → Gmail (read-only triage): which connected Google accounts are included, notification level, last
// sync + "Sync now", "Post digest to Inbox", and the triaged inbox (GmailInboxPanel).
// Accounts are connected on the Google card; this card only reads accounts that granted gmail.readonly.

import { useEffect, useState } from "react";
import { Inbox, Loader2, Lock, MessageSquareText, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { Section } from "@/components/common/page";
import { cn } from "@/lib/utils";
import { gmailApi, type GmailNotifyLevel, type GmailStatusResponse } from "../gmail/gmail-api";
import { GmailInboxPanel } from "../gmail/gmail-inbox-panel";

const LEVELS: { id: GmailNotifyLevel; label: string; hint: string }[] = [
  { id: "important", label: "Needs reply + important", hint: "Batched, at most one every 10 minutes unless urgent" },
  { id: "needs_reply", label: "Needs reply only", hint: "Only emails someone is waiting on you for" },
  { id: "off", label: "Off", hint: "No Gmail notifications (the inbox still updates)" },
];

function ago(iso: string | null): string {
  if (!iso) return "never";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(iso).toLocaleString();
}

export function GmailCard() {
  const [st, setSt] = useState<GmailStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    let alive = true;
    gmailApi
      .status()
      .then((x) => {
        if (!alive) return;
        setSt(x);
        setError(null);
      })
      .catch((e) => alive && setError(e instanceof Error ? e.message : "offline"));
    return () => {
      alive = false;
    };
  }, []);

  const sync = async () => {
    setSyncing(true);
    try {
      setSt(await gmailApi.sync());
      setRefreshKey((k) => k + 1);
      toast.success("Gmail synced");
    } catch (e) {
      toast.error(`Sync failed: ${e instanceof Error ? e.message : "error"}`);
    } finally {
      setSyncing(false);
    }
  };

  const save = async (patch: Parameters<typeof gmailApi.settings>[0]) => {
    if (!st) return;
    const prev = st;
    setSt({
      ...st,
      settings: { ...st.settings, ...patch, accounts: { ...st.settings.accounts, ...(patch.accounts || {}) } },
      accounts: st.accounts.map((a) =>
        patch.accounts && a.email in patch.accounts ? { ...a, included: patch.accounts[a.email] } : a,
      ),
    });
    try {
      await gmailApi.settings(patch);
      if (patch.accounts) setRefreshKey((k) => k + 1);
    } catch (e) {
      setSt(prev);
      toast.error(`Couldn't save: ${e instanceof Error ? e.message : "error"}`);
    }
  };

  const digest = async () => {
    try {
      const r = await gmailApi.digest();
      toast.success(`Posted "To reply" (${r.count}) in the Inbox topic`);
    } catch (e) {
      toast.error(`Couldn't post digest: ${e instanceof Error ? e.message : "error"}`);
    }
  };

  const gmailAccounts = (st?.accounts || []).filter((a) => a.has_gmail_scope);
  const noScope = (st?.accounts || []).filter((a) => !a.has_gmail_scope);

  return (
    <Section
      title="Gmail"
      right={
        <div className="flex items-center gap-2">
          <span className="inline-flex items-center gap-1 rounded-full border border-white/[0.08] px-2 py-0.5 text-[10.5px] text-white/50">
            <Lock className="size-3" /> read-only
          </span>
          <button
            type="button"
            onClick={() => void sync()}
            disabled={syncing || !gmailAccounts.length}
            className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 text-[12px] text-white/70 hover:bg-white/[0.05] hover:text-white disabled:opacity-40"
          >
            {syncing ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />} Sync now
          </button>
        </div>
      }
    >
      {error && !st && (
        <p className="text-[12.5px] text-white/40">Orchestrator offline — Gmail status unavailable ({error}).</p>
      )}
      {st && (
        <div className="space-y-5">
          <p className="text-[12.5px] text-white/45">
            Triages the last 3 days of your inbox with the local model (never Claude or Gemini). TanayOS can&apos;t send,
            label, archive or delete — drafts are for you to copy. Last sync{" "}
            <span className="text-white/70">{ago(st.last_sync)}</span>, every {Math.round(st.poll_interval_s / 60)} min.
          </p>

          <div>
            <div className="mb-2 text-sm text-white/85">Accounts</div>
            {gmailAccounts.length === 0 ? (
              <p className="text-[12.5px] text-white/40">
                No Google account with Gmail access yet — connect one on the Google card above and allow Gmail (read-only).
              </p>
            ) : (
              <ul className="space-y-1.5">
                {gmailAccounts.map((a) => (
                  <li key={a.email} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.06] px-3 py-2">
                    <label className="flex min-w-0 cursor-pointer items-center gap-2.5">
                      <input
                        type="checkbox"
                        checked={a.included}
                        onChange={(e) => void save({ accounts: { [a.email]: e.target.checked } })}
                        className="size-3.5 accent-[#7c9cff]"
                      />
                      <span className="truncate text-[13px] text-white/80">{a.email}</span>
                    </label>
                    <span className={cn("text-[11.5px]", a.last_error ? "text-[#fca5a5]" : "text-white/35")}>
                      {a.last_error ? `error: ${a.last_error}` : a.included ? `synced ${ago(a.last_ok)}` : "excluded"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {noScope.length > 0 && (
              <p className="mt-1.5 text-[11.5px] text-white/35">
                Connected without Gmail access: {noScope.map((a) => a.email).join(", ")}
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="text-sm text-white/85">Notifications</div>
              <div className="text-[12px] text-white/40">{LEVELS.find((l) => l.id === st.settings.notify)?.hint}</div>
            </div>
            <div role="radiogroup" aria-label="Gmail notification level" className="flex rounded-xl border border-white/[0.08] bg-white/[0.03] p-0.5">
              {LEVELS.map((l) => {
                const on = st.settings.notify === l.id;
                return (
                  <button
                    key={l.id}
                    type="button"
                    role="radio"
                    aria-checked={on}
                    onClick={() => void save({ notify: l.id })}
                    className={cn(
                      "rounded-[10px] px-3 py-1.5 text-[12px]",
                      on ? "border border-white/[0.1] bg-white/[0.09] text-white" : "text-white/45 hover:text-white/75",
                    )}
                  >
                    {l.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="text-sm text-white/85">Inbox topic digest</div>
              <div className="text-[12px] text-white/40">Post a &quot;To reply&quot; list in the Inbox chat when new emails need you</div>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void digest()}
                className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 text-[12px] text-white/70 hover:bg-white/[0.05] hover:text-white"
              >
                <MessageSquareText className="size-3.5" /> Post now
              </button>
              <label className="flex cursor-pointer items-center gap-1.5 text-[12px] text-white/60">
                <input
                  type="checkbox"
                  checked={st.settings.digest}
                  onChange={(e) => void save({ digest: e.target.checked })}
                  className="size-3.5 accent-[#7c9cff]"
                />
                Auto
              </label>
            </div>
          </div>

          {gmailAccounts.length > 0 && (
            <div>
              <div className="mb-2 flex items-center gap-2 text-sm text-white/85">
                <Inbox className="size-4 text-white/50" /> Inbox
                <span className="font-mono text-[11px] text-white/35">
                  {st.counts.needs_reply} to reply · {st.counts.important} important
                </span>
              </div>
              <GmailInboxPanel refreshKey={refreshKey} />
            </div>
          )}
        </div>
      )}
    </Section>
  );
}
