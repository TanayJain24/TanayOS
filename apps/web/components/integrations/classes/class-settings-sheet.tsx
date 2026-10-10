"use client";

// "Class settings": a right-side sheet with tabs Directions / CLAUDE.md / Context / Folder. The three markdown files
// live in data/classes/<code>/ on the server; directions + context go into every answer in the class chat, CLAUDE.md
// into Claude runs in the class folder.

import { useCallback, useEffect, useMemo, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { AlertTriangle, Check, FolderOpen, Loader2, Trash2, X } from "lucide-react";
import { notifyError } from "@/lib/notify";
import { cn } from "@/lib/utils";
import { getClass, saveClassFile, type ClassFileKey, type ClassInfo } from "./classes-api";
import { ClassMonogram } from "./class-icons";
import { monogramOf, patchClass, removeClass, useClassesStore } from "./use-classes";

type Tab = "directions" | "claude_md" | "context" | "folder";

const TABS: { id: Tab; label: string }[] = [
  { id: "directions", label: "Directions" },
  { id: "claude_md", label: "CLAUDE.md" },
  { id: "context", label: "Context" },
  { id: "folder", label: "Folder" },
];

const HELP: Record<ClassFileKey, { hint: string; placeholder: string }> = {
  directions: {
    hint: "How TanayOS should help with this class. Added to every answer in this class's chat (and to Claude runs).",
    placeholder: "- Explain step by step.\n- For graded homework, don't give final answers: give hints and check my work.",
  },
  claude_md: {
    hint: "Instructions for Claude Code when it works in this class's folder (\"write a script for hw2\").",
    placeholder: "- Use only numpy and matplotlib.\n- Keep each homework in its own hwN/ folder.\n- Match the starter code's style.",
  },
  context: {
    hint: "Syllabus notes: professor, TAs, grading, policies, topics so far. Added to answers in this class's chat.",
    placeholder: "Professor: …\nOffice hours: …\nGrading: homework 40%, midterm 25%, final 35%\nLate policy: …",
  },
};

export function ClassSettingsSheet() {
  const id = useClassesStore((s) => s.settingsFor);
  const tab = useClassesStore((s) => s.settingsTab);
  const set = useClassesStore((s) => s.set);
  const close = useCallback(() => set({ settingsFor: null }), [set]);

  useEffect(() => {
    if (!id) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [id, close]);

  return (
    <AnimatePresence>
      {id && (
        <div className="fixed inset-0 z-[60]" role="dialog" aria-modal="true" aria-label="Class settings">
          <motion.div
            className="absolute inset-0 bg-black/55 backdrop-blur-[2px]"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={close}
          />
          <motion.aside
            className="absolute inset-y-0 right-0 flex w-[min(36rem,100vw)] flex-col border-l border-white/[0.08] bg-[#0a0b10] shadow-2xl"
            initial={{ x: "100%" }}
            animate={{ x: 0 }}
            exit={{ x: "100%" }}
            transition={{ type: "spring", stiffness: 420, damping: 42 }}
          >
            <SheetBody key={id} id={id} tab={tab} setTab={(t) => set({ settingsTab: t })} onClose={close} />
          </motion.aside>
        </div>
      )}
    </AnimatePresence>
  );
}

function SheetBody({ id, tab, setTab, onClose }: { id: string; tab: Tab; setTab: (t: Tab) => void; onClose: () => void }) {
  const classes = useClassesStore((s) => s.classes);
  const [info, setInfo] = useState<ClassInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<ClassFileKey, string>>({ directions: "", claude_md: "", context: "" });
  const [saved, setSaved] = useState<Record<ClassFileKey, string>>({ directions: "", claude_md: "", context: "" });

  useEffect(() => {
    let live = true;
    getClass(id)
      .then((c) => {
        if (!live) return;
        setInfo(c);
        const s = c.settings ?? { directions: "", claude_md: "", context: "" };
        setDrafts({ ...s });
        setSaved({ ...s });
      })
      .catch((err) => live && setError(err instanceof Error ? err.message : String(err)));
    return () => {
      live = false;
    };
  }, [id]);

  const dirty = (k: ClassFileKey) => drafts[k] !== saved[k];
  const anyDirty = dirty("directions") || dirty("claude_md") || dirty("context");
  const tryClose = () => {
    if (anyDirty && !window.confirm("Discard unsaved changes?")) return;
    onClose();
  };
  const title = info?.title ?? classes.find((c) => c.id === id)?.title ?? id;

  return (
    <>
      <header className="flex items-center gap-3 border-b border-white/[0.06] px-5 py-4">
        <ClassMonogram text={monogramOf(id, classes)} active className="size-6" />
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-[14px] font-medium text-white/90">{title}</h2>
          <p className="font-mono text-[10.5px] tracking-wide text-white/35 uppercase">Class settings</p>
        </div>
        <button
          type="button"
          onClick={tryClose}
          aria-label="Close class settings"
          className="flex size-8 items-center justify-center rounded-lg text-white/45 transition-colors hover:bg-white/[0.06] hover:text-white/85"
        >
          <X className="size-4" />
        </button>
      </header>

      <nav className="flex gap-1 border-b border-white/[0.06] px-4" role="tablist" aria-label="Class settings sections">
        {TABS.map((t) => {
          const on = t.id === tab;
          const mark = t.id !== "folder" && dirty(t.id as ClassFileKey);
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={on}
              onClick={() => setTab(t.id)}
              className={cn(
                "relative px-2.5 py-2.5 text-[12.5px] transition-colors",
                on ? "text-white" : "text-white/45 hover:text-white/80",
                t.id === "claude_md" && "font-mono text-[12px]",
              )}
            >
              {t.label}
              {mark && <span className="ml-1 inline-block size-1.5 rounded-full bg-[#facc15] align-middle" aria-label="unsaved" />}
              {on && <motion.span layoutId="class-tab" className="absolute inset-x-1 -bottom-px h-px bg-white/80" />}
            </button>
          );
        })}
      </nav>

      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        {error ? (
          <p className="flex items-center gap-2 text-[12.5px] text-[#fca5a5]">
            <AlertTriangle className="size-4" /> {error}
          </p>
        ) : !info ? (
          <p className="flex items-center gap-2 text-[12.5px] text-white/45">
            <Loader2 className="size-4 animate-spin" /> Loading…
          </p>
        ) : tab === "folder" ? (
          <FolderTab info={info} onChange={setInfo} onDeleted={onClose} />
        ) : (
          <FileTab
            key={tab}
            classId={id}
            fileKey={tab}
            value={drafts[tab]}
            saved={saved[tab]}
            folderHasClaudeMd={info.folder_has_claude_md}
            onChange={(v) => setDrafts((d) => ({ ...d, [tab]: v }))}
            onSaved={(v) => {
              setSaved((s) => ({ ...s, [tab]: v }));
              setDrafts((d) => ({ ...d, [tab]: v }));
            }}
          />
        )}
      </div>
    </>
  );
}

function FileTab({
  classId,
  fileKey,
  value,
  saved,
  folderHasClaudeMd,
  onChange,
  onSaved,
}: {
  classId: string;
  fileKey: ClassFileKey;
  value: string;
  saved: string;
  folderHasClaudeMd: boolean;
  onChange: (v: string) => void;
  onSaved: (v: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [justSaved, setJustSaved] = useState(false);
  const dirty = value !== saved;
  const save = async () => {
    if (busy || !dirty) return;
    setBusy(true);
    try {
      onSaved(await saveClassFile(classId, fileKey, value));
      setJustSaved(true);
      setTimeout(() => setJustSaved(false), 1600);
    } catch (err) {
      notifyError("Couldn't save", err);
    } finally {
      setBusy(false);
    }
  };
  const help = HELP[fileKey];
  return (
    <div className="flex h-full min-h-[24rem] flex-col gap-3">
      <p className="text-[12px] leading-relaxed text-white/50">{help.hint}</p>
      {fileKey === "claude_md" && folderHasClaudeMd && (
        <p className="rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 py-2 text-[11.5px] text-white/55">
          The class folder already has its own <span className="font-mono">CLAUDE.md</span>; Claude reads that one automatically. Use this
          for anything extra.
        </p>
      )}
      <textarea
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
            e.preventDefault();
            void save();
          }
        }}
        placeholder={help.placeholder}
        spellCheck={fileKey !== "claude_md"}
        aria-label={TABS.find((t) => t.id === fileKey)?.label}
        className="min-h-[18rem] w-full flex-1 resize-none rounded-xl border border-white/[0.08] bg-black/30 p-3 font-mono text-[12.5px] leading-relaxed text-white/85 outline-none placeholder:text-white/20 focus:border-white/20"
      />
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[10.5px] text-white/30">
          {justSaved ? "Saved" : dirty ? "Unsaved changes · ⌘S to save" : "Markdown · saved"}
        </span>
        <button
          type="button"
          onClick={() => void save()}
          disabled={!dirty || busy}
          className={cn(
            "flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12px] transition-colors",
            dirty ? "border-white/20 bg-white/[0.08] text-white hover:bg-white/[0.12]" : "border-white/[0.06] text-white/35",
          )}
        >
          {busy ? <Loader2 className="size-3.5 animate-spin" /> : justSaved ? <Check className="size-3.5" /> : null}
          Save
        </button>
      </div>
    </div>
  );
}

function FolderTab({ info, onChange, onDeleted }: { info: ClassInfo; onChange: (c: ClassInfo) => void; onDeleted: () => void }) {
  const [folder, setFolder] = useState(info.folder ?? "");
  const [name, setName] = useState(info.name);
  const [aliases, setAliases] = useState(info.aliases.join(", "));
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const dirty = useMemo(
    () => folder.trim() !== (info.folder ?? "") || name.trim() !== info.name || aliases.trim() !== info.aliases.join(", "),
    [folder, name, aliases, info],
  );

  const save = async () => {
    if (busy || !dirty) return;
    setBusy(true);
    try {
      const patch: Parameters<typeof patchClass>[1] = {};
      if (folder.trim() !== (info.folder ?? "")) patch.folder = folder.trim();
      if (name.trim() !== info.name) patch.name = name.trim();
      if (aliases.trim() !== info.aliases.join(", "))
        patch.aliases = aliases
          .split(",")
          .map((a) => a.trim())
          .filter(Boolean);
      const c = await patchClass(info.id, patch);
      onChange({ ...info, ...c });
      setFolder(c.folder ?? "");
      setName(c.name);
      setAliases(c.aliases.join(", "));
    } catch (err) {
      notifyError("Couldn't save", err);
    } finally {
      setBusy(false);
    }
  };

  const field = "w-full rounded-lg border border-white/[0.08] bg-black/30 px-3 py-2 text-[12.5px] text-white/85 outline-none placeholder:text-white/20 focus:border-white/20";
  return (
    <div className="space-y-5">
      <section className="space-y-2">
        <label className="block text-[12px] text-white/60" htmlFor="class-folder">
          Folder
        </label>
        <div className="relative">
          <FolderOpen className="pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-white/30" />
          <input
            id="class-folder"
            value={folder}
            onChange={(e) => setFolder(e.target.value)}
            placeholder="~/…/PurdueSem5/CS373"
            className={cn(field, "pl-8 font-mono text-[12px]")}
          />
        </div>
        <p className="text-[11.5px] leading-relaxed text-white/40">
          {info.folder ? (
            info.folder_exists ? (
              <>
                <Check className="mr-1 inline size-3 text-[#4ade80]" />
                Coding requests (&ldquo;write a script for {info.display_code} hw2&rdquo;) start Claude here, one session at a time. Nothing is ever
                pushed or submitted.
              </>
            ) : (
              <span className="text-[#fca5a5]">This folder doesn&apos;t exist.</span>
            )
          ) : (
            "No folder: coding requests are answered in chat instead of starting Claude."
          )}
        </p>
      </section>

      <section className="space-y-2">
        <label className="block text-[12px] text-white/60" htmlFor="class-name">
          Name
        </label>
        <input id="class-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Data Mining" className={field} />
        <p className="text-[11.5px] text-white/40">Shown as &ldquo;{info.display_code}{name.trim() ? ` · ${name.trim()}` : ""}&rdquo;. Messages that mention it are filed here.</p>
      </section>

      <section className="space-y-2">
        <label className="block text-[12px] text-white/60" htmlFor="class-aliases">
          Aliases
        </label>
        <input id="class-aliases" value={aliases} onChange={(e) => setAliases(e.target.value)} placeholder="data mining, cs439" className={field} />
        <p className="text-[11.5px] text-white/40">
          Comma-separated words that mean this class. {info.display_code} / {info.code} always work.
        </p>
      </section>

      <div className="flex justify-end">
        <button
          type="button"
          onClick={() => void save()}
          disabled={!dirty || busy}
          className={cn(
            "flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12px] transition-colors",
            dirty ? "border-white/20 bg-white/[0.08] text-white hover:bg-white/[0.12]" : "border-white/[0.06] text-white/35",
          )}
        >
          {busy && <Loader2 className="size-3.5 animate-spin" />}
          Save
        </button>
      </div>

      <section className="rounded-xl border border-[#f87171]/20 bg-[#f87171]/[0.04] p-3">
        {confirmDelete ? (
          <div className="space-y-2 text-[12px]">
            <p className="text-white/70">
              Delete {info.title}? Its chat, messages and settings are deleted. The class folder on disk is not touched.
            </p>
            <div className="flex justify-end gap-1">
              <button type="button" className="rounded px-2 py-1 text-white/50 hover:bg-white/5" onClick={() => setConfirmDelete(false)}>
                Cancel
              </button>
              <button
                type="button"
                autoFocus
                className="rounded px-2 py-1 text-[#fca5a5] hover:bg-[#f87171]/15"
                onClick={() => {
                  removeClass(info.id)
                    .then(onDeleted)
                    .catch((err) => notifyError("Couldn't delete the class", err));
                }}
              >
                Delete class
              </button>
            </div>
          </div>
        ) : (
          <button type="button" onClick={() => setConfirmDelete(true)} className="flex items-center gap-2 text-[12px] text-[#fca5a5]/90 hover:text-[#fca5a5]">
            <Trash2 className="size-3.5" /> Delete class
          </button>
        )}
      </section>
    </div>
  );
}
