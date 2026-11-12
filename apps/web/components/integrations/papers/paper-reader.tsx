"use client";

// Reading view (/papers/read?id=…): the saved PDF on the left; on the right, "Ask" (PaperAsk: questions answered by
// Gemini with the whole PDF + earlier questions as context, saved with the paper) and the "Summary" tab.

import { useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ArrowLeft, Check, Loader2, MessageCircleQuestion, NotebookText } from "lucide-react";
import { toast } from "sonner";
import { MarkdownDoc } from "@/components/integrations/briefing/markdown-doc";
import { cn } from "@/lib/utils";
import { papersApi, paperMeta, type Paper } from "./api";
import { PaperAsk } from "./paper-ask";

export function PaperReader() {
  const id = useSearchParams().get("id");
  const [paper, setPaper] = useState<Paper | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [count, setCount] = useState(0);
  const [tab, setTab] = useState<"ask" | "summary">("ask");

  useEffect(() => {
    if (!id) return;
    papersApi
      .get(id)
      .then(setPaper)
      .catch((e: Error) => setError(e.message));
  }, [id]);

  const toggleRead = async () => {
    if (!paper) return;
    try {
      setPaper(await papersApi.patch(paper.id, { read: paper.status !== "read" }));
    } catch (e) {
      toast.error("Couldn't update the paper", { description: (e as Error).message });
    }
  };

  if (!id) return <Message>No paper selected. <Link className="underline" href="/papers">Back to Papers</Link></Message>;
  if (error) return <Message>Couldn&apos;t open the paper: {error}</Message>;
  if (!paper) return <Message><Loader2 className="mr-2 inline size-4 animate-spin" />Opening…</Message>;

  const read = paper.status === "read";

  return (
    <div className="flex h-[calc(100dvh-3.5rem)] min-h-[420px] flex-col">
      <header className="flex items-center gap-3 border-b border-white/[0.06] px-4 py-2.5">
        <Link href={`/papers?id=${paper.id}`} className="rounded-md p-1 text-white/40 hover:bg-white/5 hover:text-white" aria-label="Back to Papers">
          <ArrowLeft className="size-4" />
        </Link>
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-medium text-white">{paper.title || paper.url}</div>
          {paperMeta(paper) && <div className="truncate text-xs text-white/35">{paperMeta(paper)}</div>}
        </div>
        {(paper.status === "summarized" || read) && (
          <button
            type="button"
            onClick={toggleRead}
            className={cn(
              "inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition",
              read ? "border border-white/[0.1] text-white/60 hover:text-white" : "bg-[#34d399]/90 text-black hover:bg-[#34d399]",
            )}
          >
            <Check className="size-3.5" />
            {read ? "Read · Mark unread" : "Mark read"}
          </button>
        )}
      </header>

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="min-h-[50vh] flex-1 bg-black/30 lg:min-h-0">
          {paper.has_pdf ? (
            <iframe src={papersApi.pdfUrl(paper.id)} title={paper.title} className="size-full border-0" />
          ) : (
            <Message>No saved PDF for this paper.</Message>
          )}
        </div>

        <aside className="flex min-h-0 w-full flex-col border-t border-white/[0.06] lg:w-[440px] lg:border-t-0 lg:border-l">
          <div className="flex gap-1 border-b border-white/[0.06] p-1.5 text-xs">
            <TabButton active={tab === "ask"} onClick={() => setTab("ask")} icon={<MessageCircleQuestion className="size-3.5" />}>
              Ask{count ? ` ${count}` : ""}
            </TabButton>
            <TabButton active={tab === "summary"} onClick={() => setTab("summary")} icon={<NotebookText className="size-3.5" />}>
              Summary
            </TabButton>
          </div>

          {/* both stay mounted so a pending answer survives switching tabs */}
          <div className={cn("min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4 text-sm", tab !== "summary" && "hidden")}>
            {paper.tldr && <p className="text-white/70">{paper.tldr}</p>}
            {paper.note && (
              <p className="rounded-lg border border-white/[0.08] px-3 py-2 text-white/70">
                <span className="label mr-1">My takeaway</span> {paper.note}
              </p>
            )}
            <MarkdownDoc>{paper.summary_md || "_No summary yet._"}</MarkdownDoc>
          </div>
          <div className={cn("flex min-h-0 flex-1 flex-col", tab !== "ask" && "hidden")}>
            <PaperAsk key={paper.id} paperId={paper.id} onCount={setCount} />
          </div>
        </aside>
      </div>
    </div>
  );
}

function TabButton({ active, onClick, icon, children }: { active: boolean; onClick: () => void; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn("inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5", active ? "bg-white/10 text-white" : "text-white/45 hover:text-white/80")}
    >
      {icon}
      {children}
    </button>
  );
}

function Message({ children }: { children: React.ReactNode }) {
  return <div className="flex flex-1 items-center justify-center p-8 text-sm text-white/45">{children}</div>;
}
