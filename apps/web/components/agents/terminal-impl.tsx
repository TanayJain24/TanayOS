"use client";

import { useEffect, useRef, useState } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import { useStore, type OutputBuffer } from "@/lib/store";

const THEME = {
  background: "#00000000",
  foreground: "#d6d9e0",
  cursor: "#7c9cff",
  selectionBackground: "#7c9cff44",
  black: "#1c1f26",
  red: "#f87171",
  green: "#4ade80",
  yellow: "#facc15",
  blue: "#7c9cff",
  magenta: "#c084fc",
  cyan: "#5ce1c8",
  white: "#d6d9e0",
  brightBlack: "#5b6070",
  brightRed: "#fca5a5",
  brightGreen: "#86efac",
  brightYellow: "#fde047",
  brightBlue: "#a5b8ff",
  brightMagenta: "#d8b4fe",
  brightCyan: "#99f6e4",
  brightWhite: "#ffffff",
};

export default function TerminalImpl({ agentId, onData }: { agentId: string; onData?: (data: string) => void }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [term, setTerm] = useState<Terminal | null>(null);
  const onDataRef = useRef(onData);

  useEffect(() => {
    onDataRef.current = onData;
  }, [onData]);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const t = new Terminal({
      theme: THEME,
      allowTransparency: true,
      convertEol: true,
      fontFamily: "var(--font-geist-mono), ui-monospace, SFMono-Regular, Menlo, monospace",
      fontSize: 12.5,
      lineHeight: 1.35,
      scrollback: 10000,
      cursorBlink: false,
      cursorStyle: "bar",
    });
    const fit = new FitAddon();
    t.loadAddon(fit);
    t.open(host);
    const doFit = () => {
      try {
        fit.fit();
      } catch {
        /* host not visible yet */
      }
    };
    doFit();
    const ro = new ResizeObserver(doFit);
    ro.observe(host);
    const sub = t.onData((d) => onDataRef.current?.(d));
    const raf = requestAnimationFrame(() => setTerm(t));
    return () => {
      cancelAnimationFrame(raf);
      sub.dispose();
      ro.disconnect();
      t.dispose();
    };
  }, []);

  useEffect(() => {
    if (!term) return;
    let last = -1;
    let prev: OutputBuffer | undefined;
    const flush = (buf: OutputBuffer | undefined) => {
      if (!buf || buf === prev || !buf.loaded) return;
      prev = buf;
      const tail = buf.items.length ? buf.items[buf.items.length - 1].seq : -1;
      if (tail < last) {
        // buffer was replaced (e.g. reconnect resync) — redraw from scratch
        term.reset();
        last = -1;
      }
      let out = "";
      for (const it of buf.items) {
        if (it.seq > last) {
          out += it.chunk;
          last = it.seq;
        }
      }
      if (out) term.write(out);
    };
    flush(useStore.getState().outputs[agentId]);
    return useStore.subscribe((s) => flush(s.outputs[agentId]));
  }, [term, agentId]);

  return <div ref={hostRef} className="h-full w-full" />;
}
