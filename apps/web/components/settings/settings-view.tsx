"use client";

import { useEffect } from "react";
import { API_URL, WS_URL } from "@/lib/config";
import { loadDevServer } from "@/lib/actions";
import { DevServerControl } from "@/components/projects/dev-server-control";
import { useExtensionDetected } from "@/lib/extension";
import { useStore } from "@/lib/store";
import { Page, PageHeader, Section } from "@/components/common/page";
import { EffectsSection } from "./effects-section";
import { HelpSection } from "./help-section";
import { InstallSection } from "./install-section";
import { NotificationsSection } from "./notifications-section";
import { MemorySection } from "./memory-section";
import { KeybindsSection } from "./keybinds-section";

export function SettingsView() {
  const mode = useStore((s) => s.mode);
  const ws = useStore((s) => s.wsConnected);
  const health = useStore((s) => s.health);

  // /settings#help, #shortcuts, #extension …: scroll there once the sections have rendered
  useEffect(() => {
    const go = () => {
      const id = decodeURIComponent(window.location.hash.slice(1));
      if (id) requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" }));
    };
    go();
    window.addEventListener("hashchange", go);
    return () => window.removeEventListener("hashchange", go);
  }, []);

  const modeLabel =
    mode === "live" ? (ws ? "live" : "live · ws reconnecting") : mode === "mock" ? "mock data (opt-in)" : mode === "offline" ? "backend offline" : "connecting";
  const modeColor = mode === "live" ? (ws ? "#4ade80" : "#fb923c") : mode === "mock" ? "#facc15" : mode === "offline" ? "#f87171" : "#93c5fd";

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

        <div id="help" className="scroll-mt-6">
          <HelpSection />
        </div>

        <div id="shortcuts" className="scroll-mt-6">
          <KeybindsSection />
        </div>

        <div id="memory" className="scroll-mt-6">
          <MemorySection />
        </div>

        <div id="notifications" className="scroll-mt-6">
          <NotificationsSection />
        </div>

        <div id="effects" className="scroll-mt-6">
          <EffectsSection />
        </div>

        <div id="install" className="scroll-mt-6">
          <InstallSection />
        </div>

        <div id="dev-servers" className="scroll-mt-6">
          <DevServersSection />
        </div>

        <div id="extension" className="scroll-mt-6">
          <ExtensionSection />
        </div>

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

/** Every project with a `development:` server: status (managed/external, uptime, crashed + log) and controls. */
function DevServersSection() {
  const mode = useStore((s) => s.mode);
  const projects = useStore((s) => s.projects);
  const devServers = useStore((s) => s.devServers);
  const ids = projects.map((p) => p.id).join(",");
  useEffect(() => {
    if (mode !== "live") return;
    for (const id of ids.split(",").filter(Boolean)) void loadDevServer(id);
  }, [mode, ids]);
  const rows = projects.filter((p) => devServers[p.id]?.url);
  return (
    <Section title="Dev servers">
      {rows.length ? (
        <div className="space-y-2">
          {rows.map((p) => (
            <div key={p.id}>
              <div className="mb-1 text-[12px] text-white/60">{p.name}</div>
              <DevServerControl projectId={p.id} />
            </div>
          ))}
          <p className="pt-1 text-[11.5px] text-white/35">
            Servers TanayOS starts keep running when the orchestrator restarts. &ldquo;Open&rdquo; starts a stopped server and waits until the page
            has compiled.
          </p>
        </div>
      ) : (
        <p className="text-sm text-white/45">No project has a <span className="font-mono text-[12px]">development: {"{command, port}"}</span> configured.</p>
      )}
    </Section>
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

function Code({ children }: { children: React.ReactNode }) {
  return <code className="rounded bg-white/[0.07] px-1 font-mono text-[12px] break-all text-white/80">{children}</code>;
}

/** The TanayOS Verify Chrome extension: install steps, live detection, what it can touch. */
function ExtensionSection() {
  const detected = useExtensionDetected();
  const repo = useStore((s) => s.projects.find((p) => p.id === "tanayos")?.path);
  const folder = repo ? `${repo.replace(/\/+$/, "")}/extension` : "<TanayOS repo>/extension";
  return (
    <Section
      title="Browser extension"
      right={
        <span
          className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[10.5px]"
          style={detected ? { color: "#4ade80", borderColor: "#4ade8055", background: "#4ade8014" } : { color: "#a1a1aa", borderColor: "#ffffff1a" }}
          aria-live="polite"
        >
          {detected ? "Extension detected ✓" : "Extension not detected"}
        </span>
      }
    >
      <div className="space-y-4 text-sm leading-relaxed text-white/60">
        <p>
          <span className="text-white/85">TanayOS Verify</span> puts the ship report&apos;s checklist in Chrome&apos;s side panel next to your staging
          site, so you can mark each fix <span className="text-[#86efac]">✓ fixed</span> or <span className="text-[#fbbf24]">✗ needs work</span> while you
          click through it. &ldquo;Verify on staging&rdquo; buttons hand off to it when it&apos;s installed (otherwise they just open a new tab).
        </p>
        <div>
          <div className="label mb-1.5">Install (once)</div>
          <ol className="list-inside list-decimal space-y-1 text-[13px] text-white/70 marker:text-white/30">
            <li>
              Open <Code>chrome://extensions</Code> (paste it in the address bar).
            </li>
            <li>
              Turn on <span className="text-white/85">Developer mode</span> (top right).
            </li>
            <li>
              Click <span className="text-white/85">Load unpacked</span> and select <Code>{folder}</Code>.
            </li>
            <li>Reload this tab — the badge above turns green.</li>
          </ol>
        </div>
        <div>
          <div className="label mb-1.5">What it can access</div>
          <ul className="space-y-1 text-[13px] text-white/70">
            <li>
              • The TanayOS API on <Code>127.0.0.1:4200</Code> only (REST + websocket) — nothing else on the network.
            </li>
            <li>• The active tab&apos;s URL, to match the page to a project (staging link, localhost, or review origins).</li>
            <li>• It never reads or changes the pages you visit — the checklist lives in the browser&apos;s side panel, not in the site.</li>
          </ul>
        </div>
      </div>
    </Section>
  );
}
