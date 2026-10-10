import { Cpu, Globe, Sparkles, SquareTerminal, ExternalLink } from "lucide-react";
import type { ChatMessage } from "@/lib/types";
import { sourceOf, type Source } from "./source";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

const GLYPH: Record<Source, { icon: typeof Cpu; color: string; label: string }> = {
  claude: { icon: Sparkles, color: "#e8956f", label: "Claude" },
  local: { icon: Cpu, color: "#5ce1c8", label: "Local model (Qwen via Ollama)" },
  system: { icon: SquareTerminal, color: "#a5b8ff", label: "TanayOS (deterministic)" },
  external: { icon: Globe, color: "#93c5fd", label: "External model" },
  handoff: { icon: ExternalLink, color: "#d1d5db", label: "Handoff" },
};

/** Small glyph for the reply's source, shown beside the route chip. */
export function SourceGlyph({ message: m }: { message: ChatMessage }) {
  const g = GLYPH[sourceOf(m)];
  const Icon = g.icon;
  return (
    <span
      title={g.label}
      aria-label={g.label}
      className="inline-flex size-[18px] items-center justify-center rounded-md border border-white/[0.07] bg-white/[0.03]"
      style={{ color: g.color, boxShadow: `inset 0 0 8px -4px ${g.color}` }}
    >
      <Icon className="size-[11px]" strokeWidth={2.2} />
    </span>
  );
}

export function RouteChip({ message: m }: { message: ChatMessage }) {
  if (!m.route && !m.provider) return null;
  const parts = [m.route?.intent, m.route?.project, m.provider ?? m.route?.agent].filter(Boolean) as string[];
  const chip = (
    <span className="inline-flex items-center gap-1.5 rounded-md border border-white/[0.07] bg-white/[0.03] px-1.5 py-0.5 font-mono text-[10px] text-white/45">
      {parts.map((p, i) => (
        <span key={i} className="flex items-center gap-1.5">
          {i > 0 && <span className="text-white/20">·</span>}
          <span className={i === 0 ? "text-[#a5b8ff]" : ""}>{p}</span>
        </span>
      ))}
    </span>
  );
  if (!m.route) return chip;
  return (
    <Tooltip>
      <TooltipTrigger render={<span />}>{chip}</TooltipTrigger>
      <TooltipContent className="max-w-xs flex-col items-start bg-[#12141b] text-white ring-1 ring-white/10">
        <div className="font-mono text-[11px] text-white/70">
          {m.route.decided_by} · confidence {(m.route.confidence * 100).toFixed(0)}% · risk {m.route.risk}
        </div>
        {m.route.reason && <div className="text-[11px] text-white/50">{m.route.reason}</div>}
      </TooltipContent>
    </Tooltip>
  );
}
