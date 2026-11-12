"""Settings loaded from the repo-root `.env` (and the process environment, which wins).

The same object is handed to `tanayos_router.build_router/build_answerer` and
`tanayos_agents.build_claude_usage_monitor`. Every `.env` key is available both as a
lower-case attribute (`settings.gemini_api_key`) and by its env name (`settings["GEMINI_API_KEY"]`,
`settings.get("GEMINI_API_KEY")`).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict

DEFAULT_ROOT = Path(__file__).resolve().parents[3]


def _int(v: Any, default: int) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _bool(v: Any, default: bool = False) -> bool:
    if v is None or str(v).strip() == "":
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


class Settings(BaseModel):
    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)

    repo_root: Path
    data_dir: Path
    projects_dir: Path
    skills_dir: Path
    db_path: Path

    host: str = "127.0.0.1"
    orchestrator_port: int = 4200
    cors_origins: list[str] = ["http://127.0.0.1:4100", "http://localhost:4100"]

    ollama_host: str = "http://127.0.0.1:11434"
    local_model: str = "qwen3:4b-instruct"
    local_vision_model: str = "qwen2.5vl:7b"
    gemini_api_key: str = ""
    gemini_router_model: str = "gemini-3.5-flash-lite,gemini-3.6-flash,gemini-3.8-flash"
    gemini_model: str = "gemini-3.6-flash,gemini-3.8-flash,gemini-flash-latest"
    gemini_daily_limit: int = 200
    claude_enabled: bool = False
    claude_limit_5h_tokens: int = 8_000_000
    claude_limit_7d_tokens: int = 120_000_000
    claude_bin: str = "claude"

    git_cache_ttl_s: float = 10.0
    force_fallbacks: bool = False  # TANAYOS_FORCE_FALLBACKS=1 -> never import sibling packages (tests)
    env: dict[str, str] = {}

    # dict-style access by env name, for sibling packages that prefer it
    def get(self, key: str, default: Any = None) -> Any:
        if key in self.env:
            return self.env[key]
        return getattr(self, key.lower(), default)

    def __getitem__(self, key: str) -> Any:
        v = self.get(key, _MISSING)
        if v is _MISSING:
            raise KeyError(key)
        return v


_MISSING = object()


def load_settings() -> Settings:
    root = Path(os.environ.get("TANAYOS_ROOT") or DEFAULT_ROOT).expanduser().resolve()
    env: dict[str, str] = {k: v for k, v in dotenv_values(root / ".env").items() if v is not None}
    env.update({k: v for k, v in os.environ.items()})

    data_dir = Path(env.get("TANAYOS_DATA_DIR") or root / "data").expanduser().resolve()
    projects_dir = Path(env.get("TANAYOS_PROJECTS_DIR") or root / "projects").expanduser().resolve()
    skills_dir = Path(env.get("TANAYOS_SKILLS_DIR") or root / "skills").expanduser().resolve()

    known = dict(
        ollama_host=env.get("OLLAMA_HOST") or "http://127.0.0.1:11434",
        local_model=env.get("LOCAL_MODEL") or "qwen3:8b",
        local_vision_model=env.get("LOCAL_VISION_MODEL") or "qwen2.5vl:7b",
        gemini_api_key=(env.get("GEMINI_API_KEY_1") or env.get("GEMINI_API_KEY") or ""),
        gemini_router_model=(env.get("GEMINI_ROUTER_MODEL") or
                             "gemini-3.5-flash-lite,gemini-3.6-flash,gemini-3.8-flash"),
        gemini_model=env.get("GEMINI_MODEL") or "gemini-3.6-flash,gemini-3.8-flash,gemini-flash-latest",
        gemini_daily_limit=_int(env.get("GEMINI_DAILY_LIMIT"), 200),
        claude_enabled=_bool(env.get("CLAUDE_ENABLED"), False),
        claude_limit_5h_tokens=_int(env.get("CLAUDE_LIMIT_5H_TOKENS"), 8_000_000),
        claude_limit_7d_tokens=_int(env.get("CLAUDE_LIMIT_7D_TOKENS"), 120_000_000),
        claude_bin=env.get("CLAUDE_BIN") or "claude",
        orchestrator_port=_int(env.get("ORCHESTRATOR_PORT"), 4200),
        force_fallbacks=(env.get("TANAYOS_FORCE_FALLBACKS", "").lower() in ("1", "true", "yes")),
    )
    # expose any other .env keys as lower-case attributes too
    dotenv_keys = dotenv_values(root / ".env").keys()
    extras = {k.lower(): env[k] for k in dotenv_keys if k.lower() not in known and k in env}

    return Settings(
        repo_root=root,
        data_dir=data_dir,
        projects_dir=projects_dir,
        skills_dir=skills_dir,
        db_path=data_dir / "tanayos.db",
        env=env,
        **known,
        **extras,
    )
