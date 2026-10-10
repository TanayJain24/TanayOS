"use client";

// One memory: text (click to edit inline), kind, pin, delete; auto-captured items show "Keep" for review.

import { useEffect, useRef, useState } from "react";
import { Check, Pin, PinOff, Sparkles, Trash2 } from "lucide-react";
import { relTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { KINDS, MAX_TEXT, type MemoryItem, type MemoryKind } from "./api";

export function MemoryRow({
  item,
  now,
  onSave,
  onPin,
  onDelete,
  onKeep,
}: {
  item: MemoryItem;
  now: number;
  onSave: (patch: { text?: string; kind?: MemoryKind }) => Promise<boolean>;
  onPin: (pinned: boolean) => void;
  onDelete: () => void;
  onKeep: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(item.text);
  const ref = useRef<HTMLTextAreaElement>(null);
  const kind = KINDS.find((k) => k.id === item.kind) ?? KINDS[1];
  const review = item.origin === "auto" && !item.reviewed;

  useEffect(() => {
    if (editing) requestAnimationFrame(() => ref.current?.focus());
  }, [editing]);

  const commit = async () => {
    const t = draft.trim();
    if (!t || t === item.text) return setEditing(false);
    if (await onSave({ text: t })) setEditing(false);
  };

  const cycleKind = () => {
    const i = KINDS.findIndex((k) => k.id === item.kind);
    void onSave({ kind: KINDS[(i + 1) % KINDS.length].id });
  };

  return (
    <li
      className={cn(
        "group flex items-start gap-2.5 rounded-lg border px-2.5 py-2 transition-colors",
        review ? "border-[#facc15]/25 bg-[#facc15]/[0.04]" : "border-transparent hover:border-white/[0.06] hover:bg-white/[0.02]",
      )}
    >
      <button
        type="button"
        onClick={() => onPin(!item.pinned)}
        title={item.pinned ? "Pinned — always included. Click to unpin" : "Pin — always include this"}
        aria-label={item.pinned ? "Unpin memory" : "Pin memory"}
        aria-pressed={item.pinned}
        className={cn("mt-0.5 shrink-0 rounded p-0.5", item.pinned ? "text-[#7c9cff]" : "text-white/20 hover:text-white/60")}
      >
        {item.pinned ? <Pin className="size-3.5 fill-current" /> : <Pin className="size-3.5" />}
      </button>

      <div className="min-w-0 flex-1">
        {editing ? (
          <div>
            <textarea
              ref={ref}
              autoFocus
              onFocus={(e) => e.currentTarget.select()}
              value={draft}
              maxLength={MAX_TEXT}
              rows={Math.min(4, Math.max(1, Math.ceil(draft.length / 70)))}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void commit();
                }
                if (e.key === "Escape") setEditing(false);
              }}
              onBlur={() => void commit()}
              aria-label="Edit memory"
              className="w-full resize-none rounded-md border border-white/10 bg-black/30 px-2 py-1 text-[13px] text-white/90 outline-none focus:border-[#7c9cff]/50"
            />
            <div className="mt-0.5 text-right font-mono text-[10px] text-white/30">
              {draft.length}/{MAX_TEXT} · Enter to save · Esc to cancel
            </div>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => {
              setDraft(item.text); // start from the latest text each time editing opens
              setEditing(true);
            }}
            aria-label={`${item.text} (click to edit)`}
            title="Click to edit"
            className="block w-full cursor-text text-left text-[13px] leading-snug break-words text-white/80 hover:text-white"
          >
            {item.text}
          </button>
        )}
        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10.5px] text-white/30">
          <button
            type="button"
            onClick={cycleKind}
            title="Change kind"
            className="rounded-full border px-1.5 py-px font-mono"
            style={{ color: kind.color, borderColor: `${kind.color}40` }}
          >
            {kind.label.toLowerCase()}
          </button>
          {review && (
            <span className="inline-flex items-center gap-1 text-[#facc15]/80">
              <Sparkles className="size-3" /> auto-captured · {Math.round(item.confidence * 100)}% sure
            </span>
          )}
          {item.origin === "explicit" && <span>from chat</span>}
          <span>added {relTime(item.created_at, now)}</span>
          {item.last_used_at && <span>used {relTime(item.last_used_at, now)}</span>}
        </div>
      </div>

      <div className={cn("flex shrink-0 items-center gap-0.5", !review && "opacity-0 group-focus-within:opacity-100 group-hover:opacity-100")}>
        {review && (
          <button
            type="button"
            onClick={onKeep}
            className="flex items-center gap-1 rounded-md border border-white/10 px-1.5 py-0.5 text-[11px] text-white/70 hover:border-white/20 hover:text-white"
          >
            <Check className="size-3" /> Keep
          </button>
        )}
        {item.pinned && !review && (
          <button type="button" onClick={() => onPin(false)} aria-label="Unpin" className="rounded p-1 text-white/30 hover:text-white/70">
            <PinOff className="size-3.5" />
          </button>
        )}
        <button
          type="button"
          onClick={onDelete}
          aria-label="Delete memory"
          title="Delete"
          className="rounded p-1 text-white/30 hover:text-[#f87171]"
        >
          <Trash2 className="size-3.5" />
        </button>
      </div>
    </li>
  );
}
