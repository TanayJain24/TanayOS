"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { ArrowUp, ImagePlus, X } from "lucide-react";
import { toast } from "sonner";
import { ATTENTION, ATTENTION_PRIORITY } from "@/lib/attention";
import { sendChat } from "@/lib/actions";
import { PROJECT_STATUS_COLOR } from "@/lib/format";
import { acceptMention, mentionAt, mentionedProjects, rankMentions, removeMention, type MentionCandidate } from "@/lib/mentions";
import { useStore } from "@/lib/store";
import type { ChatAttachment } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useRailItems } from "@/components/shell/project-rail";
import { useCurrentTopic } from "./topic-picker";

const MAX_IMAGE_BYTES = 8 * 1024 * 1024;
const SLASH = ["/projects", "/agents", "/status", "/start <project> <prompt>", "/stop <agent>", "/usage", "/models", "/paper <pdf link>", "/papers", "/help"];

interface Pending extends ChatAttachment {
  preview: string;
  name: string;
}

function readImage(file: File): Promise<Pending> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const url = String(reader.result);
      resolve({ kind: "image", mime: file.type || "image/png", data_b64: url.split(",")[1] ?? "", preview: url, name: file.name || "pasted image" });
    };
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

export function ChatComposer({ hero, autoFocus }: { hero?: boolean; autoFocus?: boolean }) {
  const [text, setText] = useState("");
  const [images, setImages] = useState<Pending[]>([]);
  const [dragging, setDragging] = useState(false);
  const pending = useStore((s) => s.chatPending);
  // follow-ups default to the chat's topic (an @mention still overrides)
  const topic = useCurrentTopic();
  // offline: keep typing, but never send (no fake replies); "connecting" resolves within ~1.5s
  const connMode = useStore((s) => s.mode);
  const offline = connMode === "offline" || connMode === "connecting";
  const fileRef = useRef<HTMLInputElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const listId = useId();

  // ---- @project mentions ----
  const [caret, setCaret] = useState(0);
  const [focused, setFocused] = useState(!!autoFocus);
  /** "@" position the user closed with Esc (stays closed until a new token starts) */
  const [dismissedAt, setDismissedAt] = useState<number | null>(null);
  /** highlighted option; tied to the query so it resets to 0 whenever the query changes */
  const [active, setActive] = useState<{ key: string; idx: number }>({ key: "", idx: 0 });
  const pendingCaret = useRef<number | null>(null);
  const railItems = useRailItems();
  const projects = useStore((s) => s.projects);
  const candidates = useMemo<MentionCandidate[]>(
    () =>
      railItems.map((x) => {
        const top = x.attention[0];
        return {
          project: x.project,
          attention: top ? { label: ATTENTION[top.kind].label, color: ATTENTION[top.kind].color } : null,
          rank: top ? ATTENTION_PRIORITY.indexOf(top.kind) : Infinity,
        };
      }),
    [railItems],
  );
  const token = mentionAt(text, Math.min(caret, text.length));
  const mentionMatches = focused && token && token.start !== dismissedAt ? rankMentions(candidates, token.query) : [];
  const mentionOpen = mentionMatches.length > 0;
  const activeKey = token ? `${token.start}:${token.query}` : "";
  const activeIdx = active.key === activeKey ? Math.min(active.idx, mentionMatches.length - 1) : 0;
  const mentioned = useMemo(() => mentionedProjects(text, projects), [text, projects]);

  const syncCaret = (el: HTMLTextAreaElement) => setCaret(el.selectionStart ?? el.value.length);

  const applyText = (next: string, nextCaret: number) => {
    setText(next);
    setCaret(nextCaret);
    pendingCaret.current = nextCaret;
  };
  // put the caret where an accepted mention / removed chip left it (after React commits the new value)
  useEffect(() => {
    const el = taRef.current;
    const pos = pendingCaret.current;
    if (!el || pos === null) return;
    pendingCaret.current = null;
    el.focus();
    el.setSelectionRange(pos, pos);
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [text]);

  const accept = (idx: number) => {
    const pick = mentionMatches[idx];
    if (!token || !pick) return;
    const next = acceptMention(text, token, pick.project.id);
    applyText(next.text, next.caret);
  };

  // "Answer" on the project rail pre-fills "@<project> " (applied once per nonce, then focused + consumed)
  const draft = useStore((s) => s.composerDraft);
  const [seenDraft, setSeenDraft] = useState<number | null>(null);
  if (draft && draft.nonce !== seenDraft) {
    setSeenDraft(draft.nonce);
    setText(draft.text);
  }
  useEffect(() => {
    if (!draft) return;
    const el = taRef.current;
    if (el) {
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
    }
    useStore.getState().set({ composerDraft: null });
  }, [draft]);

  const addFiles = async (files: FileList | File[]) => {
    const list = Array.from(files).filter((f) => f.type.startsWith("image/"));
    const tooBig = list.filter((f) => f.size > MAX_IMAGE_BYTES);
    if (tooBig.length) toast.error("Image too large", { description: "Max 8 MB per image." });
    const loaded = await Promise.all(list.filter((f) => f.size <= MAX_IMAGE_BYTES).map(readImage));
    if (loaded.length) setImages((prev) => [...prev, ...loaded].slice(0, 4));
  };

  const submit = async () => {
    const message = text.trim();
    if ((!message && !images.length) || pending || offline) return;
    const attachments: ChatAttachment[] = images.map(({ kind, mime, data_b64 }) => ({ kind, mime, data_b64 }));
    setText("");
    setImages([]);
    if (taRef.current) taRef.current.style.height = "";
    await sendChat(message, attachments);
  };

  const autosize = (el: HTMLTextAreaElement) => {
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  };

  const showSlash = !mentionOpen && text.startsWith("/") && !text.includes(" ");
  const slashMatches = showSlash ? SLASH.filter((s) => s.startsWith(text.split(" ")[0])) : [];

  return (
    <div
      className={cn(
        "relative rounded-2xl border bg-[#0c0e13]/90 backdrop-blur transition-all",
        dragging ? "border-[#7c9cff]/60 shadow-[0_0_0_4px_rgb(124_156_255/0.12)]" : "border-white/[0.09] focus-within:border-white/20",
        hero && "shadow-[0_20px_60px_-20px_rgb(0_0_0/0.9)]",
      )}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        void addFiles(e.dataTransfer.files);
      }}
    >
      <AnimatePresence>
        {mentionOpen && (
          <motion.div
            key="mentions"
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.12 }}
            className="absolute right-0 bottom-full left-0 z-20 mb-2 rounded-xl border border-white/10 bg-[#0f1117] p-1.5 shadow-2xl"
          >
            <div className="px-2.5 pt-0.5 pb-1 text-[10px] tracking-wider text-white/30 uppercase">Projects</div>
            <div id={listId} role="listbox" aria-label="Mention a project">
              {mentionMatches.map((c, i) => {
                const p = c.project;
                return (
                  <div
                    key={p.id}
                    id={`${listId}-opt-${p.id}`}
                    role="option"
                    aria-selected={i === activeIdx}
                    onMouseDown={(e) => {
                      e.preventDefault(); // keep focus in the textarea
                      accept(i);
                    }}
                    onMouseMove={() => i !== activeIdx && setActive({ key: activeKey, idx: i })}
                    className={cn(
                      "flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-xs",
                      i === activeIdx ? "bg-white/[0.08] text-white" : "text-white/70",
                    )}
                  >
                    <span className="size-2.5 shrink-0 rounded-full" style={{ background: p.color ?? "#c9c9d6" }} aria-hidden />
                    <span className="truncate font-medium">{p.name}</span>
                    <span className="truncate font-mono text-[11px] text-white/35">@{p.id}</span>
                    <span className="ml-auto flex shrink-0 items-center gap-2">
                      {c.attention && (
                        <span
                          className="rounded-full px-1.5 py-px text-[10px]"
                          style={{ color: c.attention.color, background: `${c.attention.color}1f` }}
                        >
                          {c.attention.label}
                        </span>
                      )}
                      <span
                        className="size-1.5 rounded-full"
                        style={{ background: PROJECT_STATUS_COLOR[p.status] }}
                        title={p.status.toLowerCase()}
                        aria-label={p.status.toLowerCase()}
                      />
                    </span>
                  </div>
                );
              })}
            </div>
          </motion.div>
        )}
        {slashMatches.length > 0 && (
          <motion.div
            key="slash"
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            className="absolute right-0 bottom-full left-0 mb-2 rounded-xl border border-white/10 bg-[#0f1117] p-1.5 shadow-2xl"
          >
            {slashMatches.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => {
                  setText(s.split(" ")[0] + " ");
                  taRef.current?.focus();
                }}
                className="block w-full rounded-lg px-2.5 py-1.5 text-left font-mono text-xs text-white/70 hover:bg-white/[0.06] hover:text-white"
              >
                {s}
              </button>
            ))}
          </motion.div>
        )}
      </AnimatePresence>

      {mentioned.length > 0 && (
        <div className="flex flex-wrap gap-1.5 px-3 pt-2.5" aria-label="Mentioned projects">
          {mentioned.map((p) => (
            <span
              key={p.id}
              className="flex items-center gap-1.5 rounded-full border py-0.5 pr-1 pl-2 text-[11px] text-white/80"
              style={{ borderColor: `${p.color ?? "#c9c9d6"}55`, background: `${p.color ?? "#c9c9d6"}14` }}
            >
              <span className="size-1.5 rounded-full" style={{ background: p.color ?? "#c9c9d6" }} aria-hidden />
              {p.name}
              <button
                type="button"
                onClick={() => {
                  const next = removeMention(text, p, projects);
                  applyText(next, next.length);
                }}
                className="rounded-full p-0.5 text-white/40 hover:bg-white/10 hover:text-white"
                aria-label={`Remove @${p.id}`}
              >
                <X className="size-3" />
              </button>
            </span>
          ))}
        </div>
      )}

      {images.length > 0 && (
        <div className="flex gap-2 px-3 pt-3">
          {images.map((img, i) => (
            <div key={i} className="group relative size-14 overflow-hidden rounded-lg border border-white/10">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={img.preview} alt={img.name} className="h-full w-full object-cover" />
              <button
                type="button"
                onClick={() => setImages((prev) => prev.filter((_, j) => j !== i))}
                className="absolute top-0.5 right-0.5 rounded-full bg-black/70 p-0.5 text-white opacity-0 transition-opacity group-hover:opacity-100"
                aria-label="Remove image"
              >
                <X className="size-3" />
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="flex items-end gap-2 p-2">
        <button
          type="button"
          onClick={() => fileRef.current?.click()}
          className="flex size-9 shrink-0 items-center justify-center rounded-xl text-white/40 transition-colors hover:bg-white/[0.06] hover:text-white/80"
          aria-label="Attach image"
        >
          <ImagePlus className="size-4" />
        </button>
        <input
          ref={fileRef}
          type="file"
          accept="image/*"
          multiple
          hidden
          onChange={(e) => {
            if (e.target.files) void addFiles(e.target.files);
            e.target.value = "";
          }}
        />
        <textarea
          ref={taRef}
          data-composer=""
          value={text}
          autoFocus={autoFocus}
          rows={1}
          placeholder={
            topic.kind === "general" ? "Message TanayOS…  (/ for commands, @ for projects)" : `Message ${topic.title}…  (@ to target another project)`
          }
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={mentionOpen}
          aria-controls={mentionOpen ? listId : undefined}
          aria-activedescendant={mentionOpen ? `${listId}-opt-${mentionMatches[activeIdx].project.id}` : undefined}
          onChange={(e) => {
            const prevTok = token;
            setText(e.target.value);
            syncCaret(e.target);
            const nextTok = mentionAt(e.target.value, e.target.selectionStart ?? e.target.value.length);
            if (dismissedAt !== null && (!nextTok || nextTok.start !== prevTok?.start)) setDismissedAt(null);
            autosize(e.target);
          }}
          onSelect={(e) => syncCaret(e.currentTarget)}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          onPaste={(e) => {
            const files = Array.from(e.clipboardData.files);
            if (files.some((f) => f.type.startsWith("image/"))) {
              e.preventDefault();
              void addFiles(files);
            }
          }}
          onKeyDown={(e) => {
            if (mentionOpen && !e.nativeEvent.isComposing) {
              const n = mentionMatches.length;
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                setActive({ key: activeKey, idx: (activeIdx + (e.key === "ArrowDown" ? 1 : n - 1)) % n });
                return;
              }
              if ((e.key === "Enter" && !e.shiftKey) || (e.key === "Tab" && !e.shiftKey)) {
                e.preventDefault();
                accept(activeIdx);
                return;
              }
              if (e.key === "Escape") {
                e.preventDefault();
                e.stopPropagation();
                if (token) setDismissedAt(token.start);
                return;
              }
            }
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void submit();
            }
          }}
          className={cn(
            "max-h-[220px] min-h-9 flex-1 resize-none bg-transparent py-2 text-white/90 outline-none placeholder:text-white/30",
            hero ? "text-[15px]" : "text-sm",
          )}
        />
        <Tooltip>
          <TooltipTrigger render={<span className="shrink-0" />} tabIndex={offline ? 0 : -1}>
            <button
              type="button"
              onClick={() => void submit()}
              disabled={offline || pending || (!text.trim() && !images.length)}
              className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-white text-black transition-all hover:bg-white/90 disabled:bg-white/10 disabled:text-white/30"
              aria-label={offline ? "Send (backend offline)" : "Send"}
            >
              <ArrowUp className="size-4" />
            </button>
          </TooltipTrigger>
          {offline && <TooltipContent side="top">{connMode === "offline" ? "backend offline" : "connecting to backend…"}</TooltipContent>}
        </Tooltip>
      </div>
    </div>
  );
}
