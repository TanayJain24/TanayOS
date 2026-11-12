"""Fallback awareness: per-provider health, model.fallback records, listeners, provider info on answers."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from conftest import run
from test_answerer import GEMINI_OK, IMG, Fake, _answerer, _dec
from tanayos_router import answerer as ans
from tanayos_router.gemini import reset_gemini_health
from tanayos_router.ollama import reset_ollama_health


@pytest.fixture(autouse=True)
def _clean():
    ans.reset_fallbacks()
    reset_gemini_health()
    reset_ollama_health()
    yield
    ans.reset_fallbacks()
    reset_gemini_health()
    reset_ollama_health()


def _by_model(responses: dict[str, httpx.Response]):
    """Gemini fake answering per model name in the URL."""
    def handle(req: httpx.Request) -> httpx.Response:
        model = req.url.path.split("/models/")[1].split(":")[0]
        return responses[model]
    return handle


class ModelFake(Fake):
    def __init__(self, responses, **kw):
        super().__init__(gemini=True, **kw)
        self._h = _by_model(responses)

    def handle(self, req):
        if req.url.host == "gemini.test":
            self.calls.append((req.url.host, req.url.path, None))
            return self._h(req)
        return super().handle(req)


def test_clean_gemini_answer_is_not_a_fallback(settings):
    a = _answerer(settings, Fake(gemini=httpx.Response(200, json=GEMINI_OK)))
    r = run(a.answer("q", _dec("general_question")))
    assert r.provider == "gemini:gemini-2.5-flash" and r.answered_by == "gemini-2.5-flash"
    assert r.fallback is None and r.note == ""
    h = ans.provider_health()
    assert h["gemini"]["gemini-2.5-flash"]["status"] == "ok"
    assert h["gemini"]["gemini-2.5-flash"]["latency_ms"] is not None
    assert h["falling_back"] is False and h["recent_fallbacks"] == []


def test_gemini_503_falls_to_next_gemini_model(settings):
    settings.gemini_model = "gemini-3.5-flash,gemini-3.8-flash"
    fake = ModelFake({
        "gemini-3.5-flash": httpx.Response(503, json={"error": {"message": "The model is overloaded"}}),
        "gemini-3.8-flash": httpx.Response(200, json=GEMINI_OK),
    })
    a = _answerer(settings, fake)
    r = run(a.answer("q", _dec("general_question")))
    assert r.provider == "gemini:gemini-3.8-flash" and r.answered_by == "gemini-3.8-flash"
    assert r.fallback and r.fallback["from"] == "gemini-3.5-flash" and r.fallback["to"] == "gemini-3.8-flash"
    assert r.note == "gemini-3.5-flash overloaded (503) → answered by gemini-3.8-flash"
    h = ans.provider_health()
    assert h["gemini"]["gemini-3.5-flash"]["status"] == "overloaded"
    assert h["gemini"]["gemini-3.8-flash"]["status"] == "ok"
    assert h["falling_back"] is True and h["fallback"]["note"] == r.note


def test_all_gemini_fail_answers_with_local_qwen(settings):
    settings.gemini_model = "gemini-3.5-flash,gemini-3.8-flash"
    fake = ModelFake({
        "gemini-3.5-flash": httpx.Response(503, json={"error": {"message": "overloaded"}}),
        "gemini-3.8-flash": httpx.Response(404, json={"error": {"message": "not found"}}),
    })
    a = _answerer(settings, fake)
    r = run(a.answer("q", _dec("general_question")))
    assert r.provider == "ollama:qwen3:8b" and r.text == "local answer"  # provider string unchanged
    assert r.answered_by == "qwen3:8b"
    assert r.note == ("gemini-3.5-flash overloaded (503), gemini-3.8-flash retired (404) "
                      "→ answered by local Qwen (qwen3:8b)")
    assert r.provider_info["note"] == r.note
    h = ans.provider_health()
    assert h["gemini"]["gemini-3.8-flash"]["status"] == "retired"
    assert h["ollama"]["status"] == "up" and h["ollama"]["model"] == "qwen3:8b"


def test_quota_429_marks_quota_and_later_answers_still_flag_fallback(settings):
    a = _answerer(settings, Fake(gemini=httpx.Response(429, json={"error": {"message": "quota"}})))
    r = run(a.answer("q", _dec("general_question")))
    assert "quota exhausted (429)" in r.note and ans.provider_health()["gemini"]["gemini-2.5-flash"]["status"] == "quota"
    r2 = run(a.answer("q2", _dec("general_question")))  # quota marked for the day: not even tried
    assert r2.provider == "ollama:qwen3:8b" and "quota exhausted" in r2.note
    assert len(ans.recent_fallbacks()) == 2


def test_missing_key_is_not_a_fallback(settings):
    settings.gemini_api_key = ""
    a = _answerer(settings, Fake())
    r = run(a.answer("q", _dec("general_question")))
    assert r.provider == "ollama:qwen3:8b" and r.fallback is None
    assert ans.recent_fallbacks() == []


def test_simple_question_uses_gemini_without_touching_local(settings):
    a = _answerer(settings, Fake(gemini=httpx.Response(200, json=GEMINI_OK), ollama_up=False))
    r = run(a.answer("how are lessons stored", _dec("simple_question")))
    assert r.provider == "gemini:gemini-2.5-flash"
    assert r.note == ""
    assert "ollama" not in ans.provider_health() or ans.provider_health()["ollama"].get("status") != "down"


def test_nothing_available_records_none(settings):
    a = _answerer(settings, Fake(gemini=httpx.Response(503), ollama_up=False))
    r = run(a.answer("q", _dec("general_question")))
    assert r.provider == "none" and r.note.endswith("→ no model could answer")


def test_image_fallback_to_handoff(settings):
    a = _answerer(settings, Fake(gemini=httpx.Response(429), tags=("qwen3:8b",)))
    r = run(a.answer("what's this", _dec("image_question"), attachments=[IMG]))
    assert r.provider == "handoff" and "→ answered by ChatGPT handoff" in r.note


def test_listener_gets_events_and_marks_published(settings):
    seen = []

    async def listener(e):
        seen.append(e)

    remove = ans.add_fallback_listener(listener)
    try:
        a = _answerer(settings, Fake(gemini=httpx.Response(503)))
        run(a.answer("q", _dec("general_question")))
    finally:
        remove()
    assert len(seen) == 1 and seen[0]["to"] == "qwen3:8b" and seen[0]["preferred"] == "gemini"
    assert ans.unpublished_fallbacks() == []  # already delivered


def test_buffer_holds_events_without_listener(settings):
    a = _answerer(settings, Fake(gemini=httpx.Response(503)))
    run(a.answer("q", _dec("general_question")))
    pending = ans.unpublished_fallbacks()
    assert len(pending) == 1 and pending[0]["reason"].startswith("gemini-2.5-flash overloaded")
    assert ans.unpublished_fallbacks() == []


def test_broken_listener_never_breaks_answering(settings):
    def bad(_e):
        raise RuntimeError("boom")

    remove = ans.add_fallback_listener(bad)
    try:
        a = _answerer(settings, Fake(gemini=httpx.Response(503)))
        r = run(a.answer("q", _dec("general_question")))
    finally:
        remove()
    assert r.text == "local answer"


def test_clean_preferred_answer_clears_falling_back(settings):
    state = {"code": 503}

    def gem(_body):
        return httpx.Response(state["code"], json=GEMINI_OK if state["code"] == 200 else {})

    a = _answerer(settings, Fake(gemini=gem))
    run(a.answer("q", _dec("general_question")))
    assert ans.falling_back() is not None
    # Gemini is still failing, so another Gemini-first answer does not clear the fallback.
    run(a.answer("q", _dec("simple_question")))
    assert ans.falling_back() is not None
    state["code"] = 200
    run(a.answer("q", _dec("general_question")))
    assert ans.falling_back() is None
    assert ans.provider_health()["falling_back"] is False


def test_concurrent_answers_keep_failures_separate(settings):
    fake_bad = Fake(gemini=httpx.Response(503))
    fake_ok = Fake(gemini=httpx.Response(200, json=GEMINI_OK))
    bad, ok = _answerer(settings, fake_bad), _answerer(settings, fake_ok)

    async def both():
        return await asyncio.gather(bad.answer("q", _dec("general_question")), ok.answer("q", _dec("general_question")))

    r_bad, r_ok = run(both())
    assert r_bad.fallback is not None and r_ok.fallback is None


def test_slow_ollama_is_marked_slow(settings, monkeypatch):
    from tanayos_router import ollama as ol
    monkeypatch.setattr(ol, "SLOW_MS", -1)
    a = _answerer(settings, Fake())
    run(a.answer("q", _dec("simple_question")))
    assert ans.provider_health()["ollama"]["status"] == "slow"
