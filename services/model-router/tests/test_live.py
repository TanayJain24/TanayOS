"""Live smoke test against a real local Ollama. Skipped unless Ollama is up with the local model."""
from __future__ import annotations

import time

import pytest

from conftest import run
from tanayos_router import OllamaProvider, Settings, build_router


def _live_settings() -> Settings | None:
    s = Settings.from_env()
    p = OllamaProvider(s)
    if not run(p.health()) or not run(p.has_model(s.local_model)):
        return None
    return s


@pytest.mark.live
def test_live_llm_routing(projects):
    s = _live_settings()
    if s is None:
        pytest.skip("Ollama not running or local model not pulled")
    # This is intentionally the legacy injected-provider test. Production build_router(s)
    # constructs Gemini; keeping this explicit prevents a live test from consuming cloud quota.
    router = build_router(s, provider=OllamaProvider(s))
    for msg in ["the sim's car physics feel off at high speed", "who painted the mona lisa"]:
        t0 = time.perf_counter()
        d = run(router.route(msg, projects))
        dt = time.perf_counter() - t0
        print(f"\n[live] {msg!r} -> {d.intent}/{d.project} by {d.decided_by} in {dt:.2f}s")
        assert d.decided_by == "llm"
