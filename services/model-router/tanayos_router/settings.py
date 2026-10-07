"""Router settings, read from env and the repo-root `.env` (see `.env.example`)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

# services/model-router/tanayos_router/settings.py -> repo root is 3 levels above the package dir
REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover
        return
    env_file = Path(os.environ.get("TANAYOS_ROOT", REPO_ROOT)) / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)  # real env wins over .env


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    ollama_host: str = "http://127.0.0.1:11434"
    local_model: str = "qwen3:4b-instruct"
    local_vision_model: str = "qwen2.5vl:7b"
    embed_model: str = ""  # empty -> local_model
    local_answer_max_tokens: int = 400
    ollama_keep_alive: str = "2h"  # keep qwen3 loaded between chats (~5.6 GB RAM); reload costs ~25s on an M1
    ollama_num_ctx: int = 4096
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash,gemini-3.8-flash,gemini-flash-latest"
    gemini_model_timeout_s: float = 30.0
    gemini_daily_limit: int = 200
    gemini_base_url: str = "https://generativelanguage.googleapis.com"
    data_dir: Path = field(default_factory=lambda: REPO_ROOT / "data")
    router_timeout_s: float = 30.0  # first classify may include a cold model load
    answer_timeout_s: float = 120.0
    allow_cloud_fallback: bool = True  # local-intent questions may go to Gemini if Ollama is down
    max_context_chars: int = 6000  # cap project/skill context to keep local prompts short
    # earlier chat turns given to the LLM router (after the cached prefix); ~+0.2s typical. 0 disables.
    router_history_messages: int = 6

    @property
    def state_file(self) -> Path:
        return Path(self.data_dir) / "router_state.json"

    @classmethod
    def from_env(cls, **overrides: Any) -> "Settings":
        _load_dotenv()
        s = cls(
            ollama_host=_normalize_host(os.environ.get("OLLAMA_HOST", "") or cls.ollama_host),
            local_model=os.environ.get("LOCAL_MODEL", "") or cls.local_model,
            local_vision_model=os.environ.get("LOCAL_VISION_MODEL", "") or cls.local_vision_model,
            embed_model=os.environ.get("OLLAMA_EMBED_MODEL", ""),
            ollama_keep_alive=os.environ.get("OLLAMA_KEEP_ALIVE", "") or cls.ollama_keep_alive,
            ollama_num_ctx=_int("OLLAMA_NUM_CTX", cls.ollama_num_ctx),
            gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
            gemini_model=os.environ.get("GEMINI_MODEL", "") or cls.gemini_model,
            gemini_daily_limit=_int("GEMINI_DAILY_LIMIT", cls.gemini_daily_limit),
            gemini_base_url=os.environ.get("GEMINI_BASE_URL", "") or cls.gemini_base_url,
            data_dir=Path(os.environ.get("TANAYOS_DATA_DIR", "") or (REPO_ROOT / "data")).expanduser(),
            router_timeout_s=_float("ROUTER_LLM_TIMEOUT", cls.router_timeout_s),
            answer_timeout_s=_float("ANSWER_TIMEOUT", cls.answer_timeout_s),
            allow_cloud_fallback=_bool("ALLOW_CLOUD_FALLBACK", cls.allow_cloud_fallback),
            router_history_messages=max(0, _int("ROUTER_HISTORY_MESSAGES", cls.router_history_messages)),
        )
        for k, v in overrides.items():
            if hasattr(s, k) and v is not None:
                setattr(s, k, v)
        return s


def _normalize_host(h: str) -> str:
    h = h.strip().rstrip("/")
    if not h.startswith(("http://", "https://")):
        h = "http://" + h  # OLLAMA_HOST is often "127.0.0.1:11434"
    if h.count(":") == 1:  # no port
        h += ":11434"
    return h


def coerce_settings(settings: Any = None) -> Settings:
    """Accept None, our Settings, a dict, or any object with matching attribute names
    (e.g. the orchestrator's own settings object)."""
    if settings is None:
        return Settings.from_env()
    if isinstance(settings, Settings):
        return settings
    names = [f.name for f in fields(Settings)]
    if isinstance(settings, dict):
        src = settings
    else:
        src = {n: getattr(settings, n) for n in names if hasattr(settings, n)}
    overrides = {k: v for k, v in src.items() if k in names}
    if "data_dir" in overrides:
        overrides["data_dir"] = Path(overrides["data_dir"])
    if "ollama_host" in overrides:
        overrides["ollama_host"] = _normalize_host(str(overrides["ollama_host"]))
    return Settings.from_env(**overrides)
