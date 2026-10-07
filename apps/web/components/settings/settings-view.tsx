"use client";

import { API_URL, WS_URL } from "@/lib/config";
import { useStore } from "@/lib/store";
import { Page, PageHeader, Section } from "@/components/common/page";

export function SettingsView() {
  const mode = useStore((s) => s.mode);
  const ws = useStore((s) => s.wsConnected);
  const health = useStore((s) => s.health);

  const modeLabel = mode === "live" ? (ws ? "live" : "live · ws reconnecting") : mode === "mock" ? "offline · mock data" : "connecting";
  const modeColor = mode === "live" ? (ws ? "#4ade80" : "#fb923c") : mode === "mock" ? "#facc15" : "#93c5fd";

  return (
    <Page className="max-w-3xl">
      <PageHeader eyebrow="settings" title="Settings" />
      <div className="space-y-4">
        <Section title="Connection">
          <dl className="space-y-2.5 font-mono text-[12px]">
            <Row k="status">
              <span style={{ color: modeColor }}>● {modeLabel}</span>
            </Row>
            <Row k="api">{API_URL}/api</Row>
            <Row k="websocket">{WS_URL}</Row>
            {health && (
              <Row k="services">
                {(["ollama", "gemini", "claude_cli"] as const).map((k) => (
                  <span key={k} className="mr-3" style={{ color: health[k] ? "#4ade80" : "#f87171" }}>
                    {health[k] ? "✓" : "✗"} {k}
                  </span>
                ))}
              </Row>
            )}
          </dl>
        </Section>

        <Section title="Configuration">
          <div className="space-y-3 text-sm leading-relaxed text-white/60">
            <p>
              Backend settings (Ollama host, Gemini key and daily limit, Claude usage thresholds, ports) live in{" "}
              <code className="rounded bg-white/[0.07] px-1 font-mono text-[12px] text-white/80">.env</code> at the repo root — copy{" "}
              <code className="rounded bg-white/[0.07] px-1 font-mono text-[12px] text-white/80">.env.example</code> and restart the orchestrator.
            </p>
            <p>
              The UI reads <code className="rounded bg-white/[0.07] px-1 font-mono text-[12px] text-white/80">NEXT_PUBLIC_API_URL</code> (default{" "}
              <span className="font-mono text-[12px]">http://127.0.0.1:4200</span>). Set it in{" "}
              <code className="rounded bg-white/[0.07] px-1 font-mono text-[12px] text-white/80">apps/web/.env.local</code> and restart{" "}
              <span className="font-mono text-[12px]">npm run dev</span>.
            </p>
            <p className="text-white/40">
              Claude usage limits are self-calibrated estimates — tune <span className="font-mono text-[12px]">CLAUDE_LIMIT_5H_TOKENS</span> and{" "}
              <span className="font-mono text-[12px]">CLAUDE_LIMIT_7D_TOKENS</span> until warnings line up with when you actually get rate-limited.
            </p>
            <p className="text-white/40">Everything binds to 127.0.0.1. Nothing is exposed to the network.</p>
          </div>
        </Section>
      </div>
    </Page>
  );
}

function Row({ k, children }: { k: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-4">
      <dt className="w-24 shrink-0 text-white/35">{k}</dt>
      <dd className="min-w-0 break-all text-white/75">{children}</dd>
    </div>
  );
}
