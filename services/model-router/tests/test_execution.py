from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx

from tanayos_router.executors import run_codex_priority, run_free_stack
from tanayos_router.key_manager import KeyManager, collect_keys
from tanayos_router.router import classify_execution, heuristic_execution
from tanayos_router.settings import Settings


def test_google_sdk_client_is_reused_per_key(monkeypatch):
    from tanayos_router import router as router_mod

    made = []

    def fake_new(key):
        made.append(key)
        return object()

    router_mod._google_client.cache_clear()
    monkeypatch.setattr(router_mod, "_new_google_client", fake_new)
    try:
        assert router_mod._google_client("key-a") is router_mod._google_client("key-a")
        assert router_mod._google_client("key-a") is not router_mod._google_client("key-b")
        assert made == ["key-a", "key-b"]
    finally:
        router_mod._google_client.cache_clear()


def test_collect_keys_skips_placeholders_and_deduplicates():
    env = {
        "GROQ_API_KEY": "bare",
        "GROQ_API_KEY_1": "your_groq_key_1_here",
        "GROQ_API_KEY_2": "second",
        "GROQ_API_KEY_3": "bare",
    }
    assert collect_keys("GROQ_API_KEY", env) == ["bare", "second"]


def test_key_manager_removes_exhausted_keys():
    manager = KeyManager("X", keys=["one", "two"])
    seen = []

    def call(key):
        seen.append(key)
        if key == "one":
            raise RuntimeError("HTTP 429 quota exhausted")
        return "ok"

    assert manager.call_with_rotation(call) == "ok"
    assert seen == ["one", "two"]
    assert manager.active_keys == ["two"]


def test_explicit_codex_bypasses_all_routers(settings):
    decision = asyncio.run(classify_execution("fix it #codex", ".", settings=settings))
    assert decision.target_tier == "CODEX_PRIORITY"
    assert decision.target_model == "codex"
    assert decision.decided_by == "override"


def test_large_repo_scan_stays_on_free_stack():
    decision = heuristic_execution("scan the entire repo and list outdated imports")
    assert decision.target_tier == "FREE_STACK"


def test_complex_multifile_refactor_uses_codex_priority():
    decision = heuristic_execution("perform a systemic multi-file refactor of authentication")
    assert decision.target_tier == "CODEX_PRIORITY"


def test_rest_schema_uses_google_supported_subset():
    from tanayos_router.router import EXECUTION_SCHEMA

    assert "additionalProperties" not in EXECUTION_SCHEMA


def test_ollama_fallback_returns_structured_decision(settings):
    class BrokenGemini:
        async def generate(self, *args, **kwargs):
            raise RuntimeError("401 unauthenticated")

    class Local:
        async def classify_messages(self, messages, schema):
            assert schema["required"] == ["target_tier", "target_model", "reasoning"]
            return {"target_tier": "FREE_STACK", "target_model": "codestral", "reasoning": "small edit"}

    decision = asyncio.run(classify_execution("add a helper", settings=settings, gemini=BrokenGemini(), ollama=Local()))
    assert decision.target_tier == "FREE_STACK"
    assert decision.target_model == "codestral"
    assert decision.decided_by == "ollama"


def test_groq_rotates_after_429(tmp_path):
    seen = []

    def handler(request: httpx.Request):
        seen.append(request.headers["authorization"])
        if len(seen) == 1:
            return httpx.Response(429, text="quota")
        return httpx.Response(200, json={"choices": [{"message": {"content": "done"}}]})

    env = {"GROQ_API_KEY_1": "first", "GROQ_API_KEY_2": "second"}
    settings = Settings(data_dir=tmp_path, env=env, groq_api_keys=["first", "second"])
    result = run_free_stack("groq_llama_70b", "do it", tmp_path, settings=settings,
                            transport=httpx.MockTransport(handler))
    assert result.ok and result.text == "done"
    assert seen == ["Bearer first", "Bearer second"]


def test_codex_result_is_unified(tmp_path):
    calls = []

    def runner(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="finished\n", stderr="")

    result = run_codex_priority("fix it", tmp_path, runner=runner)
    assert calls[0][0] == ["codex", "exec", "fix it", "--path", str(tmp_path.resolve())]
    assert calls[0][1]["capture_output"] is True and calls[0][1]["text"] is True
    assert result.unified()["text"] == "finished"
