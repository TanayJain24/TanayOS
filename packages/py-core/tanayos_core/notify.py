"""Shared macOS notification helper (stdlib only), used by the orchestrator (project attention) and the agent
manager (Claude usage alerts).

Delivery prefers `terminal-notifier` (click opens `open_url`, `group` replaces the previous notification of the same
group) and falls back to `osascript -e 'display notification …'`. It runs in a daemon thread with a timeout and never
raises. Disabled off macOS and when TANAYOS_NOTIFY=0 (tests set that)."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading

log = logging.getLogger("tanayos.notify")

DEFAULT_SOUND = "Glass"
TIMEOUT_S = 10.0


def notifications_disabled() -> bool:
    return sys.platform != "darwin" or os.environ.get("TANAYOS_NOTIFY", "1") == "0"


_TN_PATHS = ("/opt/homebrew/bin/terminal-notifier", "/usr/local/bin/terminal-notifier")


def find_terminal_notifier() -> str | None:
    """PATH first, then Homebrew's dirs (a LaunchAgent's PATH usually lacks them)."""
    found = shutil.which("terminal-notifier")
    if found:
        return found
    return next((p for p in _TN_PATHS if os.access(p, os.X_OK)), None)


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def build_command(title: str, message: str, *, subtitle: str | None = None, open_url: str | None = None,
                  group: str | None = None, sound: str | None = DEFAULT_SOUND,
                  terminal_notifier: str | None = None) -> list[str]:
    """The argv that would post this notification (terminal-notifier when its path is given, else osascript)."""
    if terminal_notifier:
        cmd = [terminal_notifier, "-title", title, "-message", message]
        if subtitle:
            cmd += ["-subtitle", subtitle]
        if open_url:
            cmd += ["-open", open_url]
        if group:
            cmd += ["-group", group]
        if sound:
            cmd += ["-sound", sound]
        return cmd
    script = f'display notification "{_esc(message)}" with title "{_esc(title)}"'
    if subtitle:
        script += f' subtitle "{_esc(subtitle)}"'
    if sound:
        script += f' sound name "{_esc(sound)}"'
    return ["osascript", "-e", script]


def _run(cmd: list[str], timeout: float) -> None:
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("notification failed (%s): %r", cmd[0], exc)
    except Exception as exc:  # never let a notification take anything down
        log.warning("notification failed: %r", exc)


def macos_notify(title: str, message: str, *, subtitle: str | None = None, open_url: str | None = None,
                 group: str | None = None, sound: str | None = DEFAULT_SOUND, timeout: float = TIMEOUT_S,
                 wait: bool = False) -> bool:
    """Post a macOS notification in a background thread. Returns False when notifications are disabled."""
    if notifications_disabled():
        return False
    try:
        cmd = build_command(title, message, subtitle=subtitle, open_url=open_url, group=group, sound=sound,
                            terminal_notifier=find_terminal_notifier())
        t = threading.Thread(target=_run, args=(cmd, timeout), name="tanayos-notify", daemon=True)
        t.start()
        if wait:
            t.join(timeout + 1)
        return True
    except Exception as exc:
        log.warning("could not start notification: %r", exc)
        return False


__all__ = ["macos_notify", "build_command", "find_terminal_notifier", "notifications_disabled", "DEFAULT_SOUND"]
