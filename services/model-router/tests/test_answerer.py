from __future__ import annotations

import json
from datetime import date

import httpx

from conftest import ollama_chat_response, run
from tanayos_core.models import ChatAttachment, RouterDecision
from tanayos_router import RouterState, build_answerer

GEMINI_OK = {
    "candidates": [{"content": {"parts": [{"text": "It is 2x sin x + x^2 cos x."}]}, "finishReason": "STOP"}],
    "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 12, "totalTokenCount": 42},
}
IMG = ChatAttachment(mime="image/png", data_b64="aGVsbG8=")


class Fake:
    """Routes requests by host/path; records every call."""

    def __init__(self, *, gemini=None, ollama_up=True, tags=("qwen3:8b",), local_text="local answer"):
        self.calls: list[tuple[str, str, dict | None]] = []
        self.gemini = gemini  # callable(body)->Response | Response | None
        self.ollama_up = ollama_up
        self.tags = list(tags)
        self.local_text = local_text

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        self.calls.append((req.url.host, req.url.path, body))
        if req.url.host == "gemini.test":
            assert req.headers["x-goog-api-key"] == "test-key"
            if self.gemini is None:
                raise httpx.ConnectError("no gemini", request=req)
            return self.gemini(body) if callable(self.gemini) else self.gemini
        if not self.ollama_up:
            raise httpx.ConnectError("refused", request=req)
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": t, "size": 5_000_000_000} for t in self.tags]})
        if req.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b", "size": 6_000_000_000}]})
        if req.url.path == "/api/chat":
            return ollama_chat_response(self.local_text, 40, 10)
        return httpx.Response(404)

    def hosts(self) -> list[str]:
        return [f"{h}{p}" for h, p, _ in self.calls]


def _dec(intent: str, project: str | None = None) -> RouterDecision:
    return RouterDecision(intent=intent, project=project)


def _answerer(settings, fake: Fake, sink_list: list | None = None):
    async def sink(u):
        if sink_list is not None:
            sink_list.append(u)
    return build_answerer(settings, sink, transport=fake.transport())


def test_general_question_uses_gemini(settings):
    fake, usage = Fake(gemini=httpx.Response(200, json=GEMINI_OK)), []
    a = _answerer(settings, fake, usage)
    r = run(a.answer("derivative of x^2 sin x", _dec("general_question")))
    assert r.provider == "gemini:gemini-2.5-flash"
    assert "cos x" in r.text and r.handoff_url is None
    assert r.usage.input_tokens == 30 and r.usage.output_tokens == 12 and r.usage.provider == "gemini"
    assert usage == [r.usage]
    assert fake.hosts() == ["gemini.test/v1beta/models/gemini-2.5-flash:generateContent"]
    assert RouterState(settings.state_file).gemini_used() == 1


def test_gemini_429_falls_back_to_local_and_stops_for_the_day(settings):
    fake, usage = Fake(gemini=httpx.Response(429, json={"error": {"message": "quota"}})), []
    a = _answerer(settings, fake, usage)
    r = run(a.answer("who won the 2018 world cup", _dec("general_question")))
    assert r.provider == "ollama:qwen3:8b" and r.text == "local answer"
    assert r.usage.input_tokens == 40 and r.usage.output_tokens == 10
    assert any("429" in x for x in r.attempts)
    # second call doesn't even try Gemini
    fake.calls.clear()
    r = run(a.answer("another one", _dec("general_question")))
    assert r.provider == "ollama:qwen3:8b"
    assert all(h != "gemini.test" for h, _, _ in fake.calls)
    state = json.loads(settings.state_file.read_text())
    assert state["gemini_exhausted"] is True and state["date"] == date.today().isoformat()


def test_daily_limit_and_reset(settings):
    fake = Fake(gemini=httpx.Response(200, json=GEMINI_OK))
    a = _answerer(settings, fake)
    for _ in range(settings.gemini_daily_limit):
        assert run(a.answer("q", _dec("general_question"))).provider.startswith("gemini")
    assert run(a.answer("q", _dec("general_question"))).provider.startswith("ollama")
    # a new local day resets the counter
    data = json.loads(settings.state_file.read_text())
    data["date"] = "2000-01-01"
    settings.state_file.write_text(json.dumps(data))
    assert run(a.answer("q", _dec("general_question"))).provider.startswith("gemini")


def test_simple_question_uses_gemini_with_context(settings):
    fake = Fake(gemini=httpx.Response(200, json=GEMINI_OK))
    a = _answerer(settings, fake)
    r = run(a.answer("how are lessons stored?", _dec("simple_question", "pantheon"), context="Pantheon uses Postgres."))
    assert r.provider == "gemini:gemini-2.5-flash" and r.usage.project_id == "pantheon"
    body = fake.calls[-1][2]
    assert "Pantheon uses Postgres." in body["contents"][0]["parts"][0]["text"]
    assert fake.hosts() == ["gemini.test/v1beta/models/gemini-2.5-flash:generateContent"]


def test_no_key_and_no_ollama_degrades(settings):
    settings.gemini_api_key = ""
    fake = Fake(gemini=None, ollama_up=False)
    a = _answerer(settings, fake)
    r = run(a.answer("hi", _dec("general_question")))
    assert r.provider == "none" and "Ollama" in r.text and r.usage is None


def test_image_gemini_vision(settings):
    seen = []

    def gem(body):
        seen.append(body)
        return httpx.Response(200, json=GEMINI_OK)

    a = _answerer(settings, Fake(gemini=gem))
    r = run(a.answer("what's in this?", _dec("image_question"), attachments=[IMG]))
    assert r.provider.startswith("gemini") and r.usage.kind == "vision"
    assert seen[0]["contents"][0]["parts"][1] == {"inline_data": {"mime_type": "image/png", "data": "aGVsbG8="}}


def test_image_local_vision_when_gemini_quota_gone(settings):
    fake = Fake(gemini=httpx.Response(429), tags=("qwen3:8b", "qwen2.5vl:7b"))
    a = _answerer(settings, fake)
    r = run(a.answer("what's in this?", _dec("image_question"), attachments=[IMG]))
    assert r.provider == "ollama:qwen2.5vl:7b" and r.handoff_url is None
    chat = [b for h, p, b in fake.calls if p == "/api/chat"][0]
    assert chat["model"] == "qwen2.5vl:7b" and chat["messages"][-1]["images"] == ["aGVsbG8="]


def test_image_handoff_when_nothing_available(settings):
    fake = Fake(gemini=httpx.Response(429), tags=("qwen3:8b",))
    a = _answerer(settings, fake)
    r = run(a.answer("what's in this?", _dec("image_question"), attachments=[IMG]))
    assert r.provider == "handoff"
    assert r.handoff_url == "https://chatgpt.com/"
    assert "no free vision provider" in r.text
    assert not any(p == "/api/chat" for _, p, _ in fake.calls)


def test_models_lists_local_and_gemini(settings):
    fake = Fake(gemini=httpx.Response(200, json=GEMINI_OK), tags=("qwen3:8b", "qwen2.5vl:7b"))
    a = _answerer(settings, fake)
    run(a.answer("q", _dec("general_question")))
    ms = run(a.models())
    local = {m.name: m for m in ms if m.provider == "ollama"}
    assert local["qwen3:8b"].loaded is True and local["qwen3:8b"].size_bytes == 6_000_000_000
    assert local["qwen2.5vl:7b"].loaded is False
    g = [m for m in ms if m.provider == "gemini"][0]
    assert g.quota_used_today == 1 and g.quota_limit == 5 and g.available is True
    assert g.requests_today == 1 and g.tokens_today == 42


def test_models_when_everything_down(settings):
    settings.gemini_api_key = ""
    a = _answerer(settings, Fake(ollama_up=False))
    ms = run(a.models())
    assert [(m.provider, m.name, m.available) for m in ms] == [
        ("ollama", "qwen3:8b", False), ("gemini", "gemini-2.5-flash", False)]


def test_think_tags_stripped_from_local_answers(settings):
    a = _answerer(settings, Fake(local_text="<think>reasoning</think>\n\nFinal."))
    r = run(a.answer("q", _dec("simple_question")))
    assert r.text == "Final."
