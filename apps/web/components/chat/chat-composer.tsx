"use client";

import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { ArrowUp, ImagePlus, X } from "lucide-react";
import { toast } from "sonner";
import { sendChat } from "@/lib/actions";
import { useStore } from "@/lib/store";
import type { ChatAttachment } from "@/lib/types";
import { cn } from "@/lib/utils";

const MAX_IMAGE_BYTES = 8 * 1024 * 1024;
const SLASH = ["/projects", "/agents", "/status", "/start <project> <prompt>", "/stop <agent>", "/usage", "/models"];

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
  const fileRef = useRef<HTMLInputElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);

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
    if ((!message && !images.length) || pending) return;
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

  const showSlash = text.startsWith("/") && !text.includes(" ");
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
        {slashMatches.length > 0 && (
          <motion.div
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
          value={text}
          autoFocus={autoFocus}
          rows={1}
          placeholder="Message TanayOS…  (/ for commands)"
          onChange={(e) => {
            setText(e.target.value);
            autosize(e.target);
          }}
          onPaste={(e) => {
            const files = Array.from(e.clipboardData.files);
            if (files.some((f) => f.type.startsWith("image/"))) {
              e.preventDefault();
              void addFiles(files);
            }
          }}
          onKeyDown={(e) => {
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
        <button
          type="button"
          onClick={() => void submit()}
          disabled={pending || (!text.trim() && !images.length)}
          className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-white text-black transition-all hover:bg-white/90 disabled:bg-white/10 disabled:text-white/30"
          aria-label="Send"
        >
          <ArrowUp className="size-4" />
        </button>
      </div>
    </div>
  );
}
