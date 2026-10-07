"use client";

import dynamic from "next/dynamic";

// xterm.js touches `window` at import time, so it is client-only.
export const AgentTerminal = dynamic(() => import("./terminal-impl"), {
  ssr: false,
  loading: () => <div className="flex h-full items-center justify-center font-mono text-xs text-white/30">starting terminal…</div>,
});
