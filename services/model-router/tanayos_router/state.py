"""Tiny persisted counters (data/router_state.json): Gemini daily quota + per-model daily stats.
Resets on local-date change."""
from __future__ import annotations

import json
import os
import threading
from datetime import date
from pathlib import Path
from typing import Any


class RouterState:
    def __init__(self, path: Path, gemini_daily_limit: int = 200) -> None:
        self.path = Path(path)
        self.gemini_daily_limit = gemini_daily_limit
        self._lock = threading.Lock()

    # ---- persistence ----
    def _today(self) -> str:
        return date.today().isoformat()  # local date

    def _fresh(self) -> dict[str, Any]:
        return {"date": self._today(), "gemini_requests": 0, "gemini_exhausted": False, "models": {}}

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text())
            if not isinstance(data, dict) or data.get("date") != self._today():
                return self._fresh()
            data.setdefault("gemini_requests", 0)
            data.setdefault("gemini_exhausted", False)
            data.setdefault("models", {})
            return data
        except (OSError, ValueError):
            return self._fresh()

    def _save(self, data: dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, indent=2))
            os.replace(tmp, self.path)
        except OSError as exc:  # never break answering because of the counter file
            print(f"[model-router] could not write {self.path}: {exc!r}")

    # ---- gemini quota ----
    def gemini_used(self) -> int:
        with self._lock:
            return int(self._load()["gemini_requests"])

    def gemini_exhausted(self) -> bool:
        with self._lock:
            d = self._load()
            return bool(d["gemini_exhausted"]) or d["gemini_requests"] >= self.gemini_daily_limit

    def count_gemini_request(self) -> int:
        with self._lock:
            d = self._load()
            d["gemini_requests"] += 1
            self._save(d)
            return d["gemini_requests"]

    def mark_gemini_exhausted(self) -> None:
        with self._lock:
            d = self._load()
            d["gemini_exhausted"] = True
            self._save(d)

    # ---- per-model daily stats (for ModelInfo.requests_today / tokens_today) ----
    def record_model(self, model_key: str, tokens: int) -> None:
        with self._lock:
            d = self._load()
            m = d["models"].setdefault(model_key, {"requests": 0, "tokens": 0})
            m["requests"] += 1
            m["tokens"] += int(tokens or 0)
            self._save(d)

    def model_stats(self, model_key: str) -> tuple[int, int]:
        with self._lock:
            m = self._load()["models"].get(model_key) or {}
            return int(m.get("requests", 0)), int(m.get("tokens", 0))
