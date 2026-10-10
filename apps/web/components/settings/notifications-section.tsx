"use client";

// Settings → Notifications: macOS notifications when a project needs you (sent by the backend, so they
// work with no browser tab open). GET/PUT /api/settings/notifications, POST …/test.

import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { BellRing } from "lucide-react";
import { toast } from "sonner";
import { API_URL } from "@/lib/config";
import { Section } from "@/components/common/page";
import { cn } from "@/lib/utils";

type Kind = "ready_to_push" | "task_done" | "needs_answer" | "checks_failed" | "agent_failed" | "needs_confirmation";
interface NotifSettings {
  enabled: boolean;
  kinds: Record<string, boolean>;
}

const KINDS: { id: Kind; label: string }[] = [
  { id: "ready_to_push", label: "Claude finished — needs your approval to push" },
  { id: "task_done", label: "Task done (nothing to push)" },
  { id: "needs_answer", label: "Claude has a question for you" },
  { id: "checks_failed", label: "Checks failed" },
  { id: "agent_failed", label: "A Claude run failed" },
  { id: "needs_confirmation", label: "Waiting for you to confirm a start" },
];

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}/api/settings/notifications${path}`, {
    ...init,
    headers: init?.body ? { "content-type": "application/json" } : undefined,
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json() as Promise<T>;
}

export function NotificationsSection() {
  const [s, setS] = useState<NotifSettings | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    call<NotifSettings>("")
      .then(setS)
      .catch(() => setError(true));
  }, []);

  const save = (patch: Partial<NotifSettings>) => {
    if (!s) return;
    const prev = s;
    const next = { ...s, ...patch, kinds: { ...s.kinds, ...(patch.kinds ?? {}) } };
    setS(next);
    call<NotifSettings>("", { method: "PUT", body: JSON.stringify(patch) })
      .then(setS)
      .catch(() => {
        setS(prev);
        toast.error("Couldn't save notification settings");
      });
  };

  const test = () =>
    call<{ sent: boolean; method: string | null }>("/test", { method: "POST" })
      .then((r) =>
        r.sent
          ? toast.success("Test notification sent", {
              description: "If nothing appeared, allow notifications for terminal-notifier / Script Editor in System Settings → Notifications.",
            })
          : toast.message("Notifications are unavailable on this machine"),
      )
      .catch(() => toast.error("Couldn't reach the TanayOS backend"));

  return (
    <Section title="Notifications">
      {error ? (
        <p className="text-[12.5px] text-white/45">Can&apos;t load notification settings (backend offline or older version).</p>
      ) : !s ? (
        <p className="text-[12.5px] text-white/35">Loading…</p>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="text-sm text-white/85">macOS notifications</div>
              <div className="text-[12px] text-white/40">
                One notification when a project newly needs you — works even with no TanayOS window open. Click it to open the project.
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={test}
                className="flex items-center gap-1.5 rounded-lg border border-white/[0.08] px-2.5 py-1.5 text-[12px] text-white/60 hover:border-white/15 hover:text-white/90"
              >
                <BellRing className="size-3.5" /> Send test
              </button>
              <Switch on={s.enabled} label="Notifications" onChange={(v) => save({ enabled: v })} />
            </div>
          </div>
          <div className={cn("space-y-2 border-t border-white/[0.05] pt-3", !s.enabled && "pointer-events-none opacity-40")}>
            {KINDS.map((k) => (
              <div key={k.id} className="flex items-center justify-between gap-3">
                <span className="text-[12.5px] text-white/65">{k.label}</span>
                <Switch small on={s.kinds[k.id] !== false} label={k.label} onChange={(v) => save({ kinds: { [k.id]: v } })} />
              </div>
            ))}
          </div>
        </div>
      )}
    </Section>
  );
}

function Switch({ on, onChange, label, small }: { on: boolean; onChange: (v: boolean) => void; label: string; small?: boolean }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={() => onChange(!on)}
      className={cn(
        "relative shrink-0 rounded-full border transition-colors",
        small ? "h-5 w-9" : "h-6 w-11",
        on ? "border-[#7c9cff]/50 bg-[#7c9cff]/35" : "border-white/10 bg-white/[0.06]",
      )}
    >
      <motion.span
        className={cn("absolute top-0.5 left-0.5 rounded-full bg-white shadow", small ? "size-[14px]" : "size-[18px]")}
        animate={{ x: on ? (small ? 16 : 20) : 0 }}
        transition={{ type: "spring", stiffness: 700, damping: 35 }}
      />
    </button>
  );
}
