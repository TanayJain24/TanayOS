"""Access logs must never contain query strings (the extension used to send full page URLs)."""
from __future__ import annotations

import io
import logging
import logging.config

from tanayos_orchestrator.__main__ import StripQueryFilter, log_config


def _record(*args):
    return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d', args, None)


def test_filter_strips_query_from_access_args():
    rec = _record("127.0.0.1:5000", "GET", "/api/review/match?url=https%3A%2F%2Faccounts.google.com%2Fo%3Fstate%3Dabc", "1.1", 404)
    assert StripQueryFilter().filter(rec) is True
    line = rec.getMessage()
    assert line == '127.0.0.1:5000 - "GET /api/review/match HTTP/1.1" 404'
    assert "state" not in line and "google" not in line


def test_filter_leaves_plain_paths_and_msgs():
    rec = _record("127.0.0.1:5000", "GET", "/api/health", "1.1", 200)
    StripQueryFilter().filter(rec)
    assert rec.getMessage() == '127.0.0.1:5000 - "GET /api/health HTTP/1.1" 200'
    rec2 = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, 'GET /x?token=1 HTTP/1.1', None, None)
    StripQueryFilter().filter(rec2)
    assert rec2.getMessage() == "GET /x HTTP/1.1"


def test_log_config_wires_filter_on_uvicorn_access():
    cfg = log_config()
    assert "strip_query" in cfg["handlers"]["access"]["filters"]
    logging.config.dictConfig(cfg)
    try:
        logger = logging.getLogger("uvicorn.access")
        buf = io.StringIO()
        handler = logging.StreamHandler(buf)
        for f in logger.handlers[0].filters:
            handler.addFilter(f)
        logger.addHandler(handler)
        logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", "/api/review/match?url=https://gemini.google.com/app/x", "1.1", 200)
        logger.removeHandler(handler)
        out = buf.getvalue()
        assert "/api/review/match HTTP/1.1" in out and "gemini" not in out
    finally:
        logging.config.dictConfig({"version": 1, "disable_existing_loggers": False})
