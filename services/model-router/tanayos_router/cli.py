"""Full-screen TanayOS terminal interface, launched by the ``tanayos`` command."""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from rich.markdown import Markdown
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.containers import Container
from textual.widgets import Footer, Header, Input, RichLog, Static

from .executors import ExecutionResult, run_codex_priority, run_free_stack
from .router import ExecutionDecision, classify_execution, wants_codex
from .settings import Settings


class EngineBadge(Static):
    """Live engine indicator displayed below Textual's clock header."""

    def set_engine(self, label: str, *, busy: bool = False) -> None:
        state = "RUNNING" if busy else "READY"
        self.update(Text(f"[{label}]  {state}", style="bold bright_cyan" if busy else "bold green"))


class TanayOSApp(App[None]):
    """Full-screen conversational terminal for TanayOS routing and execution."""

    TITLE = "TanayOS"
    SUB_TITLE = "Gemini-first coding router"
    CSS = """
    Screen { layout: vertical; background: #0b0d10; }
    Header { background: #141820; color: #e6edf3; }
    #engine { height: 1; padding: 0 2; background: #10141b; }
    #body { height: 1fr; padding: 1 2; }
    #log { height: 1fr; background: #0b0d10; border: round #30363d; padding: 1 2; }
    #prompt { dock: bottom; margin-top: 1; border: tall #58a6ff; background: #11161d; }
    Footer { background: #141820; }
    """
    BINDINGS = [("ctrl+l", "clear_log", "Clear"), ("ctrl+q", "quit", "Quit")]

    def __init__(
        self,
        *,
        path: str = ".",
        force_codex: bool = False,
        initial_prompt: str = "",
        settings: Settings | None = None,
    ) -> None:
        super().__init__()
        self.workspace = str(Path(path).expanduser().resolve())
        self.force_codex = force_codex
        self.initial_prompt = initial_prompt
        self.settings = settings

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield EngineBadge("[ROUTER: GEMINI FLASH]  READY", id="engine")
        with Container(id="body"):
            yield RichLog(id="log", wrap=True, markup=True, highlight=True)
            yield Input(placeholder="Ask TanayOS…  (#codex bypasses routing)", id="prompt")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#prompt", Input).focus()
        self._write_markdown(
            f"**TanayOS ready** in `{self.workspace}`\n\n"
            "Gemini Flash routes by default; Ollama takes over only if Gemini is unavailable."
        )
        if self.initial_prompt:
            self.call_after_refresh(self.submit_prompt, self.initial_prompt)

    def action_clear_log(self) -> None:
        self.query_one("#log", RichLog).clear()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        prompt = event.value.strip()
        if not prompt:
            return
        event.input.clear()
        self.submit_prompt(prompt)

    def submit_prompt(self, prompt: str) -> None:
        self._write_markdown(f"## You\n\n{prompt}")
        self._process_prompt(prompt)

    @work(thread=True, group="executions")
    def _process_prompt(self, prompt: str) -> None:
        try:
            if wants_codex(prompt, flag=self.force_codex):
                decision = ExecutionDecision(
                    "CODEX_PRIORITY", "codex", "explicit --codex flag or #codex directive", "override"
                )
            else:
                decision = asyncio.run(
                    classify_execution(prompt, self.workspace, settings=self.settings)
                )
            label = (
                "CODEX_PRIORITY"
                if decision.target_tier == "CODEX_PRIORITY"
                else f"FREE_STACK: {decision.target_model.upper()}"
            )
            self.call_from_thread(self._set_engine, label, True)
            result = (
                run_codex_priority(prompt, self.workspace)
                if decision.target_tier == "CODEX_PRIORITY"
                else run_free_stack(
                    decision.target_model, prompt, self.workspace, settings=self.settings
                )
            )
            self.call_from_thread(self._show_result, decision, result)
            self.call_from_thread(self._set_engine, label, False)
        except Exception as exc:  # the TUI must survive provider/subprocess failures
            self.call_from_thread(self._write_markdown, f"## Error\n\n`{type(exc).__name__}: {exc}`")
            self.call_from_thread(self._set_engine, "ROUTER: DEGRADED", False)

    def _set_engine(self, label: str, busy: bool) -> None:
        self.query_one("#engine", EngineBadge).set_engine(label, busy=busy)

    def _show_result(self, decision: ExecutionDecision, result: ExecutionResult) -> None:
        status = "completed" if result.ok else "failed"
        body = result.text or result.error or result.stderr or "(no output)"
        self._write_markdown(
            f"## TanayOS\n\n"
            f"`{decision.target_tier}` → `{result.provider}:{result.model}` · {status}\n\n"
            f"{body}"
        )
        if result.stderr and result.stderr.strip() and result.stderr.strip() not in body:
            self._write_markdown(f"```text\n{result.stderr.strip()}\n```")

    def _write_markdown(self, value: str) -> None:
        self.query_one("#log", RichLog).write(Markdown(value))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tanayos", description="Open the TanayOS terminal interface.")
    parser.add_argument("prompt", nargs="*", help="Optional prompt to run after the interface opens")
    parser.add_argument("--path", default=".", help="Workspace path used by executors")
    parser.add_argument("--codex", action="store_true", help="Bypass routing for every prompt in this session")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    TanayOSApp(
        path=args.path,
        force_codex=args.codex,
        initial_prompt=" ".join(args.prompt).strip(),
    ).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
