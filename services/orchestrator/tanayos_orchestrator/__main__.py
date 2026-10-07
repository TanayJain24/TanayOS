"""`python -m tanayos_orchestrator` — serves on 127.0.0.1 only (never 0.0.0.0)."""
from __future__ import annotations

import uvicorn

from .settings import load_settings


def main() -> None:
    s = load_settings()
    uvicorn.run("tanayos_orchestrator.app:app", host="127.0.0.1", port=s.orchestrator_port, log_level="info")


if __name__ == "__main__":
    main()
