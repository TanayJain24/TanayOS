"""`python -m tanayos_orchestrator` — serves on 127.0.0.1 only (never 0.0.0.0)."""
from __future__ import annotations

import copy
import logging
import re

import uvicorn
from uvicorn.config import LOGGING_CONFIG

from .settings import load_settings

# '"GET /api/review/match?url=https://... HTTP/1.1"' -> '"GET /api/review/match HTTP/1.1"'
_QUERY_RE = re.compile(r"\?[^\s\"]*")


class StripQueryFilter(logging.Filter):
    """Drop query strings from uvicorn access-log lines: they can carry full page URLs / OAuth state the
    browser extension (or anything else) sent us, and none of that belongs in a log file."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and args:
            # uvicorn.access: (client_addr, method, full_path, http_version, status_code)
            record.args = tuple(_QUERY_RE.sub("", a) if isinstance(a, str) and "?" in a else a for a in args)
        if isinstance(record.msg, str) and "?" in record.msg:
            record.msg = _QUERY_RE.sub("", record.msg)
        return True


def log_config() -> dict:
    """uvicorn's default logging config + StripQueryFilter on the access logger."""
    cfg = copy.deepcopy(LOGGING_CONFIG)
    cfg.setdefault("filters", {})["strip_query"] = {"()": StripQueryFilter}
    cfg["handlers"]["access"].setdefault("filters", []).append("strip_query")
    return cfg


def main() -> None:
    s = load_settings()
    uvicorn.run("tanayos_orchestrator.app:app", host="127.0.0.1", port=s.orchestrator_port, log_level="info",
                log_config=log_config())


if __name__ == "__main__":
    main()
