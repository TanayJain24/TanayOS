from __future__ import annotations

import json
from types import SimpleNamespace

import httpx

from conftest import run
from tanayos_router import OllamaProvider, Settings
from tanayos_router.settings import coerce_settings


def test_stream_filters_think(settings):
    chunks = ["<think>", "secret", "</think>", "Hel", "lo", "!"]
    lines = "\n".join(json.dumps({"message": {"content": c}, "done": False}) for c in chunks)
    lines += "\n" + json.dumps({"message": {"content": ""}, "done": True}) + "\n"
    t = httpx.MockTransport(lambda r: httpx.Response(200, content=lines.encode()))
    p = OllamaProvider(settings, transport=t)

    async def collect():
        return [c async for c in p.stream("hi")]

    assert "".join(run(collect())) == "Hello!"


def test_health_and_embed(settings):
    def h(req: httpx.Request):
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        assert json.loads(req.content)["model"] == "qwen3:8b"
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2]]})

    p = OllamaProvider(settings, transport=httpx.MockTransport(h))
    assert run(p.health()) is True
    assert run(p.embed("x")) == [0.1, 0.2]


def test_coerce_foreign_settings(tmp_path):
    s = coerce_settings(SimpleNamespace(data_dir=str(tmp_path), ollama_host="127.0.0.1:11434", unrelated=1))
    assert isinstance(s, Settings)
    assert s.state_file == tmp_path / "router_state.json"
    assert s.ollama_host == "http://127.0.0.1:11434"
