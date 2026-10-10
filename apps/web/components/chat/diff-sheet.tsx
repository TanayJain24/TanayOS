"use client";

// Side sheet with an agent's diff: a file tree on the left, collapsible files with line numbers,
// added/removed backgrounds and light syntax highlighting. Loaded lazily (see ./diff-sheet-lazy).

import { memo, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import { ChevronRight, FileCode2, FileMinus2, FilePlus2, Folder, Loader2, RefreshCw, X } from "lucide-react";
import { useEffects } from "@/lib/effects";
import { cn } from "@/lib/utils";
import { getDiff } from "./diff-cache";
import { TOK_COLOR, langOf, parseDiff, tokenize, type DiffFile, type DiffLine, type Lang } from "./highlight";

export interface DiffSheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  agentId: string | null;
  title?: string;
  /** Accent for the header edge (project color). */
  color?: string;
}

export function DiffSheet({ open, onOpenChange, agentId, title, color = "#7c9cff" }: DiffSheetProps) {
  const fx = useEffects();
  const [state, setState] = useState<{ id: string | null; loading: boolean; text: string; error: string | null }>({
    id: null,
    loading: false,
    text: "",
    error: null,
  });
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    if (!open || !agentId) return;
    let alive = true;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- loading flag for the fetch this effect starts
    setState((s) => ({ ...s, id: agentId, loading: true, error: null }));
    getDiff(agentId, nonce > 0)
      .then((text) => alive && setState({ id: agentId, loading: false, text, error: null }))
      .catch((err) => alive && setState({ id: agentId, loading: false, text: "", error: err instanceof Error ? err.message : String(err) }));
    return () => {
      alive = false;
    };
  }, [open, agentId, nonce]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onOpenChange(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onOpenChange]);

  const files = useMemo(() => (state.text ? parseDiff(state.text) : []), [state.text]);
  const totals = useMemo(() => files.reduce((a, f) => ({ adds: a.adds + f.adds, dels: a.dels + f.dels }), { adds: 0, dels: 0 }), [files]);
  const scrollRef = useRef<HTMLDivElement>(null);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [activeFile, setActiveFile] = useState<string | null>(null);

  const jump = (path: string) => {
    setCollapsed((c) => ({ ...c, [path]: false }));
    setActiveFile(path);
    requestAnimationFrame(() => {
      const el = scrollRef.current?.querySelector(`[data-file="${CSS.escape(path)}"]`);
      el?.scrollIntoView({ behavior: fx.full ? "smooth" : "auto", block: "start" });
    });
  };

  if (typeof document === "undefined") return null;
  const dur = fx.on ? 0.32 : 0;
  return createPortal(
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-[70]" role="dialog" aria-modal aria-label={title ?? "Diff"}>
          <motion.div
            className="absolute inset-0 bg-black/55 backdrop-blur-[2px]"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: dur * 0.7 }}
            onClick={() => onOpenChange(false)}
          />
          <motion.aside
            className="absolute inset-y-0 right-0 flex w-[min(1040px,100vw)] flex-col border-l border-white/[0.08] bg-[#0a0b10]/97 shadow-[-30px_0_80px_-20px_rgb(0_0_0/0.9)]"
            initial={{ x: fx.on ? "100%" : 0, opacity: fx.on ? 1 : 0 }}
            animate={{ x: 0, opacity: 1 }}
            exit={{ x: fx.on ? "100%" : 0, opacity: fx.on ? 1 : 0 }}
            transition={fx.on ? { type: "spring", stiffness: 380, damping: 42 } : { duration: 0 }}
          >
            <div className="absolute inset-y-0 left-0 w-px" style={{ background: `linear-gradient(180deg, ${color}, transparent 60%)` }} />
            <header className="flex shrink-0 items-center gap-3 border-b border-white/[0.06] px-4 py-3">
              <FileCode2 className="size-4 shrink-0" style={{ color }} />
              <div className="min-w-0 flex-1">
                <div className="truncate text-[13px] font-medium text-white/90">{title ?? "Changes"}</div>
                {!state.loading && files.length > 0 && (
                  <div className="font-mono text-[11px] text-white/45 tabular-nums">
                    {files.length} file{files.length === 1 ? "" : "s"} · <span className="text-[#86efac]">+{totals.adds}</span>{" "}
                    <span className="text-[#fca5a5]">−{totals.dels}</span>
                  </div>
                )}
              </div>
              <button
                type="button"
                onClick={() => setNonce((n) => n + 1)}
                aria-label="Reload diff"
                className="rounded-md p-1.5 text-white/40 transition-colors hover:bg-white/[0.06] hover:text-white/85"
              >
                <RefreshCw className={cn("size-3.5", state.loading && "animate-spin")} />
              </button>
              <button
                type="button"
                onClick={() => onOpenChange(false)}
                aria-label="Close diff"
                className="rounded-md p-1.5 text-white/40 transition-colors hover:bg-white/[0.06] hover:text-white/85"
              >
                <X className="size-4" />
              </button>
            </header>
            {state.loading && !files.length ? (
              <div className="flex flex-1 items-center justify-center gap-2 font-mono text-xs text-white/40">
                <Loader2 className="size-3.5 animate-spin" /> loading diff…
              </div>
            ) : state.error ? (
              <div className="flex flex-1 items-center justify-center px-6 text-center font-mono text-xs text-[#fca5a5]/80">Couldn&apos;t load the diff: {state.error}</div>
            ) : !files.length ? (
              <div className="flex flex-1 items-center justify-center font-mono text-xs text-white/35">No changes.</div>
            ) : (
              <div className="flex min-h-0 flex-1">
                <FileTree files={files} active={activeFile} onPick={jump} />
                <div ref={scrollRef} className="min-w-0 flex-1 overflow-auto p-3">
                  <div className="space-y-3">
                    {files.map((f, i) => (
                      <motion.div
                        key={f.path}
                        initial={fx.full ? { opacity: 0, y: 8 } : false}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ delay: Math.min(i, 8) * 0.035, duration: 0.25 }}
                      >
                        <FileBlock
                          file={f}
                          collapsed={!!collapsed[f.path]}
                          onToggle={() => setCollapsed((c) => ({ ...c, [f.path]: !c[f.path] }))}
                        />
                      </motion.div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </motion.aside>
        </div>
      )}
    </AnimatePresence>,
    document.body,
  );
}

/* --------------------------------- file tree --------------------------------- */

interface TreeNode {
  name: string;
  path: string;
  children: Map<string, TreeNode>;
  file?: DiffFile;
}

function buildTree(files: DiffFile[]): TreeNode {
  const root: TreeNode = { name: "", path: "", children: new Map() };
  for (const f of files) {
    const parts = f.path.split("/");
    let node = root;
    parts.forEach((p, i) => {
      const path = parts.slice(0, i + 1).join("/");
      let next = node.children.get(p);
      if (!next) {
        next = { name: p, path, children: new Map() };
        node.children.set(p, next);
      }
      if (i === parts.length - 1) next.file = f;
      node = next;
    });
  }
  // compress single-child folder chains ("components/chat" instead of two levels)
  const compress = (n: TreeNode): TreeNode => {
    n.children = new Map([...n.children].map(([k, c]) => [k, compress(c)]));
    if (!n.file && n.children.size === 1 && n.name) {
      const only = [...n.children.values()][0];
      if (!only.file) return { ...only, name: `${n.name}/${only.name}` };
    }
    return n;
  };
  return compress(root);
}

function FileTree({ files, active, onPick }: { files: DiffFile[]; active: string | null; onPick: (path: string) => void }) {
  const tree = useMemo(() => buildTree(files), [files]);
  return (
    <nav className="hidden w-60 shrink-0 overflow-y-auto border-r border-white/[0.06] py-2 sm:block" aria-label="Changed files">
      {[...tree.children.values()].map((n) => (
        <TreeItem key={n.path} node={n} depth={0} active={active} onPick={onPick} />
      ))}
    </nav>
  );
}

function TreeItem({ node, depth, active, onPick }: { node: TreeNode; depth: number; active: string | null; onPick: (path: string) => void }) {
  const pad = { paddingLeft: 10 + depth * 12 };
  if (node.file) {
    const f = node.file;
    const Icon = f.status === "added" ? FilePlus2 : f.status === "deleted" ? FileMinus2 : FileCode2;
    return (
      <button
        type="button"
        onClick={() => onPick(f.path)}
        style={pad}
        title={f.path}
        className={cn(
          "flex w-full items-center gap-1.5 py-1 pr-2 text-left font-mono text-[11.5px] transition-colors",
          active === f.path ? "bg-white/[0.07] text-white" : "text-white/60 hover:bg-white/[0.04] hover:text-white/90",
        )}
      >
        <Icon className={cn("size-3 shrink-0", f.status === "added" ? "text-[#86efac]" : f.status === "deleted" ? "text-[#fca5a5]" : "text-white/35")} />
        <span className="min-w-0 flex-1 truncate">{node.name}</span>
        <span className="shrink-0 text-[10px] tabular-nums">
          {f.adds > 0 && <span className="text-[#86efac]/80">+{f.adds}</span>} {f.dels > 0 && <span className="text-[#fca5a5]/80">−{f.dels}</span>}
        </span>
      </button>
    );
  }
  return (
    <div>
      <div style={pad} className="flex items-center gap-1.5 py-1 pr-2 font-mono text-[11px] text-white/35">
        <Folder className="size-3 shrink-0" />
        <span className="truncate">{node.name}</span>
      </div>
      {[...node.children.values()].map((c) => (
        <TreeItem key={c.path} node={c} depth={depth + 1} active={active} onPick={onPick} />
      ))}
    </div>
  );
}

/* --------------------------------- file block --------------------------------- */

const STATUS_LABEL: Record<DiffFile["status"], string> = { modified: "", added: "new", deleted: "deleted", renamed: "renamed" };

function FileBlock({ file: f, collapsed, onToggle }: { file: DiffFile; collapsed: boolean; onToggle: () => void }) {
  const lang = langOf(f.path);
  const total = f.adds + f.dels;
  const bar = Math.min(5, Math.max(1, Math.round((f.adds / Math.max(1, total)) * 5)));
  return (
    <section data-file={f.path} className="scroll-mt-3 overflow-hidden rounded-lg border border-white/[0.07] bg-black/30">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={!collapsed}
        className="sticky top-0 z-10 flex w-full items-center gap-2 border-b border-white/[0.06] bg-[#0f1117]/95 px-3 py-2 text-left backdrop-blur"
      >
        <ChevronRight className={cn("size-3.5 shrink-0 text-white/35 transition-transform", !collapsed && "rotate-90")} />
        <span className="min-w-0 flex-1 truncate font-mono text-[12px] text-white/85">{f.path}</span>
        {STATUS_LABEL[f.status] && (
          <span className="rounded border border-white/10 px-1 font-mono text-[9.5px] tracking-wider text-white/45 uppercase">{STATUS_LABEL[f.status]}</span>
        )}
        <span className="font-mono text-[11px] tabular-nums">
          <span className="text-[#86efac]">+{f.adds}</span> <span className="text-[#fca5a5]">−{f.dels}</span>
        </span>
        <span className="flex gap-px" aria-hidden>
          {Array.from({ length: 5 }, (_, i) => (
            <span key={i} className="size-1.5 rounded-[1px]" style={{ background: total === 0 ? "rgb(255 255 255 / 0.12)" : i < bar ? "#4ade80" : "#f87171" }} />
          ))}
        </span>
      </button>
      {!collapsed &&
        (f.binary ? (
          <div className="px-3 py-3 font-mono text-[11px] text-white/35">Binary file</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse font-mono text-[12px] leading-[1.6]">
              <tbody>
                {f.lines.map((l, i) => (
                  <Line key={i} line={l} lang={lang} />
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </section>
  );
}

const Line = memo(function Line({ line: l, lang }: { line: DiffLine; lang: Lang }) {
  if (l.kind === "hunk")
    return (
      <tr className="bg-[#7c9cff]/[0.06]">
        <td colSpan={3} className="px-3 py-0.5 text-[11px] whitespace-pre text-[#a5b8ff]/75">
          {l.text}
        </td>
      </tr>
    );
  if (l.kind === "meta")
    return (
      <tr>
        <td colSpan={3} className="px-3 text-[11px] text-white/30">
          {l.text}
        </td>
      </tr>
    );
  const add = l.kind === "add";
  const del = l.kind === "del";
  return (
    <tr className={cn(add && "bg-[#4ade80]/[0.08]", del && "bg-[#f87171]/[0.08]")}>
      <td className={cn("w-10 border-r border-white/[0.04] px-2 text-right text-[10.5px] text-white/20 select-none tabular-nums", del && "text-[#fca5a5]/40")}>
        {l.old ?? ""}
      </td>
      <td className={cn("w-10 border-r border-white/[0.04] px-2 text-right text-[10.5px] text-white/20 select-none tabular-nums", add && "text-[#86efac]/45")}>
        {l.new ?? ""}
      </td>
      <td className="relative pr-4 pl-5 whitespace-pre text-white/75">
        <span className={cn("absolute left-1.5 select-none", add ? "text-[#86efac]" : del ? "text-[#fca5a5]" : "text-transparent")}>{add ? "+" : del ? "−" : " "}</span>
        {tokenize(l.text, lang).map((t, i) =>
          t.c ? (
            <span key={i} style={{ color: TOK_COLOR[t.c] }}>
              {t.t}
            </span>
          ) : (
            t.t
          ),
        )}
        {!l.text && " "}
      </td>
    </tr>
  );
});
