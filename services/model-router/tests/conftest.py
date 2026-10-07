from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from tanayos_core.models import ProjectConfig
from tanayos_router import OllamaProvider, Settings

# Hermetic copies of projects/*.yaml (so editing the real configs doesn't break tests).
PROJECTS = [
    ProjectConfig(id="pantheon", name="Pantheon", path="/tmp/pantheon",
                  aliases=["pantheon", "debate", "pf", "lessons", "drills", "supabase"], skills=["pantheon", "git"]),
    ProjectConfig(id="racing-ai", name="Racing AI", path="/tmp/evo",
                  aliases=["racing", "racing ai", "evo", "evoracingsim", "torcs", "simulator", "driving sim", "sim",
                           "3d race", "race the ai", "race against the ai", "ai race", "human race"],
                  skills=["racing-ai", "git"]),
    ProjectConfig(id="racing-generations", name="Racing Generations", path="/tmp/rg",
                  aliases=["racing generations", "generations", "rewards"], skills=["racing-ai", "git"]),
    ProjectConfig(id="rov", name="Purdue ROV", path="/tmp/rov",
                  aliases=["rov", "purdue rov", "x18", "x19", "iceberg", "reality capture", "opencv"],
                  skills=["rov"]),
    ProjectConfig(id="tanayos", name="TanayOS", path="/tmp/tanayos",
                  aliases=["tanayos", "tanay os", "this app", "dashboard"], skills=["git"]),
]


@pytest.fixture
def projects() -> list[ProjectConfig]:
    return PROJECTS


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        ollama_host="http://ollama.test:11434",
        local_model="qwen3:8b",
        local_vision_model="qwen2.5vl:7b",
        gemini_api_key="test-key",
        gemini_model="gemini-2.5-flash",
        gemini_daily_limit=5,
        gemini_base_url="https://gemini.test",
        data_dir=tmp_path,
    )


def run(coro):
    return asyncio.run(coro)


def down_transport() -> httpx.MockTransport:
    """Everything refuses to connect (Ollama not installed / not running)."""
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)
    return httpx.MockTransport(handler)


def ollama_chat_response(content: str | dict, prompt_tokens: int = 50, out_tokens: int = 20) -> httpx.Response:
    if isinstance(content, dict):
        content = json.dumps(content)
    return httpx.Response(200, json={
        "model": "qwen3:8b", "message": {"role": "assistant", "content": content}, "done": True,
        "prompt_eval_count": prompt_tokens, "eval_count": out_tokens,
    })


@pytest.fixture
def down_provider(settings: Settings) -> OllamaProvider:
    return OllamaProvider(settings, transport=down_transport())
