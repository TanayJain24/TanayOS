"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2, Play } from "lucide-react";
import { toast } from "sonner";
import { startAgent } from "@/lib/actions";
import { notifyError } from "@/lib/notify";
import { useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";

export function StartAgentDialog({
  open,
  onOpenChange,
  projectId,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  projectId?: string;
}) {
  const projects = useStore((s) => s.projects);
  const router = useRouter();
  const [selected, setSelected] = useState<string | null>(null);
  const [prompt, setPrompt] = useState("");
  const [worktree, setWorktree] = useState(false);
  const [busy, setBusy] = useState(false);
  const target = projectId ?? selected ?? projects[0]?.id ?? "";
  const project = projects.find((p) => p.id === target);

  const submit = async () => {
    if (!prompt.trim() || !target) return;
    setBusy(true);
    try {
      const res = await startAgent(target, prompt.trim(), worktree);
      onOpenChange(false);
      setPrompt("");
      if ("queued" in res) {
        toast.message(`Queued #${res.position}`, {
          description: `${project?.name ?? "This project"} already has an agent editing the folder. This starts when it frees up.`,
        });
        router.push(`/projects/${target}`);
      } else router.push(`/agents/${res.id}`);
    } catch (err) {
      notifyError("Couldn't start agent", err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="border-white/10 bg-[#0d0f14] sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Start a Claude Code agent</DialogTitle>
          <DialogDescription>{project ? <span className="font-mono text-xs">{project.path}</span> : "Pick a project."}</DialogDescription>
        </DialogHeader>

        {!projectId && (
          <div className="flex flex-wrap gap-1.5">
            {projects.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => setSelected(p.id)}
                className={cn(
                  "flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors",
                  p.id === target ? "border-white/25 bg-white/[0.08] text-white" : "border-white/[0.07] text-white/50 hover:text-white/80",
                )}
              >
                <span className="size-1.5 rounded-full" style={{ background: p.color ?? "#c9c9d6" }} />
                {p.name}
              </button>
            ))}
          </div>
        )}

        <textarea
          autoFocus
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void submit();
          }}
          placeholder="Describe the task…"
          rows={5}
          className="w-full resize-none rounded-lg border border-white/10 bg-black/30 p-3 text-sm text-white/90 outline-none placeholder:text-white/30 focus:border-white/25"
        />

        <label className="flex cursor-pointer items-center gap-2 text-xs text-white/55 select-none">
          <input type="checkbox" checked={worktree} onChange={(e) => setWorktree(e.target.checked)} className="accent-[#7c9cff]" />
          Run in a separate git worktree
        </label>

        <div className="flex items-center justify-between gap-2">
          <span className="font-mono text-[10px] text-white/30">⌘↵ to start</span>
          <div className="flex gap-2">
            <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={busy || !prompt.trim() || !target}>
              {busy ? <Loader2 className="animate-spin" /> : <Play />} Start
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
