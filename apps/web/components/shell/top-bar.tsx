"use client";

import Link from "next/link";
import { MessageSquare } from "lucide-react";
import { useStore, selectRunningAgents } from "@/lib/store";
import { Dot } from "@/components/common/status";
import { UsagePill } from "./usage-pill";
import { ConnectionBadge } from "./connection-badge";

export function Logo() {
  return (
    <svg viewBox="0 0 24 24" className="size-5" aria-hidden>
      <circle cx="12" cy="12" r="10" fill="none" stroke="currentColor" strokeOpacity="0.25" />
      <circle cx="12" cy="12" r="6" fill="none" stroke="currentColor" strokeOpacity="0.5" />
      <circle cx="12" cy="12" r="2.2" fill="currentColor" />
      <circle cx="20.5" cy="8" r="1.3" fill="#7c9cff" />
    </svg>
  );
}

export function TopBar() {
  const running = useStore(selectRunningAgents);

  return (
    <header className="sticky top-0 z-40 border-b border-white/[0.05] bg-[#07080b]/75 backdrop-blur-md">
      <div className="mx-auto flex h-14 max-w-7xl items-center gap-4 px-5 sm:px-8">
        <Link href="/" className="flex items-center gap-2.5 text-white/90 transition-colors hover:text-white">
          <Logo />
          <span className="text-[15px] font-medium tracking-tight">TanayOS</span>
        </Link>

        <Link
          href="/agents"
          className="hidden items-center gap-2 rounded-full border border-white/[0.07] px-2.5 py-1 font-mono text-[11px] text-white/60 transition-colors hover:border-white/15 hover:text-white/85 sm:flex"
        >
          <Dot color={running ? "#4ade80" : "#52525b"} pulse={running > 0} className="size-1.5 [&>span]:size-1.5" />
          <span className="tabular-nums">{running}</span> agent{running === 1 ? "" : "s"} running
        </Link>

        <div className="ml-auto flex items-center gap-2">
          <ConnectionBadge />
          <Link
            href="/chat"
            className="flex size-8 items-center justify-center rounded-full border border-white/[0.07] text-white/55 transition-colors hover:border-white/15 hover:text-white"
            aria-label="Chat"
          >
            <MessageSquare className="size-3.5" />
          </Link>
          <UsagePill />
        </div>
      </div>
    </header>
  );
}
