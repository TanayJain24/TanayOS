"""Aggregations shared by REST routes and chat formatting."""
from __future__ import annotations

from typing import Any

from tanayos_core.models import ModelInfo

from .db import days_ago, start_of_today_utc
from .state import Orchestrator


def _model_keys(provider: str, model: str) -> set[str]:
    """Usage records and ModelInfo may spell names slightly differently ("qwen3:8b" vs "ollama:qwen3:8b")."""
    keys = {model}
    if model.startswith(provider + ":"):
        keys.add(model[len(provider) + 1:])
    return keys


async def merged_models(orch: Orchestrator) -> list[ModelInfo]:
    models = await orch.models()
    records = orch.db.usage_since(start_of_today_utc())
    counts: dict[tuple[str, str], list[int]] = {}
    for r in records:
        for name in _model_keys(r.provider, r.model):
            c = counts.setdefault((r.provider, name), [0, 0])
            c[0] += 1
            c[1] += r.input_tokens + r.output_tokens

    seen: set[tuple[str, str]] = set()
    out: list[ModelInfo] = []
    for m in models:
        key = None
        for name in _model_keys(m.provider, m.name):
            if (m.provider, name) in counts:
                key = (m.provider, name)
                break
        if key:
            req, tok = counts[key]
            m = m.model_copy(update={"requests_today": max(m.requests_today, req), "tokens_today": max(m.tokens_today, tok)})
            seen.add(key)
        seen.update((m.provider, n) for n in _model_keys(m.provider, m.name))
        out.append(m)
    # models that were used today but not reported by the answerer (e.g. claude_code)
    raw: dict[tuple[str, str], list[int]] = {}
    for r in records:
        c = raw.setdefault((r.provider, r.model), [0, 0])
        c[0] += 1
        c[1] += r.input_tokens + r.output_tokens
    for (provider, model), (req, tok) in raw.items():
        if not (_model_keys(provider, model) & {n for p, n in seen if p == provider}):
            out.append(ModelInfo(provider=provider, name=model, requests_today=req, tokens_today=tok))
            seen.add((provider, model))
    return out


def usage_summary(orch: Orchestrator, days: float = 1.0, limit: int = 500) -> dict[str, Any]:
    since = days_ago(days)  # rolling window: days=1 -> last 24h
    records = orch.db.usage_since(since)

    def bump(d: dict[str, dict[str, Any]], key: str, r) -> None:
        a = d.setdefault(key, {"requests": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "latency_ms_avg": None,
                               "_lat": []})
        a["requests"] += 1
        a["input_tokens"] += r.input_tokens
        a["output_tokens"] += r.output_tokens
        a["cost_usd"] += r.cost_usd or 0.0
        if r.latency_ms is not None:
            a["_lat"].append(r.latency_ms)

    by_model: dict[str, dict[str, Any]] = {}
    by_project: dict[str, dict[str, Any]] = {}
    for r in records:
        bump(by_model, f"{r.provider}:{r.model}", r)
        bump(by_project, r.project_id or "none", r)
    for d in (by_model, by_project):
        for a in d.values():
            lat = a.pop("_lat")
            a["latency_ms_avg"] = round(sum(lat) / len(lat)) if lat else None
            a["cost_usd"] = round(a["cost_usd"], 6)
    return {
        "since": since.isoformat(),
        "by_model": by_model,
        "by_project": by_project,
        "records": [r.model_dump(mode="json") for r in records[:limit]],
    }
