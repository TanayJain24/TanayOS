"use client";

// "+ Add class" inside the sidebar's Classes group: a course code (+ optional name), with one-click suggestions for
// course-code folders found next to TanayOS (PurdueSem5/CS373, …) that aren't classes yet.

import { useEffect, useRef, useState } from "react";
import { Plus } from "lucide-react";
import { openTopic } from "@/lib/actions";
import { notifyError } from "@/lib/notify";
import { cn } from "@/lib/utils";
import { detectFolders, type DetectedFolder } from "./classes-api";
import { addClass, openClassSettings } from "./use-classes";

export function AddClassButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex w-full items-center gap-2 rounded-lg py-1.5 pr-2 pl-2 text-left text-[12px] text-white/35 transition-colors hover:bg-white/[0.04] hover:text-white/75"
    >
      <span className="flex size-[18px] shrink-0 items-center justify-center rounded-[5px] border border-dashed border-white/25">
        <Plus className="size-3" />
      </span>
      Add class
    </button>
  );
}

export function AddClassForm({ onDone }: { onDone: () => void }) {
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [found, setFound] = useState<DetectedFolder[]>([]);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let live = true;
    detectFolders()
      .then((f) => live && setFound(f.filter((x) => !x.exists)))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  const create = async (body: { code: string; name?: string; folder?: string; aliases?: string[] }) => {
    if (busy) return;
    setBusy(true);
    try {
      const c = await addClass(body);
      onDone();
      await openTopic(c.id);
      openClassSettings(c.id, "directions");
    } catch (err) {
      notifyError("Couldn't add the class", err);
      setBusy(false);
    }
  };

  const submit = () => {
    const c = code.trim();
    if (!c) return onDone();
    void create({ code: c, ...(name.trim() ? { name: name.trim() } : {}) });
  };

  return (
    <div
      ref={ref}
      className="my-1 space-y-1.5 rounded-lg border border-white/[0.08] bg-white/[0.03] p-2"
      onKeyDown={(e) => {
        if (e.key === "Escape") onDone();
      }}
    >
      <div className="flex gap-1.5">
        <input
          autoFocus
          value={code}
          onChange={(e) => setCode(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && submit()}
          placeholder="CS 373"
          aria-label="Course code"
          className="w-[4.5rem] min-w-0 rounded-md bg-white/[0.06] px-2 py-1 font-mono text-[12px] text-white outline-none placeholder:text-white/25 focus:bg-white/[0.09]"
        />
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && submit()}
          placeholder="Name (optional)"
          aria-label="Course name"
          className="min-w-0 flex-1 rounded-md bg-white/[0.06] px-2 py-1 text-[12px] text-white outline-none placeholder:text-white/25 focus:bg-white/[0.09]"
        />
      </div>
      {found.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {found.map((f) => (
            <button
              key={f.code}
              type="button"
              disabled={busy}
              title={f.folder}
              onClick={() => void create({ code: f.code, folder: f.folder, aliases: f.alt_codes })}
              className="rounded-full border border-white/[0.1] px-2 py-0.5 font-mono text-[10.5px] text-white/60 transition-colors hover:border-white/25 hover:text-white"
            >
              + {f.display_code}
            </button>
          ))}
        </div>
      )}
      <div className="flex justify-end gap-1 text-[11.5px]">
        <button type="button" className="rounded px-1.5 py-0.5 text-white/45 hover:bg-white/5" onClick={onDone}>
          Cancel
        </button>
        <button
          type="button"
          disabled={busy || !code.trim()}
          onClick={submit}
          className={cn("rounded px-2 py-0.5 text-white/85 hover:bg-white/10", (busy || !code.trim()) && "opacity-40")}
        >
          {busy ? "Adding…" : "Add"}
        </button>
      </div>
    </div>
  );
}
