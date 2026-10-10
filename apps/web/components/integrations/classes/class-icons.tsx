"use client";

// White sidebar icons for classes: the Classes group's graduation cap and a per-class monogram (course number
// in a thin rounded square), sized like FolderCover (18px).

import { GraduationCap } from "lucide-react";
import { cn } from "@/lib/utils";

const BOX = "relative inline-flex size-[18px] shrink-0 items-center justify-center transition-opacity";

export function ClassesGroupIcon({ className, active }: { className?: string; active?: boolean }) {
  return (
    <span aria-hidden className={cn(BOX, active ? "opacity-100" : "opacity-85", className)}>
      <GraduationCap className="size-full text-white/85" strokeWidth={1.7} />
    </span>
  );
}

/** "373" in a thin white rounded square. */
export function ClassMonogram({ text, className, active }: { text: string; className?: string; active?: boolean }) {
  return (
    <span aria-hidden className={cn(BOX, active ? "opacity-100" : "opacity-85", className)}>
      <span
        className={cn(
          "flex size-full items-center justify-center rounded-[5px] border font-mono leading-none font-semibold tracking-tighter text-white/90",
          active ? "border-white/70 bg-white/[0.08]" : "border-white/40",
          text.length > 2 ? "text-[7px]" : "text-[8.5px]",
        )}
      >
        {text}
      </span>
    </span>
  );
}
