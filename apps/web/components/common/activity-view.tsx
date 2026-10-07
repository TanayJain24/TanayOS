"use client";

import { useState } from "react";
import { useStore } from "@/lib/store";
import { cn } from "@/lib/utils";
import { EventFeed } from "./event-feed";
import { Page, PageHeader } from "./page";

const KINDS = ["all", "agent", "task", "chat", "model", "usage", "git", "project"] as const;

export function ActivityView() {
  const events = useStore((s) => s.events);
  const [kind, setKind] = useState<(typeof KINDS)[number]>("all");
  const visible = kind === "all" ? events : events.filter((e) => e.type.startsWith(kind + "."));
  return (
    <Page className="max-w-4xl">
      <PageHeader eyebrow="activity" title="Activity" description="Live event stream from the orchestrator." />
      <div className="mb-4 flex flex-wrap gap-1">
        {KINDS.map((k) => (
          <button
            key={k}
            type="button"
            onClick={() => setKind(k)}
            className={cn(
              "rounded-md px-2.5 py-1 font-mono text-[11px] transition-colors",
              kind === k ? "bg-white/[0.08] text-white" : "text-white/40 hover:text-white/75",
            )}
          >
            {k}
          </button>
        ))}
      </div>
      <div className="panel px-4 py-1">
        <EventFeed events={visible} />
      </div>
    </Page>
  );
}
