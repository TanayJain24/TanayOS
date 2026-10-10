import type { ChatMessage } from "@/lib/types";

/** Where an assistant reply came from — drives its entrance animation and the glyph by the route chip. */
export type Source = "claude" | "local" | "system" | "external" | "handoff";

export function sourceOf(m: Pick<ChatMessage, "provider" | "agent_id" | "route">): Source {
  const p = (m.provider ?? "").toLowerCase();
  if (p === "system" || p === "orchestrator" || p === "tanayos") return "system";
  if (p === "handoff") return "handoff";
  if (p.startsWith("claude") || p === "anthropic" || m.agent_id) return "claude";
  if (p.startsWith("ollama") || p.startsWith("qwen") || p === "local" || m.route?.agent === "local") return "local";
  if (p) return "external";
  return m.route?.agent === "system" ? "system" : "external";
}

/** A message that just arrived (vs history loaded on open): only those get the flashy entrances. */
export function isFresh(createdAt: string, windowMs = 15_000): boolean {
  const t = Date.parse(createdAt);
  return Number.isFinite(t) && Date.now() - t < windowMs;
}
