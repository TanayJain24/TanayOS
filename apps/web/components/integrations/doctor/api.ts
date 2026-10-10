// Doctor API (orchestrator: services/orchestrator/tanayos_orchestrator/integrations/doctor.py).
import { API_URL } from "@/lib/config";
import type { TanayEvent } from "@/lib/types";

export type CheckStatus = "ok" | "warn" | "fail";

export interface CheckFix {
  label: string;
  command?: string | null;
  /** true: POST /fix/{id} can do it with one click. false: show the command for the user to run. */
  action: boolean;
}

export interface DoctorCheck {
  id: string;
  name: string;
  group: string;
  status: CheckStatus;
  ok: boolean;
  detail: string;
  critical: boolean;
  source: string;
  fix: CheckFix | null;
  answered_by?: string;
  latency_ms?: number;
}

export interface FallbackEvent {
  id: string;
  at: string;
  preferred?: string;
  from?: string;
  to?: string;
  provider?: string;
  reason?: string;
  note: string;
  intent?: string;
}

export interface DoctorRun {
  ran_at: string;
  fast: boolean;
  duration_ms: number;
  summary: Record<CheckStatus, number>;
  checks: DoctorCheck[];
  groups: string[];
  models: { falling_back: boolean; fallback: FallbackEvent | null };
}

export interface DoctorStatus {
  ran_at: string | null;
  level: CheckStatus;
  summary: Record<CheckStatus, number>;
  problems: { id: string; name: string; status: CheckStatus; detail: string }[];
  falling_back: boolean;
  fallback: FallbackEvent | null;
}

export interface ProviderHealth {
  gemini: Record<string, { model: string; status: string; latency_ms: number | null; http_status?: number | null; at: string; detail?: string }>;
  ollama: { status: string; latency_ms?: number | null; model?: string | null; at?: string; detail?: string };
  falling_back: boolean;
  fallback: FallbackEvent | null;
  recent_fallbacks: FallbackEvent[];
  configured?: { gemini: string[]; local: string; gemini_key: boolean };
}

export interface FixResult {
  ok: boolean;
  message: string;
  check?: DoctorCheck;
}

const BASE = `${API_URL}/api/integrations/doctor`;

async function req<T>(path: string, init: RequestInit = {}, timeoutMs = 20_000): Promise<T> {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(`${BASE}${path}`, { ...init, signal: ctrl.signal });
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const b = await res.json();
        if (b?.detail) detail = String(b.detail);
      } catch {
        /* ignore */
      }
      throw new Error(detail || `HTTP ${res.status}`);
    }
    return (await res.json()) as T;
  } finally {
    clearTimeout(t);
  }
}

export const fetchChecks = (fast: boolean) => req<DoctorRun>(`/checks?fast=${fast ? 1 : 0}`, {}, fast ? 30_000 : 120_000);
export const fetchStatus = () => req<DoctorStatus>("/status", {}, 30_000);
export const fetchModels = () => req<ProviderHealth>("/models");
export const postFix = (id: string) => req<FixResult>(`/fix/${encodeURIComponent(id)}`, { method: "POST" }, 60_000);

/** A model.fallback event (the API publishes "model.fallback", or "model.response" + data.event until the core
 *  EventType lists it). */
export function fallbackOf(e: TanayEvent): FallbackEvent | null {
  const t = e.type as string;
  const d = (e.data ?? {}) as Record<string, unknown>;
  if (t !== "model.fallback" && !(t === "model.response" && d.event === "model.fallback")) return null;
  if (typeof d.note !== "string") return null;
  return { ...(d as unknown as FallbackEvent), at: typeof d.at === "string" ? d.at : e.ts };
}

export const STATUS_COLOR: Record<CheckStatus, string> = { ok: "#4ade80", warn: "#facc15", fail: "#f87171" };
export const STATUS_LABEL: Record<CheckStatus, string> = { ok: "OK", warn: "Warning", fail: "Failing" };
