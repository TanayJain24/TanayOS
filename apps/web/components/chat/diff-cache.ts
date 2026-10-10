"use client";

// One fetch per agent diff per session (cards and the sheet share it). Failures aren't cached.

import { fetchDiff } from "@/lib/actions";
import { diffStats } from "./highlight";

const cache = new Map<string, Promise<string>>();

export function getDiff(agentId: string, force = false): Promise<string> {
  let p = force ? undefined : cache.get(agentId);
  if (!p) {
    p = fetchDiff(agentId);
    cache.set(agentId, p);
    p.catch(() => cache.delete(agentId));
  }
  return p;
}

export type DiffStats = ReturnType<typeof diffStats>;

const stats = new Map<string, DiffStats>();

export async function getDiffStats(agentId: string): Promise<DiffStats> {
  const hit = stats.get(agentId);
  if (hit) return hit;
  const s = diffStats(await getDiff(agentId));
  stats.set(agentId, s);
  return s;
}

export const cachedDiffStats = (agentId: string) => stats.get(agentId) ?? null;
