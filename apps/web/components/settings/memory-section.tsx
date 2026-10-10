"use client";

// Settings → Memory: what TanayOS remembers (data/memory.sqlite on this Mac), grouped by scope — you, each
// project, each topic. Inline edit, pin, delete, add, search, export, clear a scope, and the auto-capture toggle.
// REST: /api/integrations/memory (see components/integrations/memory/api.ts).

import { useCallback, useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import { Download, Plus, Search, Sparkles } from "lucide-react";
import { toast } from "sonner";
import { Section } from "@/components/common/page";
import { KINDS, MAX_TEXT, memoryApi, type MemoryItem, type MemoryKind, type MemoryList, type MemoryScope } from "@/components/integrations/memory/api";
import { MemoryRow } from "@/components/integrations/memory/memory-row";
import { useStore } from "@/lib/store";
import { useNow } from "@/lib/use-now";
import { cn } from "@/lib/utils";

export function MemorySection() {
  const mode = useStore((s) => s.mode);
  const [data, setData] = useState<MemoryList | null>(null);
  const [error, setError] = useState(false);
  const [q, setQ] = useState("");
  const [adding, setAdding] = useState(false);
  const now = useNow();

  const load = useCallback(() => {
    memoryApi
      .list()
      .then((d) => {
        setData(d);
        setError(false);
      })
      .catch(() => setError(true));
  }, []);

  useEffect(() => {
    load();
    const onFocus = () => load();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [load, mode]);

  const replace = (item: MemoryItem) => setData((d) => d && { ...d, items: d.items.map((i) => (i.id === item.id ? item : i)) });

  const save = async (id: string, patch: { text?: string; kind?: MemoryKind; pinned?: boolean; reviewed?: boolean }) => {
    try {
      replace(await memoryApi.update(id, patch));
      return true;
    } catch (e) {
      toast.error("Couldn't save that memory", { description: (e as Error).message });
      return false;
    }
  };

  const pin = (item: MemoryItem, pinned: boolean) => {
    replace({ ...item, pinned });
    memoryApi
      .pin(item.id, pinned)
      .then(replace)
      .catch(() => {
        replace(item);
        toast.error("Couldn't update the pin");
      });
  };

  const remove = (item: MemoryItem) => {
    setData((d) => d && { ...d, items: d.items.filter((i) => i.id !== item.id) });
    memoryApi
      .remove(item.id)
      .then(() =>
        toast("Memory deleted", {
          description: item.text,
          action: {
            label: "Undo",
            onClick: () =>
              void memoryApi
                .create({ text: item.text, scope: item.scope, kind: item.kind, pinned: item.pinned })
                .then(load)
                .catch(() => toast.error("Couldn't restore it")),
          },
        }),
      )
      .catch(() => {
        load();
        toast.error("Couldn't delete that memory");
      });
  };

  const clearScope = (s: MemoryScope, n: number) => {
    if (!window.confirm(`Delete all ${n} memor${n === 1 ? "y" : "ies"} for ${s.label}? This can't be undone (export first if unsure).`)) return;
    memoryApi
      .clearScope(s.scope)
      .then((deleted) => {
        toast.success(`Cleared ${deleted} memor${deleted === 1 ? "y" : "ies"} for ${s.label}`);
        load();
      })
      .catch(() => toast.error("Couldn't clear those memories"));
  };

  const setAuto = (v: boolean) => {
    setData((d) => d && { ...d, settings: { ...d.settings, auto_capture: v } });
    memoryApi.setSettings({ auto_capture: v }).catch(() => {
      setData((d) => d && { ...d, settings: { ...d.settings, auto_capture: !v } });
      toast.error("Couldn't save the setting");
    });
  };

  const filtered = useMemo(() => {
    const items = data?.items ?? [];
    const ql = q.trim().toLowerCase();
    if (!ql) return items;
    return items.filter((i) => i.text.toLowerCase().includes(ql) || i.kind.includes(ql));
  }, [data, q]);

  const groups = useMemo(() => {
    const scopes = data?.scopes ?? [];
    const order = (s: MemoryScope) => (s.kind === "global" ? 0 : s.kind === "project" ? 1 : 2);
    return [...scopes]
      .sort((a, b) => order(a) - order(b))
      .map((s) => ({
        scope: s,
        items: filtered
          .filter((i) => i.scope === s.scope)
          .sort((a, b) => Number(b.pinned) - Number(a.pinned) || Number(a.reviewed) - Number(b.reviewed) || b.created_at.localeCompare(a.created_at)),
      }))
      .filter((g) => g.items.length > 0 || (g.scope.kind === "global" && !q.trim()));
  }, [data, filtered, q]);

  const toReview = (data?.items ?? []).filter((i) => i.origin === "auto" && !i.reviewed).length;
  const total = data?.items.length ?? 0;

  return (
    <Section
      title="Memory"
      right={
        data && (
          <div className="flex items-center gap-2">
            <span className="text-[11.5px] text-white/45">Auto-capture</span>
            <Switch on={data.settings.auto_capture} label="Automatic memory capture" onChange={setAuto} />
          </div>
        )
      }
    >
      <div className="space-y-4">
        <div className="space-y-1.5 text-[12.5px] leading-relaxed text-white/50">
          <p>
            TanayOS remembers things you tell it in chat — <Q>remember that …</Q>, <Q>from now on …</Q>, <Q>always / never …</Q> (say{" "}
            <Q>forget that …</Q> to remove one). With auto-capture on, every ~10 messages in a topic the local model suggests up to 3 lasting
            preferences or facts you stated; they show up here marked <span className="text-[#facc15]/80">auto-captured</span> for you to keep or
            delete.
          </p>
          <p>
            <span className="text-white/70">Where it&apos;s used:</span> a short &ldquo;What TanayOS remembers&rdquo; note (pinned items + the most
            relevant ones for the current project or topic, ~12 lines max) is added to local answers and to Claude runs TanayOS starts.{" "}
            <span className="text-white/70">Where it lives:</span> only on this Mac, in <Code>data/memory.sqlite</Code>. It never stores
            passwords, keys or anything from your email.
          </p>
        </div>

        {error ? (
          <p className="text-[12.5px] text-white/45">Can&apos;t load memory (backend offline or older version).</p>
        ) : !data ? (
          <p className="text-[12.5px] text-white/35">Loading…</p>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <label className="flex min-w-[180px] flex-1 items-center gap-2 rounded-lg border border-white/[0.08] bg-black/20 px-2.5 py-1.5 focus-within:border-white/20">
                <Search className="size-3.5 shrink-0 text-white/30" />
                <input
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                  placeholder={`Search ${total} memor${total === 1 ? "y" : "ies"}`}
                  aria-label="Search memories"
                  className="w-full bg-transparent text-[12.5px] text-white/85 outline-none placeholder:text-white/30"
                />
              </label>
              <button
                type="button"
                onClick={() => setAdding((v) => !v)}
                className="flex items-center gap-1.5 rounded-lg border border-[#7c9cff]/30 bg-[#7c9cff]/10 px-2.5 py-1.5 text-[12px] text-[#c7d4ff] hover:border-[#7c9cff]/50"
              >
                <Plus className="size-3.5" /> Add memory
              </button>
              <button
                type="button"
                onClick={() => void memoryApi.exportJson().catch(() => toast.error("Couldn't export memory"))}
                className="flex items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 py-1.5 text-[12px] text-white/60 hover:border-white/15 hover:text-white/90"
              >
                <Download className="size-3.5" /> Export JSON
              </button>
            </div>

            {adding && (
              <AddForm
                scopes={data.scopes}
                onCancel={() => setAdding(false)}
                onAdd={async (body) => {
                  try {
                    await memoryApi.create(body);
                    setAdding(false);
                    load();
                    return true;
                  } catch (e) {
                    toast.error("Couldn't add that memory", { description: (e as Error).message });
                    return false;
                  }
                }}
              />
            )}

            {toReview > 0 && !q.trim() && (
              <div className="flex items-center gap-2 rounded-lg border border-[#facc15]/20 bg-[#facc15]/[0.05] px-3 py-2 text-[12px] text-[#fde68a]/85">
                <Sparkles className="size-3.5 shrink-0" />
                {toReview} automatically captured memor{toReview === 1 ? "y" : "ies"} to review — keep, edit or delete below.
              </div>
            )}

            <div className="space-y-4">
              {groups.map(({ scope, items }) => (
                <div key={scope.scope}>
                  <div className="mb-1 flex items-center justify-between gap-2 border-b border-white/[0.05] pb-1">
                    <div className="flex items-baseline gap-2">
                      <span className="text-[12.5px] font-medium text-white/80">{scope.label}</span>
                      <span className="font-mono text-[10.5px] text-white/30">
                        {scope.kind === "global" ? "everywhere" : scope.kind} · {items.length}
                      </span>
                    </div>
                    {items.length > 0 && !q.trim() && (
                      <button type="button" onClick={() => clearScope(scope, items.length)} className="text-[11px] text-white/30 hover:text-[#f87171]">
                        Clear
                      </button>
                    )}
                  </div>
                  {items.length ? (
                    <ul className="space-y-0.5">
                      {items.map((item) => (
                        <MemoryRow
                          key={item.id}
                          item={item}
                          now={now}
                          onSave={(patch) => save(item.id, patch)}
                          onPin={(v) => pin(item, v)}
                          onDelete={() => remove(item)}
                          onKeep={() => void save(item.id, { reviewed: true })}
                        />
                      ))}
                    </ul>
                  ) : (
                    <p className="px-2.5 py-2 text-[12px] text-white/30">
                      Nothing yet. Try <Q>remember that I prefer short answers</Q> in chat, or add one above.
                    </p>
                  )}
                </div>
              ))}
              {q.trim() && groups.length === 0 && <p className="text-[12px] text-white/35">No memories match &ldquo;{q.trim()}&rdquo;.</p>}
            </div>
          </>
        )}
      </div>
    </Section>
  );
}

function AddForm({
  scopes,
  onAdd,
  onCancel,
}: {
  scopes: MemoryScope[];
  onAdd: (body: { text: string; scope: string; kind: MemoryKind; pinned: boolean }) => Promise<boolean>;
  onCancel: () => void;
}) {
  const [text, setText] = useState("");
  const [scope, setScope] = useState("global");
  const [kind, setKind] = useState<MemoryKind>("preference");
  const [pinned, setPinned] = useState(false);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    const ok = await onAdd({ text: text.trim(), scope, kind, pinned });
    setBusy(false);
    if (ok) setText("");
  };
  const sel = "rounded-md border border-white/10 bg-black/30 px-2 py-1 text-[12px] text-white/80 outline-none focus:border-white/25";
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
      className="space-y-2 rounded-lg border border-white/[0.08] bg-white/[0.02] p-3"
    >
      <input
        autoFocus
        value={text}
        maxLength={MAX_TEXT}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => e.key === "Escape" && onCancel()}
        placeholder="e.g. I prefer pnpm over npm"
        aria-label="New memory"
        className="w-full rounded-md border border-white/10 bg-black/30 px-2.5 py-1.5 text-[13px] text-white/90 outline-none placeholder:text-white/30 focus:border-[#7c9cff]/50"
      />
      <div className="flex flex-wrap items-center gap-2">
        <select value={scope} onChange={(e) => setScope(e.target.value)} aria-label="Scope" className={sel}>
          {scopes.map((s) => (
            <option key={s.scope} value={s.scope}>
              {s.kind === "global" ? "You (everywhere)" : `${s.kind === "project" ? "Project" : "Topic"}: ${s.label}`}
            </option>
          ))}
        </select>
        <select value={kind} onChange={(e) => setKind(e.target.value as MemoryKind)} aria-label="Kind" className={sel}>
          {KINDS.map((k) => (
            <option key={k.id} value={k.id}>
              {k.label}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-1.5 text-[12px] text-white/55">
          <input type="checkbox" checked={pinned} onChange={(e) => setPinned(e.target.checked)} className="accent-[#7c9cff]" />
          Pin (always include)
        </label>
        <span className="ml-auto font-mono text-[10.5px] text-white/30">
          {text.length}/{MAX_TEXT}
        </span>
        <button type="button" onClick={onCancel} className="rounded-md px-2 py-1 text-[12px] text-white/45 hover:text-white/80">
          Cancel
        </button>
        <button
          type="submit"
          disabled={!text.trim() || busy}
          className={cn(
            "rounded-md border px-2.5 py-1 text-[12px]",
            text.trim() ? "border-[#7c9cff]/40 bg-[#7c9cff]/20 text-white" : "border-white/10 text-white/30",
          )}
        >
          Save
        </button>
      </div>
    </form>
  );
}

function Q({ children }: { children: React.ReactNode }) {
  return <span className="text-white/75">&ldquo;{children}&rdquo;</span>;
}

function Code({ children }: { children: React.ReactNode }) {
  return <code className="rounded bg-white/[0.07] px-1 font-mono text-[11.5px] text-white/75">{children}</code>;
}

function Switch({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={() => onChange(!on)}
      className={cn("relative h-5 w-9 shrink-0 rounded-full border transition-colors", on ? "border-[#7c9cff]/50 bg-[#7c9cff]/35" : "border-white/10 bg-white/[0.06]")}
    >
      <motion.span
        className="absolute top-0.5 left-0.5 size-[14px] rounded-full bg-white shadow"
        animate={{ x: on ? 16 : 0 }}
        transition={{ type: "spring", stiffness: 700, damping: 35 }}
      />
    </button>
  );
}
