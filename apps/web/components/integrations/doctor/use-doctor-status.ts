"use client";

import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { useStore } from "@/lib/store";
import { useNow } from "@/lib/use-now";
import { fallbackOf, fetchStatus, type DoctorStatus, type FallbackEvent } from "./api";
import { mockStatus } from "./mock";

const POLL_MS = 60_000;
const TOAST_KEY = "tanayos.doctor.fallbackToasted";
const LIVE_FALLBACK_MS = 30 * 60_000; // a fallback event counts as "falling back now" for 30 min (matches the API)

/** "Gemini overloaded — answering with local Qwen" from a fallback record. */
export function fallbackHeadline(f: FallbackEvent): string {
  const from = (f.from ?? "").startsWith("gemini") ? "Gemini" : (f.from ?? "").startsWith("local") ? "Local model" : f.from ?? "Model";
  const why = /overloaded/.test(f.reason ?? "")
    ? "overloaded"
    : /quota/.test(f.reason ?? "")
      ? "out of quota"
      : /retired/.test(f.reason ?? "")
        ? "unavailable"
        : /not running/.test(f.reason ?? "")
          ? "not running"
          : "failing";
  const p = f.provider ?? "";
  const to = p.startsWith("ollama:")
    ? /qwen/i.test(p) ? "local Qwen" : "the local model"
    : p.startsWith("gemini:")
      ? p.slice(7)
      : p === "handoff"
        ? "a ChatGPT handoff"
        : null;
  return to ? `${from} ${why} — answering with ${to}` : `${from} ${why} — no model could answer`;
}

function toastOnce(f: FallbackEvent) {
  try {
    if (sessionStorage.getItem(TOAST_KEY)) return;
    sessionStorage.setItem(TOAST_KEY, "1");
  } catch {
    /* storage blocked: still toast */
  }
  toast.warning(fallbackHeadline(f), { description: f.note, duration: 9000 });
}

/**
 * Doctor state for the top-bar dot: polls GET /doctor/status every 60 s (live mode) and watches the event stream
 * for model.fallback events. The first fallback in a browser session shows a toast.
 */
export function useDoctorStatus(): { status: DoctorStatus | null; fallback: FallbackEvent | null } {
  const mode = useStore((s) => s.mode);
  const events = useStore((s) => s.events);
  const [status, setStatus] = useState<DoctorStatus | null>(null);
  const [polledAt, setPolledAt] = useState(0);
  const now = useNow();

  useEffect(() => {
    if (mode === "mock") {
      const t = setTimeout(() => setStatus(mockStatus()), 0);
      return () => clearTimeout(t);
    }
    if (mode !== "live") return;
    let alive = true;
    const load = () =>
      fetchStatus()
        .then((s) => {
          if (!alive) return;
          setStatus(s);
          setPolledAt(Date.now());
        })
        .catch(() => {
          /* older API without the doctor: no dot */
        });
    void load();
    const t = setInterval(load, POLL_MS);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [mode]);

  const latestEvent = useMemo(() => {
    for (const e of events) {
      const f = fallbackOf(e);
      if (f) return f;
    }
    return null;
  }, [events]);

  useEffect(() => {
    if (!latestEvent) return;
    toastOnce(latestEvent);
  }, [latestEvent]);

  useEffect(() => {
    if (mode === "mock" && status?.fallback) {
      const t = setTimeout(() => status.fallback && toastOnce(status.fallback), 1500);
      return () => clearTimeout(t);
    }
  }, [mode, status]);

  // an event that arrived after the last poll wins (it comes instantly over the socket); otherwise trust the API,
  // which knows whether a clean answer from the preferred model has happened since
  const evAt = latestEvent ? Date.parse(latestEvent.at) : 0;
  const fresh = latestEvent && evAt > polledAt && (!now || now - evAt < LIVE_FALLBACK_MS) ? latestEvent : null;
  const fallback = fresh ?? (status?.falling_back ? status.fallback : null);
  return { status, fallback };
}
