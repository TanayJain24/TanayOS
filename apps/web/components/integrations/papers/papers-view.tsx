"use client";

// Papers: paste a PDF link → Gemini summarizes it (background job, polled) → a library grouped by month with a
// 1–2 sentence TL;DR per paper; click a paper for the detailed summary, your takeaway note, the saved PDF and
// Mark read (read is always manual). ?id=<paper id> opens that paper.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import {
  BookOpen,
  Check,
  ChevronDown,
  ExternalLink,
  FileText,
  Loader2,
  Maximize2,
  MessageCircleQuestion,
  Minus,
  RotateCw,
  Search,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { Empty, Page, PageHeader } from "@/components/common/page";
import { MarkdownDoc } from "@/components/integrations/briefing/markdown-doc";
import { cn } from "@/lib/utils";
import { LEVEL_NAMES, MAX_NOTE, papersApi, paperDate, paperMeta, type Paper, type PaperList } from "./api";
import { PaperAsk } from "./paper-ask";

type Filter = "all" | "unread" | "read";

function idFromUrl(): string | null {
  if (typeof window === "undefined") return null;
  return new URLSearchParams(window.location.search).get("id");
}

const monthLabel = (iso: string) => new Date(iso).toLocaleDateString([], { month: "long", year: "numeric" });
const dayLabel = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" }) : "";

export function PapersView() {
  const [data, setData] = useState<PaperList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [url, setUrl] = useState("");
  const [adding, setAdding] = useState(false);
  const [filter, setFilter] = useState<Filter>("all");
  const [q, setQ] = useState("");
  const [tag, setTag] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(() => idFromUrl());
  const [chatOpen, setChatOpen] = useState(false);

  const refresh = useCallback(
    () =>
      papersApi
        .list()
        .then((d) => {
          setData(d);
          setError(null);
        })
        .catch((e: Error) => setError(e.message)),
    [],
  );

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // poll while any summary is running
  const running = data?.papers.some((p) => p.status === "summarizing") ?? false;
  const prevRunning = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (!data) return;
    const now = new Set(data.papers.filter((p) => p.status === "summarizing").map((p) => p.id));
    for (const id of prevRunning.current) {
      if (now.has(id)) continue;
      const p = data.papers.find((x) => x.id === id);
      if (p?.error && p.status !== "failed") toast.error("Couldn't re-summarize — kept the old summary", { description: p.error });
      else if (p?.status === "summarized" || p?.status === "read") toast.success("Summary ready", { description: p.title });
      else if (p?.status === "failed") toast.error("Couldn't summarize the paper", { description: p.error ?? undefined });
    }
    prevRunning.current = now;
  }, [data]);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => void refresh(), 2500);
    return () => clearInterval(t);
  }, [running, refresh]);

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    const u = url.trim();
    if (!u) return;
    setAdding(true);
    try {
      const r = await papersApi.add(u);
      setUrl("");
      if (r.existing && r.paper.status !== "summarizing") {
        toast.info("Already in your library", { description: r.paper.title });
        setOpen(r.paper.id);
      } else toast("Reading the paper…", { description: "Gemini usually takes 20–90 seconds." });
      await refresh();
    } catch (err) {
      toast.error("Couldn't add that paper", { description: (err as Error).message });
    } finally {
      setAdding(false);
    }
  };

  const upload = async (file: File | undefined, link?: string) => {
    if (!file) return;
    if (file.type && file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
      toast.error("That isn't a PDF", { description: file.name });
      return;
    }
    setAdding(true);
    try {
      const r = await papersApi.upload(file, link || (/^https?:\/\//.test(url.trim()) ? url.trim() : undefined));
      setUrl("");
      if (r.existing && r.paper.status !== "summarizing") {
        toast.info("Already in your library", { description: r.paper.title });
        setOpen(r.paper.id);
      } else toast("Reading the paper…", { description: "Gemini usually takes 20–90 seconds." });
      await refresh();
    } catch (err) {
      toast.error("Couldn't upload that PDF", { description: (err as Error).message });
    } finally {
      setAdding(false);
    }
  };
  const [dragging, setDragging] = useState(false);

  const replace = (p: Paper) => setData((d) => (d ? { ...d, papers: d.papers.map((x) => (x.id === p.id ? p : x)) } : d));

  const act = async (fn: () => Promise<unknown>, failMsg: string) => {
    try {
      await fn();
    } catch (err) {
      toast.error(failMsg, { description: (err as Error).message });
    }
  };

  const shown = useMemo(() => {
    if (!data) return [];
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    return data.papers.filter((p) => {
      if (filter === "read" && p.status !== "read") return false;
      if (filter === "unread" && p.status === "read") return false;
      if (tag && !p.tags.includes(tag)) return false;
      if (!words.length) return true;
      const hay = [p.title, p.authors.join(" "), p.tldr, p.note, p.tags.join(" "), p.venue ?? "", String(p.year ?? "")]
        .join(" ")
        .toLowerCase();
      return words.every((w) => hay.includes(w));
    });
  }, [data, filter, q, tag]);

  const groups = useMemo(() => {
    const out: { month: string; papers: Paper[] }[] = [];
    for (const p of shown) {
      const m = monthLabel(paperDate(p));
      if (out.at(-1)?.month !== m) out.push({ month: m, papers: [] });
      out.at(-1)!.papers.push(p);
    }
    return out;
  }, [shown]);

  // the paper whose summary is open can be asked about from the floating chat window (bottom-right)
  const askable = data?.papers.find((p) => p.id === open && p.has_pdf && (p.status === "summarized" || p.status === "read")) ?? null;

  const counts = data?.counts;
  const unread = (counts?.summarized ?? 0) + (counts?.summarizing ?? 0) + (counts?.failed ?? 0);

  return (
    <Page className="max-w-4xl">
      <PageHeader
        eyebrow="Research"
        title="Papers"
        description="Paste a PDF link and Gemini summarizes it. Mark it read when you're done — everything stays in your library."
      />

      <form
        onSubmit={add}
        onDragOver={(e) => {
          if (!e.dataTransfer.types.includes("Files")) return;
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          if (!e.dataTransfer.files.length) return;
          e.preventDefault();
          setDragging(false);
          void upload(e.dataTransfer.files[0]);
        }}
        className={cn("panel mb-6 flex items-center gap-2 p-2 transition-colors", dragging && "border-[#7c9cff]/60 bg-[#7c9cff]/10")}
      >
        <FileText className="ml-2 size-4 shrink-0 text-white/35" />
        <input
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder={dragging ? "Drop the PDF to summarize it" : "https://arxiv.org/abs/1706.03762  ·  any PDF link  ·  or drop a PDF here"}
          className="min-w-0 flex-1 bg-transparent px-1 py-1.5 text-sm text-white outline-none placeholder:text-white/25"
          aria-label="Paper PDF link"
        />
        <button
          type="submit"
          disabled={adding || !url.trim()}
          className="inline-flex items-center gap-1.5 rounded-lg bg-white/90 px-3 py-1.5 text-sm font-medium text-black transition hover:bg-white disabled:opacity-40"
        >
          {adding ? <Loader2 className="size-3.5 animate-spin" /> : <BookOpen className="size-3.5" />}
          Summarize
        </button>
        <label
          title="Upload a PDF you downloaded (for sites that need a login, like OpenReview papers under review)"
          className={cn(
            "inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-white/[0.1] px-3 py-1.5 text-sm text-white/70 transition hover:text-white",
            adding && "pointer-events-none opacity-40",
          )}
        >
          <Upload className="size-3.5" />
          Upload PDF
          <input
            type="file"
            accept="application/pdf,.pdf"
            className="hidden"
            onChange={(e) => {
              void upload(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </label>
      </form>

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="flex rounded-lg border border-white/[0.08] p-0.5 text-xs">
          {(
            [
              ["all", `All${data ? ` ${data.papers.length}` : ""}`],
              ["unread", `To read${counts ? ` ${unread}` : ""}`],
              ["read", `Read${counts ? ` ${counts.read}` : ""}`],
            ] as [Filter, string][]
          ).map(([f, label]) => (
            <button
              key={f}
              type="button"
              onClick={() => setFilter(f)}
              className={cn("rounded-md px-2.5 py-1", filter === f ? "bg-white/10 text-white" : "text-white/45 hover:text-white/80")}
            >
              {label}
            </button>
          ))}
        </div>
        <label className="flex min-w-[12rem] flex-1 items-center gap-2 rounded-lg border border-white/[0.08] px-2.5 py-1">
          <Search className="size-3.5 text-white/30" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search titles, authors, summaries, notes"
            className="min-w-0 flex-1 bg-transparent text-xs text-white outline-none placeholder:text-white/25"
          />
        </label>
      </div>

      {data && data.tags.length > 0 && (
        <div className="mb-6 flex flex-wrap gap-1.5">
          {data.tags.slice(0, 24).map(([t, n]) => (
            <button
              key={t}
              type="button"
              onClick={() => setTag(tag === t ? null : t)}
              title={`${data.depth?.[t]?.read ?? 0} read · new summaries on this topic: ${LEVEL_NAMES[data.depth?.[t]?.level ?? 0]}`}
              className={cn(
                "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px]",
                tag === t ? "border-[#7c9cff]/50 bg-[#7c9cff]/15 text-white" : "border-white/[0.08] text-white/45 hover:text-white/80",
              )}
            >
              {t} <span className="text-white/30">{n}</span>
              {tag === t && <X className="size-3" />}
            </button>
          ))}
        </div>
      )}

      {error && !data && <Empty>Couldn&apos;t load papers: {error}</Empty>}
      {data && shown.length === 0 && (
        <Empty>{data.papers.length === 0 ? "No papers yet — paste a PDF link above, or send /paper <link> in chat." : "No papers match."}</Empty>
      )}

      <div className="space-y-8">
        {groups.map((g) => (
          <section key={g.month}>
            <h2 className="label mb-2">{g.month}</h2>
            <ul className="space-y-1.5">
              {g.papers.map((p) => (
                <PaperRow
                  key={p.id}
                  paper={p}
                  open={open === p.id}
                  onToggle={() => setOpen(open === p.id ? null : p.id)}
                  onRead={(read) => act(async () => replace(await papersApi.patch(p.id, { read })), "Couldn't update the paper")}
                  onNote={(note) => act(async () => replace(await papersApi.patch(p.id, { note })), "Couldn't save your note")}
                  onResummarize={() =>
                    act(async () => {
                      replace(await papersApi.resummarize(p.id));
                      toast("Re-summarizing…", { description: "Usually 20–90 seconds." });
                    }, "Couldn't re-summarize")
                  }
                  onUpload={(file) => void upload(file, /^https?:\/\//.test(p.url) ? p.url : undefined)}
                  onRetry={() =>
                    act(async () => {
                      replace(await papersApi.retry(p.id));
                      await refresh();
                    }, "Couldn't retry")
                  }
                  onDelete={() => {
                    if (!window.confirm(`Delete “${p.title || p.url}” and its saved PDF?`)) return;
                    void act(async () => {
                      await papersApi.remove(p.id);
                      await refresh();
                    }, "Couldn't delete");
                  }}
                />
              ))}
            </ul>
          </section>
        ))}
      </div>

      {askable && <AskWindow paper={askable} open={chatOpen} onOpen={() => setChatOpen(true)} onClose={() => setChatOpen(false)} />}
    </Page>
  );
}

function PaperRow({
  paper: p,
  open,
  onToggle,
  onRead,
  onNote,
  onResummarize,
  onUpload,
  onRetry,
  onDelete,
}: {
  paper: Paper;
  open: boolean;
  onToggle: () => void;
  onRead: (read: boolean) => void;
  onNote: (note: string) => void;
  onResummarize: () => void;
  onUpload: (file: File | undefined) => void;
  onRetry: () => void;
  onDelete: () => void;
}) {
  const [draft, setDraft] = useState<string | null>(null); // null = not editing: show the saved note
  const ref = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (open && idFromUrl() === p.id) ref.current?.scrollIntoView({ block: "start", behavior: "smooth" });
  }, [open, p.id]);

  const busy = p.status === "summarizing";
  const failed = p.status === "failed";
  const read = p.status === "read";
  const clickable = !busy && !failed;

  return (
    <li
      ref={ref}
      className={cn(
        "rounded-xl border transition-colors",
        open ? "border-white/[0.1] bg-white/[0.03]" : "border-transparent hover:border-white/[0.06] hover:bg-white/[0.02]",
      )}
    >
      <button
        type="button"
        onClick={clickable ? onToggle : undefined}
        className={cn("flex w-full items-start gap-3 px-3 py-2.5 text-left", !clickable && "cursor-default")}
        aria-expanded={clickable ? open : undefined}
      >
        <span className="mt-1 shrink-0" title={read ? `Read ${dayLabel(p.read_at)}` : busy ? "Summarizing" : failed ? "Failed" : "Not read yet"}>
          {busy ? (
            <Loader2 className="size-3.5 animate-spin text-white/40" />
          ) : read ? (
            <Check className="size-3.5 text-[#34d399]" />
          ) : (
            <span className={cn("block size-2.5 translate-y-0.5 rounded-full border", failed ? "border-[#f87171] bg-[#f87171]/30" : "border-[#7c9cff]")} />
          )}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
            <span className={cn("truncate text-sm font-medium", read ? "text-white/80" : "text-white")}>
              {busy ? (p.title ? `${p.title} — re-summarizing…` : "Reading the paper…") : p.title || p.url}
            </span>
            {paperMeta(p) && <span className="hidden shrink-0 truncate text-xs text-white/35 sm:inline">{paperMeta(p)}</span>}
          </span>
          {busy && <span className="mt-0.5 block truncate text-xs text-white/35">{p.url}</span>}
          {failed && (
            <span className="mt-0.5 block text-xs text-[#f87171]/90">
              {p.error}{" "}
              {/^https?:\/\//.test(p.url) ? (
                <a href={p.url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()} className="text-white/40 underline hover:text-white/70">
                  Open the link in your browser
                </a>
              ) : (
                <span className="text-white/30">· {p.url}</span>
              )}
            </span>
          )}
          {p.tldr && <span className="mt-0.5 block text-[13px] leading-snug text-white/55">{p.tldr}</span>}
        </span>
        {clickable && <ChevronDown className={cn("mt-1 size-4 shrink-0 text-white/25 transition-transform", open && "rotate-180")} />}
      </button>

      {failed && (
        <div className="flex gap-2 px-3 pb-2.5 pl-9">
          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-[#7c9cff]/90 px-2.5 py-1.5 text-xs font-medium text-black transition hover:bg-[#7c9cff]">
            <Upload className="size-3" />
            Upload PDF
            <input
              type="file"
              accept="application/pdf,.pdf"
              className="hidden"
              onChange={(e) => {
                onUpload(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
          </label>
          <SmallButton onClick={onRetry} icon={<RotateCw className="size-3" />}>Retry</SmallButton>
          <SmallButton onClick={onDelete} icon={<Trash2 className="size-3" />} danger>
            Remove
          </SmallButton>
        </div>
      )}

      <AnimatePresence initial={false}>
        {open && clickable && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.18 }}
            className="overflow-hidden"
          >
            <div className="space-y-4 border-t border-white/[0.06] px-3 py-4 sm:pl-9">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => onRead(!read)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition",
                    read ? "border border-white/[0.1] text-white/60 hover:text-white" : "bg-[#34d399]/90 text-black hover:bg-[#34d399]",
                  )}
                >
                  <Check className="size-3.5" />
                  {read ? `Read ${dayLabel(p.read_at)} · Mark unread` : "Mark read"}
                </button>
                {p.has_pdf && (
                  <Link
                    href={`/papers/read?id=${p.id}`}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#7c9cff]/90 px-3 py-1.5 text-xs font-medium text-black transition hover:bg-[#7c9cff]"
                  >
                    <MessageCircleQuestion className="size-3.5" />
                    Read &amp; ask questions
                  </Link>
                )}
                {p.has_pdf && (
                  <SmallButton href={papersApi.pdfUrl(p.id)} icon={<FileText className="size-3" />}>
                    Saved PDF
                  </SmallButton>
                )}
                {/^https?:\/\//.test(p.url) && (
                  <SmallButton href={p.url} icon={<ExternalLink className="size-3" />}>
                    Original
                  </SmallButton>
                )}
                <SmallButton onClick={onResummarize} icon={<RotateCw className="size-3" />}>
                  Re-summarize
                </SmallButton>
                <span className="ml-auto">
                  <SmallButton onClick={onDelete} icon={<Trash2 className="size-3" />} danger>
                    Delete
                  </SmallButton>
                </span>
              </div>

              {p.authors.length > 0 && <div className="text-xs text-white/40">{p.authors.join(", ")}</div>}

              <label className="block">
                <span className="label mb-1.5 block">My takeaway</span>
                <textarea
                  value={draft ?? p.note}
                  maxLength={MAX_NOTE}
                  onChange={(e) => setDraft(e.target.value)}
                  onBlur={() => {
                    if (draft !== null && draft.trim() !== p.note) onNote(draft);
                    setDraft(null);
                  }}
                  rows={2}
                  placeholder="One line in your own words — future you will thank you."
                  className="w-full resize-y rounded-lg border border-white/[0.08] bg-black/20 px-2.5 py-2 text-sm text-white outline-none placeholder:text-white/25 focus:border-white/20"
                />
              </label>

              <div className="text-sm">
                <MarkdownDoc>{p.summary_md}</MarkdownDoc>
              </div>

              <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-white/30">
                {p.tags.map((t) => (
                  <span key={t} className="rounded-full border border-white/[0.08] px-2 py-0.5">
                    {t}
                  </span>
                ))}
                <span className="ml-auto">
                  {p.level != null && (
                    <span title="Summaries get more technical as you mark more papers on these topics read. Re-summarize to rewrite at your current depth.">
                      Depth: {LEVEL_NAMES[p.level] ?? p.level} ({p.level}/4) ·{" "}
                    </span>
                  )}
                  Added {dayLabel(p.added_at)}
                  {p.model ? ` · summarized by ${p.model}` : ""}
                </span>
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </li>
  );
}

function SmallButton({
  children,
  icon,
  onClick,
  href,
  danger,
}: {
  children: React.ReactNode;
  icon: React.ReactNode;
  onClick?: () => void;
  href?: string;
  danger?: boolean;
}) {
  const cls = cn(
    "inline-flex items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 py-1.5 text-xs transition",
    danger ? "text-white/40 hover:border-[#f87171]/40 hover:text-[#f87171]" : "text-white/60 hover:text-white",
  );
  if (href)
    return (
      <a href={href} target="_blank" rel="noreferrer" className={cls}>
        {icon}
        {children}
      </a>
    );
  return (
    <button type="button" onClick={onClick} className={cls}>
      {icon}
      {children}
    </button>
  );
}


// Floating "ask about this paper" chat, pinned to the bottom-right of the papers column while a summary is open.
// Follows whichever paper is expanded; questions are the same ones the full reader shows.
function AskWindow({ paper, open, onOpen, onClose }: { paper: Paper; open: boolean; onOpen: () => void; onClose: () => void }) {
  return (
    <div className="pointer-events-none sticky bottom-4 z-40 h-0">
      <div className="pointer-events-auto absolute right-0 bottom-0">
        <AnimatePresence mode="wait" initial={false}>
          {open ? (
            <motion.div
              key="panel"
              initial={{ opacity: 0, y: 12, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 12, scale: 0.98 }}
              transition={{ duration: 0.16 }}
              className="flex h-[min(540px,calc(100dvh-7rem))] w-[min(380px,calc(100vw-2.5rem))] origin-bottom-right flex-col overflow-hidden rounded-2xl border border-white/[0.1] bg-[#0b0c10]/95 shadow-2xl shadow-black/60 backdrop-blur"
            >
              <div className="flex items-center gap-2 border-b border-white/[0.06] px-3 py-2">
                <MessageCircleQuestion className="size-4 shrink-0 text-[#7c9cff]" />
                <div className="min-w-0 flex-1">
                  <div className="label leading-none">Ask about</div>
                  <div className="mt-0.5 truncate text-xs text-white/80" title={paper.title}>
                    {paper.title}
                  </div>
                </div>
                <Link
                  href={`/papers/read?id=${paper.id}`}
                  className="rounded-md p-1 text-white/35 hover:bg-white/5 hover:text-white"
                  title="Open with the PDF"
                  aria-label="Open with the PDF"
                >
                  <Maximize2 className="size-3.5" />
                </Link>
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-md p-1 text-white/35 hover:bg-white/5 hover:text-white"
                  title="Minimize"
                  aria-label="Minimize chat"
                >
                  <Minus className="size-3.5" />
                </button>
              </div>
              <PaperAsk key={paper.id} paperId={paper.id} compact autoFocus />
            </motion.div>
          ) : (
            <motion.button
              key="bubble"
              type="button"
              onClick={onOpen}
              initial={{ opacity: 0, scale: 0.9 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.9 }}
              transition={{ duration: 0.14 }}
              className="flex items-center gap-2 rounded-full bg-[#7c9cff] py-2.5 pr-4 pl-3 text-sm font-medium text-black shadow-lg shadow-black/50 transition hover:bg-[#93adff]"
              title={`Ask about “${paper.title}”`}
            >
              <MessageCircleQuestion className="size-4" />
              Ask about this paper
            </motion.button>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}
