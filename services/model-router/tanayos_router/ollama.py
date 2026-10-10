"""Ollama provider over plain REST (httpx). Implements tanayos_core.interfaces.LocalModelProvider."""
from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

from tanayos_core.models import ChatAttachment, ModelInfo

from .settings import Settings, coerce_settings

_THINK_RE = re.compile(r"<think>.*?(</think>|$)", re.DOTALL | re.IGNORECASE)


def strip_think(text: str) -> str:
    """qwen3 may emit <think>...</think> even with think=false on older Ollama builds."""
    return _THINK_RE.sub("", text or "").strip()


# ---------- health (in memory; read by the doctor via tanayos_router.answerer.provider_health) ----------
# status: unknown | up | slow (an answer took > SLOW_MS) | down (not reachable) | error
SLOW_MS = 20_000
_HEALTH: dict[str, Any] = {"status": "unknown"}


def record_ollama(status: str, *, latency_ms: int | None = None, model: str | None = None, detail: str = "",
                  output_tokens: int | None = None) -> None:
    prev = dict(_HEALTH)
    now_s = datetime.now(timezone.utc).isoformat()
    _HEALTH.clear()
    _HEALTH.update({
        "status": status, "at": now_s, "detail": detail[:200],
        "model": model or prev.get("model"),
        # keep the last measured answer latency when this was just a reachability probe
        "latency_ms": latency_ms if latency_ms is not None else prev.get("latency_ms"),
        "output_tokens": output_tokens if output_tokens is not None else prev.get("output_tokens"),
        "last_ok_at": now_s if status in ("up", "slow") else prev.get("last_ok_at"),
    })


def ollama_health() -> dict[str, Any]:
    return dict(_HEALTH)


def reset_ollama_health() -> None:
    _HEALTH.clear()
    _HEALTH["status"] = "unknown"


class OllamaError(RuntimeError):
    pass


class OllamaUnavailable(OllamaError):
    """Server not reachable (not installed / not running)."""


@dataclass
class LocalResult:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0


class OllamaProvider:
    """LocalModelProvider backed by Ollama's REST API.

    `transport` is for tests (httpx.MockTransport)."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        model: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = coerce_settings(settings)
        self.base_url = self.settings.ollama_host
        self.model = model or self.settings.local_model
        self.name = f"ollama:{self.model}"
        self._transport = transport
        self.last_result: LocalResult | None = None

    # ---- http ----
    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            transport=self._transport,
            timeout=httpx.Timeout(timeout, connect=2.0),
        )

    async def _post(self, path: str, body: dict, timeout: float) -> dict:
        try:
            async with self._client(timeout) as c:
                r = await c.post(path, json=body)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise OllamaUnavailable(f"Ollama not reachable at {self.base_url}: {exc!r}") from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama request failed: {exc!r}") from exc
        if r.status_code >= 400:
            raise OllamaError(f"Ollama {path} -> HTTP {r.status_code}: {r.text[:300]}")
        try:
            return r.json()
        except ValueError as exc:
            raise OllamaError(f"Ollama {path} returned non-JSON") from exc

    async def _get(self, path: str, timeout: float = 3.0) -> dict:
        try:
            async with self._client(timeout) as c:
                r = await c.get(path)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise OllamaUnavailable(f"Ollama not reachable at {self.base_url}") from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama request failed: {exc!r}") from exc
        if r.status_code >= 400:
            raise OllamaError(f"Ollama {path} -> HTTP {r.status_code}")
        return r.json()

    def _options(self, **extra: Any) -> dict:
        opts = {"num_ctx": self.settings.ollama_num_ctx}
        opts.update({k: v for k, v in extra.items() if v is not None})
        return opts

    @staticmethod
    def _messages(prompt: str, system: str | None, images: list[ChatAttachment] | None = None) -> list[dict]:
        msgs: list[dict] = []
        if system:
            msgs.append({"role": "system", "content": system})
        user: dict[str, Any] = {"role": "user", "content": prompt}
        if images:
            user["images"] = [a.data_b64 for a in images]
        msgs.append(user)
        return msgs

    # ---- core chat (returns tokens too; used by the answerer) ----
    async def chat(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        format: dict | str | None = None,
        timeout: float | None = None,
        temperature: float | None = None,
        num_predict: int | None = None,
        keep_alive: str | None = None,
    ) -> LocalResult:
        model = model or self.model
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": False,  # qwen3 thinking off: faster, and routing doesn't need it
            "keep_alive": keep_alive or self.settings.ollama_keep_alive,
            "options": self._options(temperature=temperature, num_predict=num_predict),
        }
        if format is not None:
            body["format"] = format
        t0 = time.perf_counter()
        try:
            try:
                data = await self._post("/api/chat", body, timeout or self.settings.answer_timeout_s)
            except OllamaError as exc:
                # Models without thinking support reject "think"; retry once without it.
                if "think" in str(exc).lower() and "HTTP 400" in str(exc):
                    body.pop("think", None)
                    data = await self._post("/api/chat", body, timeout or self.settings.answer_timeout_s)
                else:
                    raise
        except OllamaUnavailable as exc:
            record_ollama("down", model=model, detail=str(exc))
            raise
        except OllamaError as exc:
            record_ollama("error", model=model, detail=str(exc))
            raise
        latency = int((time.perf_counter() - t0) * 1000)
        text = strip_think((data.get("message") or {}).get("content", ""))
        res = LocalResult(
            text=text,
            model=model,
            input_tokens=int(data.get("prompt_eval_count") or 0),
            output_tokens=int(data.get("eval_count") or 0),
            latency_ms=latency,
        )
        self.last_result = res
        record_ollama("slow" if latency > SLOW_MS else "up", latency_ms=latency, model=model,
                      output_tokens=res.output_tokens)
        return res

    # ---- LocalModelProvider protocol ----
    async def generate(
        self, prompt: str, system: str | None = None, *, images: list[ChatAttachment] | None = None
    ) -> str:
        res = await self.chat(self._messages(prompt, system, images))
        return res.text

    async def stream(self, prompt: str, system: str | None = None) -> AsyncIterator[str]:
        body = {
            "model": self.model,
            "messages": self._messages(prompt, system),
            "stream": True,
            "think": False,
            "keep_alive": self.settings.ollama_keep_alive,
            "options": self._options(),
        }
        in_think = False
        try:
            async with self._client(self.settings.answer_timeout_s) as c:
                async with c.stream("POST", "/api/chat", json=body) as r:
                    if r.status_code >= 400:
                        raise OllamaError(f"Ollama stream -> HTTP {r.status_code}")
                    async for line in r.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            obj = json.loads(line)
                        except ValueError:
                            continue
                        chunk = (obj.get("message") or {}).get("content", "")
                        # defensive <think> filtering (tags arrive as their own tokens in practice)
                        out = []
                        while chunk:
                            if in_think:
                                end = chunk.lower().find("</think>")
                                if end < 0:
                                    chunk = ""
                                else:
                                    chunk = chunk[end + len("</think>"):]
                                    in_think = False
                            else:
                                start = chunk.lower().find("<think>")
                                if start < 0:
                                    out.append(chunk)
                                    chunk = ""
                                else:
                                    out.append(chunk[:start])
                                    chunk = chunk[start + len("<think>"):]
                                    in_think = True
                        text = "".join(out)
                        if text:
                            yield text
                        if obj.get("done"):
                            break
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise OllamaUnavailable(f"Ollama not reachable at {self.base_url}") from exc

    async def classify(self, prompt: str, schema: dict, system: str | None = None) -> dict:
        """Structured output: Ollama constrains decoding to `schema` (format=<json schema>)."""
        return await self.classify_messages(self._messages(prompt, system), schema)

    async def classify_messages(self, messages: list[dict], schema: dict, *, timeout: float | None = None) -> dict:
        res = await self.chat(
            messages,
            format=schema,
            timeout=timeout or self.settings.router_timeout_s,
            temperature=0,
            num_predict=200,
        )
        return parse_json_object(res.text)

    async def embed(self, text: str) -> list[float]:
        model = self.settings.embed_model or self.model
        data = await self._post(
            "/api/embed",
            {"model": model, "input": text, "keep_alive": self.settings.ollama_keep_alive},
            self.settings.answer_timeout_s,
        )
        embs = data.get("embeddings") or []
        if embs:
            return list(embs[0])
        return list(data.get("embedding") or [])  # legacy /api/embeddings shape

    async def health(self) -> bool:
        try:
            await self._get("/api/tags", timeout=2.0)
        except OllamaUnavailable as exc:
            record_ollama("down", detail=str(exc))
            return False
        except OllamaError:
            return False
        if _HEALTH.get("status") in ("unknown", "down"):
            record_ollama("up", detail="reachable")
        return True

    # ---- discovery ----
    async def tags(self) -> list[dict]:
        return list((await self._get("/api/tags")).get("models") or [])

    async def has_model(self, name: str) -> bool:
        try:
            names = {m.get("name") or m.get("model") for m in await self.tags()}
        except OllamaError:
            return False
        return name in names or (":" not in name and f"{name}:latest" in names)

    async def list_models(self) -> list[ModelInfo]:
        """Pulled models (/api/tags) + which are loaded in memory (/api/ps)."""
        try:
            tags = await self.tags()
        except OllamaError:
            return [ModelInfo(provider="ollama", name=self.model, available=False)]
        try:
            ps = (await self._get("/api/ps")).get("models") or []
        except OllamaError:
            ps = []
        loaded = {m.get("name") or m.get("model"): m for m in ps}
        out = []
        for m in tags:
            name = m.get("name") or m.get("model")
            out.append(
                ModelInfo(
                    provider="ollama",
                    name=name,
                    size_bytes=(loaded.get(name) or {}).get("size") or m.get("size"),
                    loaded=name in loaded,
                    available=True,
                )
            )
        if not any(i.name == self.model for i in out):
            out.insert(0, ModelInfo(provider="ollama", name=self.model, available=False))
        return out


def parse_json_object(text: str) -> dict:
    text = strip_think(text)
    try:
        obj = json.loads(text)
    except ValueError:
        s, e = text.find("{"), text.rfind("}")
        if s < 0 or e <= s:
            raise OllamaError(f"model did not return JSON: {text[:200]!r}")
        try:
            obj = json.loads(text[s : e + 1])
        except ValueError as exc:
            raise OllamaError(f"model returned invalid JSON: {text[:200]!r}") from exc
    if not isinstance(obj, dict):
        raise OllamaError("model JSON is not an object")
    return obj
