"""Provider API-key pools with deterministic rotation on quota exhaustion."""
from __future__ import annotations

import os
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import TypeVar

PLACEHOLDER_RE = re.compile(r"^(your_.+_here|changeme|todo|replace.?me)?$", re.IGNORECASE)
T = TypeVar("T")


def collect_keys(prefix: str, env: Mapping[str, str] | None = None) -> list[str]:
    """Collect ``PREFIX``, ``PREFIX_1``, ``PREFIX_2`` ... in numeric order."""
    source = env if env is not None else os.environ
    found: list[tuple[int, str]] = []
    bare = _clean(source.get(prefix, ""))
    if bare:
        found.append((0, bare))
    pattern = re.compile(rf"^{re.escape(prefix)}_(\d+)$")
    for name, raw in source.items():
        match = pattern.match(name)
        if match and (value := _clean(raw)):
            found.append((int(match.group(1)), value))
    found.sort(key=lambda item: item[0])
    return list(dict.fromkeys(value for _, value in found))


def _clean(raw: str | None) -> str:
    value = (raw or "").strip()
    return "" if not value or PLACEHOLDER_RE.match(value) else value


def _status_code(exc: BaseException | None) -> int | None:
    if exc is None:
        return None
    response = getattr(exc, "response", None)
    value = (
        getattr(exc, "status_code", None)
        or getattr(exc, "code", None)
        or getattr(response, "status_code", None)
    )
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def is_rate_limited(exc: BaseException | None = None, status_code: int | None = None) -> bool:
    if status_code == 429 or _status_code(exc) == 429:
        return True
    text = str(exc or "").lower()
    return any(token in text for token in ("429", "resource exhausted", "rate limit", "quota"))


def is_auth_error(exc: BaseException) -> bool:
    if _status_code(exc) in (401, 403):
        return True
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    return any(token in name for token in ("unauth", "permission", "forbidden")) or any(
        token in text
        for token in ("401", "403", "unauthenticated", "invalid api key", "api key not valid", "permission denied")
    )


def is_timeout_error(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    return any(token in name for token in ("timeout", "deadline")) or any(
        token in text for token in ("timeout", "timed out", "deadline exceeded")
    )


class KeyManager:
    """Thread-safe active key pool.

    A quota-limited key is removed from the active pool for this process. This
    prevents the next request from immediately selecting a key already known to
    be exhausted. ``rotate`` returns the next active key, or ``None`` when the
    provider's pool is exhausted.
    """

    def __init__(
        self,
        prefix: str,
        env: Mapping[str, str] | None = None,
        keys: Sequence[str] | None = None,
    ) -> None:
        self.prefix = prefix
        self._keys = list(dict.fromkeys(keys if keys is not None else collect_keys(prefix, env)))
        self._active = list(self._keys)
        self._index = 0
        self._lock = threading.Lock()

    @classmethod
    def for_provider(cls, prefix: str, env: Mapping[str, str] | None = None) -> "KeyManager":
        return cls(prefix, env=env)

    @property
    def keys(self) -> list[str]:
        return list(self._keys)

    @property
    def active_keys(self) -> list[str]:
        with self._lock:
            return list(self._active)

    def configured(self) -> bool:
        return bool(self._active)

    def current(self) -> str | None:
        with self._lock:
            if not self._active:
                return None
            self._index %= len(self._active)
            return self._active[self._index]

    def rotate(self, *, exhausted: bool = True) -> str | None:
        """Advance after a failed key, optionally removing it from the active pool."""
        with self._lock:
            if not self._active:
                return None
            if exhausted:
                self._active.pop(self._index % len(self._active))
                if not self._active:
                    self._index = 0
                    return None
                self._index %= len(self._active)
            else:
                self._index = (self._index + 1) % len(self._active)
            return self._active[self._index]

    def call_with_rotation(self, fn: Callable[[str], T]) -> T:
        last: BaseException | None = None
        while (key := self.current()) is not None:
            try:
                return fn(key)
            except BaseException as exc:
                last = exc
                if is_rate_limited(exc):
                    self.rotate(exhausted=True)
                    continue
                raise
        if last is not None:
            raise last
        raise RuntimeError(f"no API keys configured for {self.prefix}")


# Compatibility name retained for callers from the partially completed refactor.
KeyRotator = KeyManager

_MANAGERS: dict[str, KeyManager] = {}
_MANAGERS_LOCK = threading.Lock()


def key_manager(prefix: str, env: Mapping[str, str] | None = None) -> KeyManager:
    """Return the process-wide pool for a provider."""
    configured = collect_keys(prefix, env)
    with _MANAGERS_LOCK:
        manager = _MANAGERS.get(prefix)
        if manager is None or (env is not None and manager.keys != configured):
            manager = KeyManager(prefix, keys=configured)
            _MANAGERS[prefix] = manager
        return manager


def rotator(prefix: str, env: Mapping[str, str] | None = None) -> KeyManager:
    """Backward-compatible alias for :func:`key_manager`."""
    return key_manager(prefix, env)


def reset_key_managers() -> None:
    with _MANAGERS_LOCK:
        _MANAGERS.clear()


reset_rotators = reset_key_managers
