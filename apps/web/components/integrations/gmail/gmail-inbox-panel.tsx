"use client";

// Gmail triage inbox: Needs reply / Important / FYI groups with "Open in Gmail", "Draft reply" (copy only — TanayOS
// never sends email) and "Done" (local only). Email text is untrusted: everything is rendered as plain text.
//
// Mount anywhere (Integrations card, the Inbox topic chat): <GmailInboxPanel /> or <GmailInboxPanel compact />.

import { useCallback, useEffect, useState } from "react";
import { Check, Copy, ExternalLink, Loader2, PenLine, RefreshCw, ShieldAlert, X } from "lucide-react";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { gmailApi, LABEL_META, type GmailDraft, type GmailLabel, type GmailMessage } from "./gmail-api";

const GROUPS: GmailLabel[] = ["needs_reply", "important", "fyi"];

function shortDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const diffH = (Date.now() - d.getTime()) / 3600_000;
  if (diffH < 1) return `${Math.max(1, Math.round(diffH * 60))}m`;
  if (diffH < 24) return `${Math.round(diffH)}h`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function dueLabel(due: string | null): string | null {
  if (!due) return null;
  const d = new Date(due + "T23:59:00");
  if (Number.isNaN(d.getTime())) return `due ${due}`;
  const days = Math.round((d.getTime() - Date.now()) / 86400_000);
  if (days < 0) return "overdue";
  if (days === 0) return "due today";
  if (days === 1) return "due tomorrow";
  return `due ${d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" })}`;
}

export function GmailInboxPanel({
  compact = false,
  showFyi = true,
  className,
  refreshKey,
}: {
  compact?: boolean;
  showFyi?: boolean;
  className?: string;
  /** Change it to force a reload (e.g. after a sync). */
  refreshKey?: number;
}) {
  const [items, setItems] = useState<GmailMessage[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const fetchItems = useCallback(
    () => gmailApi.messages({ labels: showFyi ? GROUPS : ["needs_reply", "important"] }),
    [showFyi],
  );

  useEffect(() => {
    let alive = true;
    fetchItems()
      .then((xs) => {
        if (!alive) return;
        setItems(xs);
        setError(null);
      })
      .catch((e) => alive && setError(e instanceof Error ? e.message : "could not load"));
    return () => {
      alive = false;
    };
  }, [fetchItems, refreshKey]);

  const load = async () => {
    setLoading(true);
    try {
      setItems(await fetchItems());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "could not load");
    } finally {
      setLoading(false);
    }
  };

  const remove = (id: string) => setItems((xs) => (xs ? xs.filter((m) => m.id !== id) : xs));

  const groups = GROUPS.filter((g) => showFyi || g !== "fyi").map((g) => ({
    label: g,
    items: (items || []).filter((m) => m.triage === g),
  }));

  return (
    <div className={cn("space-y-4", className)} data-testid="gmail-inbox-panel">
      <div className="flex items-center justify-between gap-2">
        <div className="text-[12px] text-white/45">
          Read-only · triaged by your local model · last 3 days
        </div>
        <button
          type="button"
          onClick={() => void load()}
          className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[12px] text-white/50 hover:bg-white/[0.05] hover:text-white/80"
          aria-label="Reload inbox"
        >
          <RefreshCw className={cn("size-3.5", loading && "animate-spin")} /> Reload
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-[#f87171]/20 bg-[#f87171]/[0.06] px-3 py-2 text-[12px] text-[#fca5a5]">
          Couldn&apos;t load Gmail triage: {error}
        </div>
      )}
      {items === null && !error && (
        <div className="flex items-center gap-2 py-6 text-sm text-white/40">
          <Loader2 className="size-4 animate-spin" /> Loading inbox…
        </div>
      )}
      {items !== null && items.length === 0 && (
        <div className="rounded-lg border border-dashed border-white/[0.08] px-4 py-6 text-center text-sm text-white/35">
          Nothing waiting on you. Inbox is calm.
        </div>
      )}

      {items !== null &&
        groups
          .filter((g) => g.items.length > 0)
          .map((g) => (
            <section key={g.label} aria-label={LABEL_META[g.label].title}>
              <div className="mb-2 flex items-center gap-2">
                <span className="size-1.5 rounded-full" style={{ background: LABEL_META[g.label].color }} />
                <h3 className="label">{LABEL_META[g.label].title}</h3>
                <span className="font-mono text-[10px] text-white/30">{g.items.length}</span>
              </div>
              <ul className="space-y-1.5">
                {g.items.map((m) => (
                  <GmailRow key={m.id} m={m} compact={compact} onGone={() => remove(m.id)} />
                ))}
              </ul>
            </section>
          ))}
    </div>
  );
}

function GmailRow({ m, compact, onGone }: { m: GmailMessage; compact: boolean; onGone: () => void }) {
  const [draft, setDraft] = useState<GmailDraft | null>(null);
  const [drafting, setDrafting] = useState(false);
  const [copied, setCopied] = useState(false);
  const due = dueLabel(m.due);
  const sender = m.from_name || m.from_email;

  const makeDraft = async () => {
    setDrafting(true);
    try {
      setDraft(await gmailApi.draft(m.id));
    } catch (e) {
      toast.error(`Couldn't draft a reply: ${e instanceof Error ? e.message : "error"}`);
    } finally {
      setDrafting(false);
    }
  };

  const copy = async () => {
    if (!draft) return;
    try {
      await navigator.clipboard.writeText(draft.draft);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error("Clipboard unavailable — select the text and copy it");
    }
  };

  const markDone = async () => {
    try {
      await gmailApi.done(m.id);
      onGone();
    } catch (e) {
      toast.error(`Couldn't mark done: ${e instanceof Error ? e.message : "error"}`);
    }
  };

  const ignore = async () => {
    try {
      await gmailApi.ignore(m.id);
      onGone();
    } catch (e) {
      toast.error(`Couldn't ignore: ${e instanceof Error ? e.message : "error"}`);
    }
  };

  return (
    <li className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2.5" data-testid="gmail-row">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <span className="truncate text-[13px] font-medium text-white/85" title={m.from_email}>
              {sender}
            </span>
            {m.high && (
              <span className="rounded-full bg-[#f59e0b]/15 px-1.5 py-px font-mono text-[9.5px] tracking-wide text-[#fbbf24] uppercase">
                high
              </span>
            )}
            {due && <span className="shrink-0 text-[11px] text-[#fbbf24]/85">{due}</span>}
            <span className="ml-auto shrink-0 font-mono text-[10.5px] text-white/30">{shortDate(m.date)}</span>
          </div>
          <div className="truncate text-[13px] text-white/70">{m.subject || "(no subject)"}</div>
          {m.reason && (
            <div className="mt-0.5 flex items-center gap-1 truncate text-[12px] text-white/40">
              {m.suspicious && <ShieldAlert className="size-3 shrink-0 text-[#f87171]" aria-label="suspicious" />}
              {m.reason}
            </div>
          )}
          {!compact && m.snippet && <div className="mt-1 line-clamp-2 text-[12px] text-white/30">{m.snippet}</div>}
          {!compact && <div className="mt-0.5 font-mono text-[10px] text-white/25">{m.account}</div>}
        </div>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {m.gmail_url && (
          <a
            href={m.gmail_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex h-6 items-center gap-1 rounded-md border border-white/[0.08] px-2 text-[11.5px] text-white/65 hover:bg-white/[0.05] hover:text-white"
          >
            <ExternalLink className="size-3" /> Open in Gmail
          </a>
        )}
        <button
          type="button"
          onClick={() => void makeDraft()}
          disabled={drafting}
          className="inline-flex h-6 items-center gap-1 rounded-md border border-white/[0.08] px-2 text-[11.5px] text-white/65 hover:bg-white/[0.05] hover:text-white disabled:opacity-50"
        >
          {drafting ? <Loader2 className="size-3 animate-spin" /> : <PenLine className="size-3" />} Draft reply
        </button>
        <button
          type="button"
          onClick={() => void markDone()}
          className="inline-flex h-6 items-center gap-1 rounded-md border border-white/[0.08] px-2 text-[11.5px] text-white/65 hover:bg-white/[0.05] hover:text-white"
        >
          <Check className="size-3" /> Done
        </button>
        <button
          type="button"
          onClick={() => void ignore()}
          className="inline-flex h-6 items-center gap-1 rounded-md px-1.5 text-[11.5px] text-white/35 hover:text-white/70"
          title="Ignore (local only)"
        >
          <X className="size-3" /> Ignore
        </button>
      </div>

      {draft && (
        <div className="mt-2 rounded-md border border-white/[0.08] bg-black/30 p-2.5" data-testid="gmail-draft">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <span className="text-[11px] text-white/40">Draft — copy into Gmail. TanayOS never sends email.</span>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => void copy()}
                className="inline-flex h-6 items-center gap-1 rounded-md bg-white/[0.08] px-2 text-[11.5px] text-white/80 hover:bg-white/[0.12]"
              >
                {copied ? <Check className="size-3" /> : <Copy className="size-3" />} {copied ? "Copied" : "Copy"}
              </button>
              <button
                type="button"
                onClick={() => setDraft(null)}
                className="inline-flex size-6 items-center justify-center rounded-md text-white/40 hover:text-white/80"
                aria-label="Close draft"
              >
                <X className="size-3" />
              </button>
            </div>
          </div>
          <pre className="font-sans text-[12.5px] leading-relaxed whitespace-pre-wrap text-white/75 select-text">{draft.draft}</pre>
        </div>
      )}
    </li>
  );
}
