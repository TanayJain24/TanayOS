"""macOS notifications when a project's attention gains something new ("ShipDemo · Claude finished — 3 fixed, 1 not
fixed. Needs your approval to push.").

- Fires on transitions only: every notified item is remembered in data/notified.json under
  "<project>|<group>|<run or message id>", so refreshes and orchestrator restarts never re-notify. On the very first
  start (no notified.json yet) whatever is already pending is recorded silently.
- One notification per project per refresh (the most important new kind; the rest are recorded as seen).
  ready_to_push and task_done share one key ("finished"), so a run notifies once even if they appear separately.
- Ship-derived kinds wait while the ship pipeline is still busy (agent running, checks, starting the server), so a
  run's question + "finished" arrive as one notification once the run settles.
- needs_work is never notified (the user made it). Archived projects are recorded silently, never notified.
- Settings live in data/settings.json {"notifications": {"enabled", "kinds": {...}}} (other keys are preserved).
Delivery: tanayos_core.notify.macos_notify (terminal-notifier with -open/-group, else osascript, sound "Glass")."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tanayos_core import notify as core_notify
from tanayos_core.models import ProjectAttention, ProjectConfig, ShipState, now

from .attention import PRIORITY

if TYPE_CHECKING:
    from .state import Orchestrator

log = logging.getLogger("tanayos.notifications")

# deploy_failed is notified by the deploys integration itself (with author/sha), so not here
KINDS = [k for k in PRIORITY if k != "deploy_failed"]  # needs_answer, needs_work, needs_confirmation, checks_failed, agent_failed, ready_to_push, task_done
NEVER_NOTIFY = {"needs_work", "deploy_failed"}  # user-generated / notified by the deploys integration
BUSY_STAGES = {"queued", "agent_running", "checking", "starting_server", "pushing", "promoting"}
MAX_REMEMBERED = 2000
DEFAULT_WEB_URL = "http://127.0.0.1:4100"

Sender = Callable[..., Any]  # (title, message, *, open_url, group) -> Any


def default_notification_settings() -> dict[str, Any]:
    return {"enabled": True, "kinds": {k: True for k in KINDS}}


class NotificationSettingsStore:
    """data/settings.json -> {"notifications": {...}}; unknown top-level keys are kept on write."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _read_all(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text())
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self) -> dict[str, Any]:
        out = default_notification_settings()
        raw = self._read_all().get("notifications")
        if isinstance(raw, dict):
            if isinstance(raw.get("enabled"), bool):
                out["enabled"] = raw["enabled"]
            kinds = raw.get("kinds")
            if isinstance(kinds, dict):
                for k, v in kinds.items():
                    if k in out["kinds"] and isinstance(v, bool):
                        out["kinds"][k] = v
        return out

    def update(self, enabled: bool | None = None, kinds: dict[str, bool] | None = None) -> dict[str, Any]:
        unknown = sorted(set(kinds or {}) - set(KINDS))
        if unknown:
            raise ValueError(f"unknown notification kind(s): {', '.join(unknown)}")
        cur = self.get()
        if enabled is not None:
            cur["enabled"] = bool(enabled)
        for k, v in (kinds or {}).items():
            cur["kinds"][k] = bool(v)
        data = self._read_all()
        data["notifications"] = cur
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=1))
        os.replace(tmp, self.path)
        return cur


def _short_hash(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()[:10]


def notification_key(project_id: str, item: ProjectAttention, st: ShipState | None) -> str:
    if item.kind == "needs_confirmation":
        created = item.created_at.isoformat() if isinstance(item.created_at, datetime) else str(item.created_at)
        return f"{project_id}|needs_confirmation|{_short_hash(f'{item.command}|{created}')}"
    run = (st.agent_id or st.task_id or "") if st else ""
    group = "finished" if item.kind in ("ready_to_push", "task_done") else item.kind
    key = f"{project_id}|{group}|{run}"
    if item.kind == "needs_answer":
        key += f"|{_short_hash(item.message)}"
    return key


def _finished_counts(st: ShipState | None) -> str:
    rep = st.report if st else None
    if rep is None:
        return "Claude finished"
    parts = []
    if rep.fixed:
        parts.append(f"{len(rep.fixed)} fixed")
    if rep.not_fixed:
        parts.append(f"{len(rep.not_fixed)} not fixed")
    return "Claude finished — " + ", ".join(parts) if parts else "Claude finished"


def notification_message(item: ProjectAttention, st: ShipState | None) -> str:
    k = item.kind
    if k == "ready_to_push":
        return f"{_finished_counts(st)}. Needs your approval to push."
    if k == "task_done":
        if st is not None and st.can_push:
            return f"{_finished_counts(st)}. Needs your approval to push."
        return f"{_finished_counts(st)}. Ready for your review."
    if k == "needs_answer":
        q = " ".join((item.message or "").split())
        return f"Claude has a question for you: {q[:180]}" if q else "Claude has a question for you."
    if k == "checks_failed":
        return "Checks failed — review before pushing."
    if k == "agent_failed":
        return "The Claude run failed."
    if k == "needs_confirmation":
        return "Waiting for you to confirm a start."
    return item.message or "Needs your attention."


class ProjectNotifier:
    def __init__(self, orch: "Orchestrator", sender: Sender | None = None) -> None:
        self.orch = orch
        data = Path(orch.settings.data_dir)
        self.path = data / "notified.json"
        self.settings = NotificationSettingsStore(data / "settings.json")
        self.sender: Sender = sender or self._deliver
        self.web_url = (orch.settings.get("TANAYOS_WEB_URL") or DEFAULT_WEB_URL).rstrip("/")
        self._sent: dict[str, str] = {}
        self.fresh = not self.path.exists()  # first start: record what's pending without notifying
        try:
            raw = json.loads(self.path.read_text())
            if isinstance(raw, dict):
                self._sent = {str(k): str(v) for k, v in raw.items()}
        except (OSError, ValueError):
            pass

    # ------------------------------------------------------------------ persistence
    def _save(self) -> None:
        if len(self._sent) > MAX_REMEMBERED:
            keep = sorted(self._sent.items(), key=lambda kv: kv[1])[-MAX_REMEMBERED:]
            self._sent = dict(keep)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._sent, indent=1, sort_keys=True))
            os.replace(tmp, self.path)
        except OSError as exc:
            log.error("could not persist notified.json: %r", exc)

    def already_notified(self, key: str) -> bool:
        return key in self._sent

    # ------------------------------------------------------------------ delivery
    @staticmethod
    def _deliver(title: str, message: str, *, open_url: str | None = None, group: str | None = None) -> bool:
        return core_notify.macos_notify(title, message, open_url=open_url, group=group)

    def project_url(self, project_id: str) -> str:
        return f"{self.web_url}/projects/{project_id}"

    def _send(self, title: str, message: str, project_id: str | None) -> bool:
        try:
            res = self.sender(title, message, open_url=self.project_url(project_id) if project_id else self.web_url,
                              group=f"tanayos-{project_id}" if project_id else "tanayos")
            return res is not False
        except Exception as exc:
            log.warning("notification failed: %r", exc)
            return False

    def send_test(self) -> dict[str, Any]:
        sent = self._send("TanayOS · Test", "Claude finished — 3 fixed, 1 not fixed. Needs your approval to push.", None)
        method = None
        if not core_notify.notifications_disabled():
            method = "terminal-notifier" if core_notify.find_terminal_notifier() else "osascript"
        return {"sent": sent, "method": method}

    # ------------------------------------------------------------------ observation
    def _ship_state(self, cfg: ProjectConfig) -> ShipState | None:
        try:
            from .ship import ship_enabled

            return self.orch.ship.state(cfg) if ship_enabled(cfg) else None
        except Exception:
            return None

    def _archived(self, project_id: str) -> bool:
        try:
            row = self.orch.db.project_row(project_id)
            return bool(row) and str(row["status"]).upper() == "ARCHIVED"
        except Exception:
            return False

    def observe(self, cfg: ProjectConfig, items: list[ProjectAttention], *, silent: bool = False) -> str | None:
        """Record this project's current attention; notify about the most important new item. Returns the message
        sent (None when nothing was sent)."""
        st = self._ship_state(cfg)
        busy = st is not None and st.stage in BUSY_STAGES
        new: list[tuple[str, ProjectAttention]] = []
        for it in items:
            if busy and it.kind != "needs_confirmation":
                continue  # wait for the run to settle so its question + result arrive as one notification
            key = notification_key(cfg.id, it, st)
            if key not in self._sent and key not in (k for k, _ in new):
                new.append((key, it))
        if not new:
            return None
        stamp = now().isoformat()
        for key, _ in new:
            self._sent[key] = stamp
        self._save()
        if silent or self._archived(cfg.id):
            return None
        prefs = self.settings.get()
        if not prefs["enabled"]:
            return None
        candidates = [it for _, it in new if it.kind not in NEVER_NOTIFY and prefs["kinds"].get(it.kind, True)]
        if not candidates:
            return None
        top = min(candidates, key=lambda it: PRIORITY.index(it.kind))
        message = notification_message(top, st)
        self._send(f"TanayOS · {cfg.name}", message, cfg.id)
        log.info("notified %s: %s", cfg.id, message)
        return message

    def observe_all(self, cfgs: list[ProjectConfig], attention: dict[str, list[ProjectAttention]],
                    *, silent: bool = False) -> None:
        by_id = {c.id: c for c in cfgs}
        for pid, items in attention.items():
            cfg = by_id.get(pid)
            if cfg is None:
                continue
            try:
                self.observe(cfg, items, silent=silent)
            except Exception as exc:
                log.error("notification check for %s failed: %r", pid, exc)

    def startup_check(self) -> None:
        """On start: notify what became pending while the orchestrator was down (deduped against notified.json).
        The very first start (no notified.json yet) records everything pending silently, so nothing old pops up."""
        silent, self.fresh = self.fresh, False
        try:
            cfgs = self.orch.project_configs()
            self.observe_all(cfgs, self.orch.attention.compute_all(cfgs), silent=silent)
            if silent:
                self._save()
        except Exception as exc:
            log.error("notification startup check failed: %r", exc)

__all__ = ["ProjectNotifier", "NotificationSettingsStore", "notification_key", "notification_message", "KINDS",
           "default_notification_settings"]
