"use client";

// Q&A about one paper (Gemini sees the whole PDF + earlier questions; saved with the paper). Used by the reader's
// "Ask" tab and the floating chat window on the Papers page. Render with key={paperId} so switching papers resets it.

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUp, Loader2, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { MarkdownDoc } from "@/components/integrations/briefing/markdown-doc";
import { cn } from "@/lib/utils";
import { MAX_QUESTION, papersApi, type PaperQA } from "./api";

const STARTERS = [
  "Explain the main idea like I'm new to this field",
  "What does Figure 1 show?",
  "Walk me through the method with a tiny example",
  "Which part of this paper is hardest for a beginner, and why?",
];

export function PaperAsk({
  paperId,
  compact = false,
  autoFocus = false,
  onCount,
}: {
  paperId: string;
  compact?: boolean;
  autoFocus?: boolean;
  onCount?: (n: number) => void;
}) {
  const [qa, setQa] = useState<PaperQA[] | null>(null);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  const scrollDown = useCallback(() => {
    requestAnimationFrame(() => scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" }));
  }, []);

  useEffect(() => {
    let alive = true;
    papersApi
      .qa(paperId)
      .then((r) => {
        if (!alive) return;
        setQa(r.items);
        scrollDown();
      })
      .catch(() => alive && setQa([]));
    return () => {
      alive = false;
    };
  }, [paperId, scrollDown]);

  useEffect(() => {
    if (qa) onCount?.(qa.length);
  }, [qa, onCount]);

  useEffect(() => {
    if (autoFocus) input.current?.focus();
  }, [autoFocus]);

  const ask = async (q: string) => {
    const question = q.trim();
    if (!question || pending) return;
    setPending(question);
    setDraft("");
    scrollDown();
    try {
      const item = await papersApi.ask(paperId, question);
      setQa((cur) => [...(cur ?? []), item]);
      scrollDown();
    } catch (e) {
      setDraft(question); // give the question back so nothing is lost
      toast.error("Couldn't get an answer", { description: (e as Error).message });
    } finally {
      setPending(null);
      input.current?.focus();
    }
  };

  const remove = async (qid: string) => {
    try {
      await papersApi.deleteQa(paperId, qid);
      setQa((cur) => (cur ?? []).filter((x) => x.id !== qid));
    } catch (e) {
      toast.error("Couldn't delete", { description: (e as Error).message });
    }
  };

  const bubble = "max-w-[85%] rounded-2xl rounded-tr-sm bg-white/[0.08] px-3 py-2 whitespace-pre-wrap text-white";

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div ref={scroller} className={cn("min-h-0 flex-1 overflow-y-auto", compact ? "space-y-4 px-3 py-3" : "space-y-5 px-4 py-4")}>
        {qa === null && (
          <div className="flex items-center gap-2 text-xs text-white/35">
            <Loader2 className="size-3.5 animate-spin" /> Loading…
          </div>
        )}
        {qa?.length === 0 && !pending && (
          <div className="space-y-3">
            <p className={cn("text-white/45", compact ? "text-xs" : "text-sm")}>
              Ask anything about this paper — Gemini sees the whole PDF and your earlier questions.
            </p>
            <div className="flex flex-col gap-1.5">
              {(compact ? STARTERS.slice(0, 3) : STARTERS).map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => void ask(s)}
                  className="rounded-lg border border-white/[0.08] px-3 py-2 text-left text-xs text-white/60 transition hover:border-white/20 hover:text-white"
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        )}
        {qa?.map((x) => (
          <div key={x.id} className="group space-y-2">
            <div className="flex items-start justify-end gap-2">
              <button
                type="button"
                onClick={() => void remove(x.id)}
                className="mt-1.5 rounded p-0.5 text-white/0 transition group-hover:text-white/30 hover:!text-[#f87171]"
                aria-label="Delete this question"
                title="Delete this question"
              >
                <Trash2 className="size-3" />
              </button>
              <div className={cn(bubble, compact ? "text-[13px]" : "text-sm")}>{x.question}</div>
            </div>
            <div className={cn("text-white/85", compact ? "text-[13px]" : "text-sm")}>
              <MarkdownDoc>{x.answer}</MarkdownDoc>
            </div>
          </div>
        ))}
        {pending && (
          <div className="space-y-2">
            <div className="flex justify-end">
              <div className={cn(bubble, compact ? "text-[13px]" : "text-sm")}>{pending}</div>
            </div>
            <div className="flex items-center gap-2 text-xs text-white/40">
              <Loader2 className="size-3.5 animate-spin" /> Reading the paper to answer…
            </div>
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void ask(draft);
        }}
        className={cn("border-t border-white/[0.06]", compact ? "p-2" : "p-3")}
      >
        <div className="flex items-end gap-2 rounded-xl border border-white/[0.1] bg-black/20 p-2 focus-within:border-white/25">
          <textarea
            ref={input}
            value={draft}
            maxLength={MAX_QUESTION}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void ask(draft);
              }
            }}
            rows={compact ? 1 : 2}
            placeholder={compact ? "Ask about this paper…" : "Ask about this paper… (paste a confusing sentence)"}
            className="max-h-32 min-h-[1.75rem] flex-1 resize-none bg-transparent px-1 text-sm text-white outline-none placeholder:text-white/25"
          />
          <button
            type="submit"
            disabled={!draft.trim() || !!pending}
            className="rounded-lg bg-white/90 p-1.5 text-black transition hover:bg-white disabled:opacity-30"
            aria-label="Ask"
          >
            {pending ? <Loader2 className="size-4 animate-spin" /> : <ArrowUp className="size-4" />}
          </button>
        </div>
      </form>
    </div>
  );
}
