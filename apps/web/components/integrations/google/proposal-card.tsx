"use client";

// A pending calendar change (create / move / delete). Nothing touches Google until "Confirm".

import { useState } from "react";
import { motion } from "framer-motion";
import { Check, Loader2, X } from "lucide-react";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { googleApi, type Proposal } from "./api";

/** Renders the server's preview (only **bold** is markup). */
export function PreviewText({ text, className }: { text: string; className?: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return (
    <span className={className}>
      {parts.map((p, i) =>
        p.startsWith("**") && p.endsWith("**") ? (
          <strong key={i} className="font-medium text-white">
            {p.slice(2, -2)}
          </strong>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </span>
  );
}

export function ProposalCard({
  proposal,
  onDone,
  onDismiss,
}: {
  proposal: Proposal;
  onDone?: (p: Proposal) => void;
  onDismiss?: (p: Proposal) => void;
}) {
  const [busy, setBusy] = useState<"confirm" | "cancel" | null>(null);
  const tone = proposal.action === "delete" ? "#f87171" : "#7c9cff";

  const run = async (kind: "confirm" | "cancel") => {
    setBusy(kind);
    try {
      const p = kind === "confirm" ? await googleApi.confirm(proposal.id) : await googleApi.cancel(proposal.id);
      if (kind === "confirm") {
        toast.success(proposal.action === "delete" ? "Deleted from your calendar" : "Saved to your calendar");
        onDone?.(p);
      } else onDismiss?.(p);
    } catch (e) {
      toast.error("Calendar change failed", { description: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 4 }}
      animate={{ opacity: 1, y: 0 }}
      className="rounded-lg border p-3"
      style={{ borderColor: `${tone}40`, background: `linear-gradient(180deg, ${tone}14, transparent)` }}
    >
      <div className="label mb-1.5" style={{ color: `${tone}cc` }}>
        Pending change · needs your confirm
      </div>
      <PreviewText text={proposal.preview} className="block text-[13px] leading-relaxed text-white/70" />
      <div className="mt-3 flex items-center gap-2">
        <button
          type="button"
          disabled={busy !== null}
          onClick={() => run("confirm")}
          className={cn(
            "flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[12px] font-medium text-black transition-opacity disabled:opacity-50",
          )}
          style={{ background: tone }}
        >
          {busy === "confirm" ? <Loader2 className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
          Confirm
        </button>
        <button
          type="button"
          disabled={busy !== null}
          onClick={() => run("cancel")}
          className="flex items-center gap-1.5 rounded-lg border border-white/[0.08] px-3 py-1.5 text-[12px] text-white/60 hover:border-white/15 hover:text-white/90 disabled:opacity-50"
        >
          {busy === "cancel" ? <Loader2 className="size-3.5 animate-spin" /> : <X className="size-3.5" />}
          Cancel
        </button>
      </div>
    </motion.div>
  );
}
