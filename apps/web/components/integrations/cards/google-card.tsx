"use client";

// Integrations → Google: the OAuth client (id + secret, stored in the macOS Keychain), connected accounts
// (Gmail read-only and/or Calendar), Connect / Reconnect / Disconnect, and a setup guide.
// REST: /api/integrations/google (components/integrations/google/api.ts).

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import { AlertTriangle, CalendarDays, ChevronDown, ExternalLink, KeyRound, Loader2, Mail, Plus, RefreshCw, Unplug } from "lucide-react";
import { toast } from "sonner";
import { Section } from "@/components/common/page";
import { cn } from "@/lib/utils";
import { googleApi, type GoogleAccount, type GoogleStatus } from "../google/api";

const SERVICES = [
  { id: "calendar", label: "Calendar", hint: "read + write (writes always ask you first)", icon: CalendarDays },
  { id: "gmail", label: "Gmail", hint: "read-only", icon: Mail },
] as const;

function ago(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = Math.floor((Date.now() - Date.parse(iso)) / 86400000);
  return d <= 0 ? "today" : d === 1 ? "yesterday" : `${d} days ago`;
}

export function GoogleCard() {
  const [st, setSt] = useState<GoogleStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editClient, setEditClient] = useState(false);
  const [guideChoice, setGuide] = useState<boolean | null>(null);
  const [scopes, setScopes] = useState<string[]>(["calendar", "gmail"]);
  const [connecting, setConnecting] = useState(false);
  const poll = useRef<ReturnType<typeof setInterval> | null>(null);

  const load = useCallback(() => {
    return googleApi
      .status()
      .then((s) => {
        setSt(s);
        setError(null);
        return s;
      })
      .catch((e: Error) => {
        setError(e.message);
        return null;
      });
  }, []);

  useEffect(() => {
    load();
    const onFocus = () => load();
    window.addEventListener("focus", onFocus);
    return () => {
      window.removeEventListener("focus", onFocus);
      if (poll.current) clearInterval(poll.current);
    };
  }, [load]);

  const connect = async (loginHint?: string, wanted = scopes) => {
    if (!wanted.length) return toast.message("Pick Calendar and/or Gmail first");
    // open the tab synchronously (popup blockers), then point it at Google once we have the URL
    const tab = window.open("", "_blank");
    setConnecting(true);
    try {
      const { url } = await googleApi.connect(wanted, loginHint);
      if (tab) {
        tab.opener = null;
        tab.location.href = url;
      }
      else window.open(url, "_blank");
      const before = new Map((st?.accounts ?? []).map((a) => [a.email, a.connected_at]));
      let tries = 0;
      if (poll.current) clearInterval(poll.current);
      poll.current = setInterval(async () => {
        tries += 1;
        const s = await load();
        const fresh = s?.accounts.find((a) => before.get(a.email) !== a.connected_at);
        if (fresh || tries > 60) {
          if (poll.current) clearInterval(poll.current);
          poll.current = null;
          setConnecting(false);
          if (fresh) toast.success(`Connected ${fresh.email}`);
        }
      }, 3000);
    } catch (e) {
      tab?.close();
      setConnecting(false);
      toast.error("Couldn't start Google sign-in", { description: (e as Error).message });
    }
  };

  const disconnect = async (a: GoogleAccount) => {
    if (!window.confirm(`Disconnect ${a.email}? TanayOS revokes its access and forgets the token.`)) return;
    try {
      await googleApi.disconnect(a.email);
      toast.success(`Disconnected ${a.email}`);
      load();
    } catch (e) {
      toast.error("Couldn't disconnect", { description: (e as Error).message });
    }
  };

  const accounts = st?.accounts ?? [];
  const guide = guideChoice ?? (st ? !st.client_configured : false); // open by default until a client is set
  const status = !st
    ? null
    : !st.client_configured
      ? { text: "Not set up", tone: "text-white/40 border-white/10" }
      : accounts.some((a) => a.needs_reconnect)
        ? { text: "Reconnect needed", tone: "text-amber-300 border-amber-300/30" }
        : accounts.length
          ? { text: `${accounts.length} connected`, tone: "text-emerald-300 border-emerald-300/30" }
          : { text: "No accounts", tone: "text-white/50 border-white/10" };

  return (
    <Section
      title="Google · Calendar & Gmail"
      right={
        status && <span className={cn("rounded-full border px-2 py-0.5 font-mono text-[10px] tracking-wide", status.tone)}>{status.text}</span>
      }
    >
      {error && !st ? (
        <p className="text-[12.5px] text-white/45">Can&apos;t reach the TanayOS backend ({error}).</p>
      ) : !st ? (
        <p className="text-[12.5px] text-white/35">Loading…</p>
      ) : (
        <div className="space-y-4">
          {!st.client_configured || editClient ? (
            <ClientForm
              redirect={st.redirect_uri}
              onCancel={st.client_configured ? () => setEditClient(false) : undefined}
              onSaved={(s) => {
                setSt(s);
                setEditClient(false);
              }}
            />
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-white/45">
                <span className="flex min-w-0 items-center gap-1.5">
                  <KeyRound className="size-3.5 shrink-0 text-white/35" />
                  OAuth client <code className="truncate font-mono text-white/60">{st.client_id_hint}</code>
                  <span className="text-white/30">· Keychain</span>
                </span>
                <button type="button" onClick={() => setEditClient(true)} className="text-white/45 underline-offset-2 hover:text-white/80 hover:underline">
                  Change
                </button>
              </div>

              {accounts.length > 0 && (
                <ul className="space-y-2">
                  {accounts.map((a) => (
                    <AccountRow key={a.email} a={a} onReconnect={() => connect(a.email, a.services.length ? a.services : scopes)} onDisconnect={() => disconnect(a)} />
                  ))}
                </ul>
              )}

              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-white/[0.06] bg-white/[0.015] p-2.5">
                {SERVICES.map((s) => {
                  const on = scopes.includes(s.id);
                  const Icon = s.icon;
                  return (
                    <button
                      key={s.id}
                      type="button"
                      title={s.hint}
                      aria-pressed={on}
                      onClick={() => setScopes((cur) => (on ? cur.filter((x) => x !== s.id) : [...cur, s.id]))}
                      className={cn(
                        "flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-[12px] transition-colors",
                        on ? "border-[#7c9cff]/40 bg-[#7c9cff]/15 text-white/90" : "border-white/[0.07] text-white/40 hover:text-white/70",
                      )}
                    >
                      <Icon className="size-3.5" />
                      {s.label}
                      <span className="text-[10.5px] text-white/35">{s.hint.split(" (")[0]}</span>
                    </button>
                  );
                })}
                <button
                  type="button"
                  disabled={connecting}
                  onClick={() => connect()}
                  className="ml-auto flex items-center gap-1.5 rounded-lg bg-[#7c9cff] px-3 py-1.5 text-[12px] font-medium text-black transition-opacity hover:opacity-90 disabled:opacity-60"
                >
                  {connecting ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
                  {connecting ? "Waiting for Google…" : accounts.length ? "Connect another account" : "Connect account"}
                </button>
              </div>
              {connecting && (
                <p className="text-[11.5px] text-white/40">
                  Finish in the new tab (pick the account, allow access). This card updates by itself.{" "}
                  <button type="button" className="underline underline-offset-2 hover:text-white/70" onClick={() => setConnecting(false)}>
                    Stop waiting
                  </button>
                </p>
              )}
              {accounts.some((a) => a.services.includes("calendar")) && (
                <Link href="/calendar" className="inline-flex items-center gap-1.5 text-[12px] text-[#9db2ff] hover:text-white">
                  <CalendarDays className="size-3.5" /> Open calendar
                </Link>
              )}
            </>
          )}

          <SetupGuide open={guide} onToggle={() => setGuide(!guide)} redirect={st.redirect_uri} />
        </div>
      )}
    </Section>
  );
}

function AccountRow({ a, onReconnect, onDisconnect }: { a: GoogleAccount; onReconnect: () => void; onDisconnect: () => void }) {
  return (
    <li
      className={cn(
        "flex flex-wrap items-center gap-3 rounded-lg border px-3 py-2.5",
        a.needs_reconnect ? "border-amber-300/25 bg-amber-300/[0.04]" : "border-white/[0.06] bg-white/[0.02]",
      )}
    >
      <div className="grid size-8 shrink-0 place-items-center rounded-full bg-gradient-to-br from-[#7c9cff]/40 to-[#f472b6]/30 text-[12px] font-medium text-white/90">
        {a.email[0]?.toUpperCase()}
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-[13px] text-white/85">{a.email}</div>
        <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-white/40">
          {a.services.map((s) => (
            <span key={s} className="rounded border border-white/[0.08] px-1.5 py-px font-mono text-[10px] text-white/55">
              {s === "gmail" ? "gmail · read-only" : s}
            </span>
          ))}
          {!a.services.length && <span className="text-white/35">no Gmail/Calendar scope</span>}
          {a.connected_at && <span>connected {ago(a.connected_at)}</span>}
        </div>
        {a.needs_reconnect && (
          <div className="mt-1 flex items-center gap-1 text-[11.5px] text-amber-200/80">
            <AlertTriangle className="size-3" /> {a.last_error || "Google expired this sign-in"} — reconnect to keep syncing.
          </div>
        )}
      </div>
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={onReconnect}
          className={cn(
            "flex items-center gap-1 rounded-md border px-2 py-1 text-[11.5px]",
            a.needs_reconnect ? "border-amber-300/40 text-amber-200 hover:bg-amber-300/10" : "border-white/[0.08] text-white/50 hover:text-white/85",
          )}
        >
          <RefreshCw className="size-3" /> Reconnect
        </button>
        <button
          type="button"
          onClick={onDisconnect}
          className="flex items-center gap-1 rounded-md border border-white/[0.08] px-2 py-1 text-[11.5px] text-white/45 hover:border-red-400/30 hover:text-red-300"
        >
          <Unplug className="size-3" /> Disconnect
        </button>
      </div>
    </li>
  );
}

function ClientForm({ redirect, onSaved, onCancel }: { redirect: string; onSaved: (s: GoogleStatus) => void; onCancel?: () => void }) {
  const [id, setId] = useState("");
  const [secret, setSecret] = useState("");
  const [saving, setSaving] = useState(false);
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      onSaved(await googleApi.setClient(id.trim(), secret.trim()));
      toast.success("Google client saved to your Keychain");
    } catch (err) {
      toast.error("Couldn't save", { description: (err as Error).message });
    } finally {
      setSaving(false);
    }
  };
  const input =
    "h-8 w-full rounded-lg border border-white/[0.08] bg-white/[0.03] px-2.5 font-mono text-[12px] text-white/85 outline-none placeholder:text-white/25 focus:border-[#7c9cff]/50";
  return (
    <form onSubmit={save} className="space-y-2.5">
      <p className="text-[12.5px] text-white/50">
        Paste the <span className="text-white/75">Desktop app</span> OAuth client from Google Cloud (one time). Both values go to your macOS Keychain, never to disk.
      </p>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="space-y-1">
          <span className="label">Client ID</span>
          <input className={input} value={id} onChange={(e) => setId(e.target.value)} placeholder="1234-abc.apps.googleusercontent.com" autoComplete="off" spellCheck={false} />
        </label>
        <label className="space-y-1">
          <span className="label">Client secret</span>
          <input className={input} type="password" value={secret} onChange={(e) => setSecret(e.target.value)} placeholder="GOCSPX-…" autoComplete="off" />
        </label>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="submit"
          disabled={saving || !id.trim() || !secret.trim()}
          className="flex items-center gap-1.5 rounded-lg bg-[#7c9cff] px-3 py-1.5 text-[12px] font-medium text-black disabled:opacity-40"
        >
          {saving && <Loader2 className="size-3.5 animate-spin" />} Save client
        </button>
        {onCancel && (
          <button type="button" onClick={onCancel} className="rounded-lg px-2.5 py-1.5 text-[12px] text-white/45 hover:text-white/80">
            Cancel
          </button>
        )}
        <span className="ml-auto truncate font-mono text-[10.5px] text-white/30" title="Redirect URI (loopback — Desktop clients accept it automatically)">
          {redirect}
        </span>
      </div>
    </form>
  );
}

const STEPS: React.ReactNode[] = [
  <>
    Open{" "}
    <a href="https://console.cloud.google.com/projectcreate" target="_blank" rel="noreferrer" className="text-[#9db2ff] hover:underline">
      Google Cloud Console <ExternalLink className="inline size-3" />
    </a>{" "}
    and create a new project (e.g. “TanayOS”).
  </>,
  <>
    <b>APIs &amp; Services → Library</b>: enable the <b>Gmail API</b> and the <b>Google Calendar API</b>.
  </>,
  <>
    <b>OAuth consent screen</b>: User type <b>External</b>, fill in the app name + your email, and under <b>Test users</b> add every Google account you&apos;ll connect.
  </>,
  <>
    <b>Credentials → Create credentials → OAuth client ID</b> → Application type <b>Desktop app</b> → Create.
  </>,
  <>Copy the <b>Client ID</b> and <b>Client secret</b> into the form above, then click <b>Connect account</b> and allow access.</>,
];

function SetupGuide({ open, onToggle, redirect }: { open: boolean; onToggle: () => void; redirect: string }) {
  return (
    <div className="rounded-lg border border-white/[0.06]">
      <button type="button" onClick={onToggle} className="flex w-full items-center justify-between px-3 py-2 text-left text-[12px] text-white/55 hover:text-white/80">
        <span>Setup guide · ~5 minutes, one time</span>
        <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} />
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
            <div className="space-y-3 border-t border-white/[0.05] px-3 py-3 text-[12.5px] leading-relaxed text-white/60">
              <ol className="space-y-1.5">
                {STEPS.map((s, i) => (
                  <li key={i} className="flex gap-2.5">
                    <span className="mt-px grid size-[18px] shrink-0 place-items-center rounded-full border border-white/10 font-mono text-[10px] text-white/50">{i + 1}</span>
                    <span>{s}</span>
                  </li>
                ))}
              </ol>
              <div className="flex gap-2 rounded-md border border-amber-300/20 bg-amber-300/[0.04] px-2.5 py-2 text-[12px] text-amber-100/75">
                <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-amber-300/80" />
                <span>
                  While the consent screen is in <b>Testing</b>, Google expires refresh tokens after <b>7 days</b> — you&apos;ll need to click Reconnect weekly. To avoid that, click{" "}
                  <b>Publish app</b> on the consent screen (it stays unverified; you&apos;ll see a “Google hasn&apos;t verified this app” warning — click Advanced → Continue).
                </span>
              </div>
              <p className="text-[11.5px] text-white/40">
                Redirect URI: <code className="font-mono text-white/55">{redirect}</code> — Desktop-app clients accept loopback redirects automatically, nothing to add. Gmail is read-only;
                calendar changes always show a preview you confirm first.
              </p>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
