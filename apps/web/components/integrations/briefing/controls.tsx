"use client";

import { motion } from "framer-motion";
import { cn } from "@/lib/utils";

export function Switch({ on, onChange, label, small }: { on: boolean; onChange: (v: boolean) => void; label: string; small?: boolean }) {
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

export function Row({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3 py-1.5">
      <div className="min-w-0">
        <div className="text-[13px] text-white/80">{label}</div>
        {hint && <div className="text-[11.5px] text-white/35">{hint}</div>}
      </div>
      <div className="flex shrink-0 items-center gap-2">{children}</div>
    </div>
  );
}

export const fieldClass =
  "h-7 rounded-md border border-white/10 bg-white/[0.04] px-2 font-mono text-[12px] text-white/85 outline-none focus-visible:border-[#7c9cff]/60 [color-scheme:dark]";

export function ActionButton({
  onClick,
  disabled,
  children,
  primary,
  title,
}: {
  onClick: () => void;
  disabled?: boolean;
  children: React.ReactNode;
  primary?: boolean;
  title?: string;
}) {
  return (
    <button
      type="button"
      title={title}
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-[12px] font-medium transition-colors disabled:pointer-events-none disabled:opacity-45 [&_svg]:size-3.5",
        primary
          ? "border-[#7c9cff]/40 bg-[#7c9cff]/20 text-white hover:bg-[#7c9cff]/30"
          : "border-white/10 bg-white/[0.04] text-white/75 hover:bg-white/[0.08] hover:text-white",
      )}
    >
      {children}
    </button>
  );
}
