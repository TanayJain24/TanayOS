"""TanayOS agent entry: `python -m tanayos_router "prompt" --path . [--codex]`."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .executors import ExecutionResult, run_codex_priority, run_free_stack
from .router import classify_execution, wants_codex
from .settings import Settings


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="tanayos_router", description="Route and execute a coding prompt.")
    p.add_argument("prompt", nargs="*", help="Coding prompt. #codex in the text bypasses the router.")
    p.add_argument("--path", default=".", help="Working directory for the executor")
    p.add_argument("--codex", action="store_true", help="Bypass the router and run Codex CLI immediately")
    p.add_argument("--json", action="store_true", help="Print the unified result object as JSON")
    return p.parse_args(argv)


def execute(prompt: str, path: str, *, flag_codex: bool, settings: Settings | None = None) -> ExecutionResult:
    if wants_codex(prompt, flag=flag_codex):
        return run_codex_priority(prompt, path)
    decision = asyncio.run(classify_execution(prompt, path, settings=settings, force_codex=False))
    if decision.target_tier == "CODEX_PRIORITY":
        return run_codex_priority(prompt, path)
    return run_free_stack(decision.target_model, prompt, path, settings=settings)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    prompt = " ".join(args.prompt).strip()
    if not prompt:
        from .cli import main as tui_main
        tui_args = ["--path", args.path]
        if args.codex:
            tui_args.append("--codex")
        return tui_main(tui_args)
    result = execute(prompt, args.path, flag_codex=args.codex)
    if args.json:
        print(json.dumps(result.unified(), ensure_ascii=False, indent=2))
    else:
        if result.text:
            print(result.text)
        if not result.ok:
            if result.stderr:
                print(result.stderr, file=sys.stderr)
            elif result.error:
                print(result.error, file=sys.stderr)
            return result.exit_code if result.exit_code not in (None, 0) else 1
    return 0 if result.ok else (result.exit_code or 1)


if __name__ == "__main__":
    raise SystemExit(main())
