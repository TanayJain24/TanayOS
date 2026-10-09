"""Aggregations shared by REST routes and chat formatting."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from tanayos_core.models import ModelInfo, ProjectConfig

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


# ------------------------------------------------------------------ review match (Chrome side panel)
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]"}
_DEFAULT_PORTS = {"http": 80, "https": 443}


def normalize_origin(url: str | None) -> tuple[str, str, int] | None:
    """URL -> (scheme, host, port); path/query/hash ignored, localhost == 127.0.0.1, default ports filled in."""
    raw = (url or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = ("http://" if raw.split("/")[0].split(":")[0].lower() in _LOCAL_HOSTS else "https://") + raw
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or scheme not in _DEFAULT_PORTS:
        return None
    if host in _LOCAL_HOSTS:
        host = "localhost"
    return scheme, host, port or _DEFAULT_PORTS[scheme]


def origin_str(o: tuple[str, str, int]) -> str:
    """(scheme, host, port) -> "scheme://host[:port]" (default port omitted, like the browser's URL.origin)."""
    scheme, host, port = o
    return f"{scheme}://{host}" if _DEFAULT_PORTS.get(scheme) == port else f"{scheme}://{host}:{port}"


def review_origins_list(orch: Orchestrator) -> list[dict[str, str]]:
    """Every project's review origins, normalized (localhost == 127.0.0.1) -> [{origin, project_id}].
    The extension matches tabs against this locally, so it never has to send us a URL it doesn't own."""
    out: set[tuple[str, str]] = set()
    for cfg in orch.project_configs():
        for o in project_origins(orch, cfg):
            out.add((origin_str(o), cfg.id))
    return [{"origin": o, "project_id": pid} for o, pid in sorted(out)]


def project_origins(orch: Orchestrator, cfg: ProjectConfig) -> set[tuple[str, str, int]]:
    from .ship import ship_enabled

    urls: list[str | None] = [cfg.staging_url, *cfg.review_origins]
    if ship_enabled(cfg):
        st = orch.ship.state(cfg)
        urls += [x.get("url") for x in st.links] + [st.local_url]
    return {o for u in urls if (o := normalize_origin(u)) is not None}


def review_match_project(orch: Orchestrator, url: str) -> ProjectConfig | None:
    """Project whose origins include the page's origin; one whose ship has a report wins, then ship-enabled ones."""
    from .ship import ship_enabled

    origin = normalize_origin(url)
    if origin is None:
        return None
    matches = [c for c in orch.project_configs() if origin in project_origins(orch, c)]
    if not matches:
        return None
    return max(matches, key=lambda c: (orch.ship.state(c).report is not None if ship_enabled(c) else False,
                                       ship_enabled(c)))


# ------------------------------------------------------------------ /launch target validation
def resolve_launch(cfg: ProjectConfig, path: str | None, url: str | None) -> tuple[str, str | None]:
    """What the web app's /launch page may open for this project — never an arbitrary external redirect.
    -> ("local", "/path?query#hash" | None) for the project's dev server, or ("remote", url) for its staging /
    review origins. ValueError for anything else."""
    from .devserver import target_url

    local = f"http://localhost:{cfg.development.port}" if cfg.development and cfg.development.port else None
    if url:
        o = normalize_origin(url)
        if o is None or "://" not in url.strip():
            raise ValueError(f"not an absolute http(s) URL: {url!r}")
        parts = urlsplit(url.strip())
        rest = (parts.path or "/") + (f"?{parts.query}" if parts.query else "") + (f"#{parts.fragment}" if parts.fragment else "")
        if local and o == normalize_origin(local):
            target_url(local, rest)  # validates
            return "local", rest if rest != "/" else None
        remote = {x for u in [cfg.staging_url, *cfg.review_origins] if (x := normalize_origin(u)) is not None}
        if o in remote and o[1] != "localhost":
            return "remote", url.strip()
        raise ValueError(f"{url!r} is not {cfg.name}'s local or staging site")
    if path:
        target_url(local or "http://localhost", path)  # validates
    return "local", path or None
