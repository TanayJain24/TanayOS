"""Per-project "attention" signal: why a project wants the user (Project.attention). Deterministic, derived on read
from ShipState (stage, ready_notice, questions) and the chat (an unclicked suggested_command), minus what the user
dismissed. Changes are pushed live as `project.updated` with data {"project": Project, "reason": "attention"}."""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from tanayos_core.models import Event, ProjectAttention, ProjectConfig, ShipState, now

if TYPE_CHECKING:
    from .state import Orchestrator

log = logging.getLogger("tanayos.attention")

# most urgent first (the UI sorts projects by their first item)
PRIORITY = ["needs_answer", "needs_work", "needs_confirmation", "checks_failed", "deploy_failed", "agent_failed",
            "ready_to_push", "task_done"]
CONFIRM_MAX_AGE = timedelta(hours=48)  # an old "Start Claude on X?" button stops glowing
CONVERSATIONS_SCANNED = 30
MESSAGES_PER_CONVERSATION = 8
_START = re.compile(r"^\s*/start\s+(\S+)")


def _since(st: ShipState) -> datetime:
    done = [s.finished_at for s in st.steps if s.finished_at is not None]
    return max(done) if done else st.updated_at


def ship_attention(st: ShipState, project_name: str) -> list[ProjectAttention]:
    """ShipState -> attention items (without dismissals)."""
    at = _since(st)
    out: list[ProjectAttention] = []
    if st.questions:
        q = st.questions[0] + (f" (+{len(st.questions) - 1} more)" if len(st.questions) > 1 else "")
        out.append(ProjectAttention(kind="needs_answer", message=q, created_at=at))
    needs_work = sum(1 for i in st.report.fixed if i.verdict == "needs_work") if st.report else 0
    if needs_work and not st.sent_back:
        out.append(ProjectAttention(kind="needs_work", created_at=at, url=st.local_url,
                                    message=f"{needs_work} item{'s' if needs_work != 1 else ''} need"
                                            f"{'s' if needs_work == 1 else ''} work"))
    if st.stage == "checks_failed":
        failed = [s.name for s in st.steps if s.status == "failed"]
        out.append(ProjectAttention(kind="checks_failed", created_at=at,
                                    message=f"Checks failed: {', '.join(failed)}" if failed else "Checks failed"))
    elif st.stage == "failed":
        step = next((s for s in reversed(st.steps) if s.status == "failed"), None)
        # first line is the plain-English reason (raw tool output follows); cut at a word boundary
        first = (step.detail if step else "").strip().split("\n", 1)[0]
        detail = " ".join(first.split())
        if len(detail) > 160:
            detail = detail[:160].rsplit(" ", 1)[0] + "…"
        out.append(ProjectAttention(kind="agent_failed", created_at=at,
                                    message=f"{step.name} failed: {detail}" if step and detail else "The last run failed"))
    elif st.stage == "ready_to_push":
        n = st.commits_ahead
        msg = f"{n} commit{'s' if n != 1 else ''} ready to push" if n else "Ready to review"
        out.append(ProjectAttention(kind="ready_to_push", message=msg, created_at=at, url=st.local_url))
    if st.ready_notice:
        summary = (st.report.summary if st.report else "") or f"{project_name}: Claude finished"
        out.append(ProjectAttention(kind="task_done", message=" ".join(summary.split())[:200], created_at=at,
                                    url=st.local_url))
    return out


def _signature(st: ShipState | None, item: ProjectAttention) -> str:
    """What a dismissal is tied to: the same run + stage stays dismissed, a new run/stage glows again."""
    if item.kind == "needs_confirmation":
        return f"msg:{item.command}:{item.created_at.isoformat()}"
    if item.kind == "deploy_failed":  # a new failed deploy glows again after a dismissal
        return f"deploy:{item.command}"
    return f"{st.agent_id if st else ''}:{st.stage if st else ''}:{item.kind}"


class AttentionService:
    def __init__(self, orch: "Orchestrator") -> None:
        self.orch = orch
        self.path = Path(orch.settings.data_dir) / "attention.json"
        self._dismissed: dict[str, dict[str, str]] = {}  # project id -> kind -> signature
        self._published: dict[str, str] = {}  # project id -> json of the attention last pushed
        try:
            raw = json.loads(self.path.read_text())
            if isinstance(raw, dict):
                self._dismissed = {k: dict(v) for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._dismissed, indent=1))
            os.replace(tmp, self.path)
        except OSError as exc:
            log.error("could not persist attention dismissals: %r", exc)

    # ------------------------------------------------------------------ derivation
    def _ship_state(self, cfg: ProjectConfig) -> ShipState | None:
        from .ship import ship_enabled

        return self.orch.ship.state(cfg) if ship_enabled(cfg) else None

    def pending_confirmations(self) -> dict[str, ProjectAttention]:
        """Latest unanswered suggested_command per project: an assistant message with a button and no user
        message after it in its conversation (clicking the button sends one)."""
        out: dict[str, ProjectAttention] = {}
        db = self.orch.db
        try:
            convs = db.list_conversations(limit=CONVERSATIONS_SCANNED)
        except Exception as exc:
            log.error("could not list conversations: %r", exc)
            return out
        cutoff = now() - CONFIRM_MAX_AGE
        for c in convs:
            try:
                msgs = db.chat_history(c["id"], limit=MESSAGES_PER_CONVERSATION)
            except Exception:
                continue
            last_user = max((i for i, m in enumerate(msgs) if m.role == "user"), default=-1)
            for m in msgs[last_user + 1:]:
                if m.role != "assistant" or not m.suggested_command or m.created_at < cutoff:
                    continue
                pid = m.route.project if m.route and m.route.project else None
                sm = _START.match(m.suggested_command)
                if sm:
                    cfg = self.orch.resolve_project(sm.group(1))
                    pid = cfg.id if cfg else pid
                if not pid:
                    continue
                prev = out.get(pid)
                if prev is None or m.created_at > prev.created_at:
                    label = m.suggested_label or "Run the suggested command"
                    out[pid] = ProjectAttention(kind="needs_confirmation", message=f"{label}?", created_at=m.created_at,
                                                conversation_id=m.conversation_id, command=m.suggested_command,
                                                label=m.suggested_label)
        return out

    def for_project(self, cfg: ProjectConfig,
                    confirmations: dict[str, ProjectAttention] | None = None) -> list[ProjectAttention]:
        st = self._ship_state(cfg)
        items = ship_attention(st, cfg.name) if st is not None else []
        if st is not None and items:
            conv = None
            try:
                conv = self.orch.db.origin_conversation(st.agent_id, st.task_id, topic=cfg.id)
            except Exception:
                pass
            for it in items:
                it.conversation_id = conv
        try:  # failed production deploys (deploys integration)
            from .integrations.deploys import project_alerts
            for a in project_alerts(cfg.id):
                items.append(ProjectAttention(kind="deploy_failed", message=a["message"], created_at=a["created_at"],
                                              url=a.get("url"), command=str(a.get("deploy_id") or "")))
        except Exception:
            pass
        confirmations = self.pending_confirmations() if confirmations is None else confirmations
        if cfg.id in confirmations:
            items.append(confirmations[cfg.id])
        dismissed = self._dismissed.get(cfg.id, {})
        items = [it for it in items if dismissed.get(it.kind) != _signature(st, it)]
        return sorted(items, key=lambda it: PRIORITY.index(it.kind))

    def compute_all(self, cfgs: list[ProjectConfig] | None = None) -> dict[str, list[ProjectAttention]]:
        cfgs = self.orch.project_configs() if cfgs is None else cfgs
        confirmations = self.pending_confirmations()
        out: dict[str, list[ProjectAttention]] = {}
        for c in cfgs:
            try:
                out[c.id] = self.for_project(c, confirmations)
            except Exception as exc:
                log.error("attention for %s failed: %r", c.id, exc)
                out[c.id] = []
        return out

    # ------------------------------------------------------------------ actions
    async def clear(self, cfg: ProjectConfig, kind: str | None = None) -> list[ProjectAttention]:
        """Dismiss one kind (or everything) for a project. task_done acks the ship notice, needs_answer clears the
        questions; the rest are hidden until the run/stage (or the suggestion) changes."""
        current = self.for_project(cfg)
        st = self._ship_state(cfg)
        targets = [it for it in current if kind is None or it.kind == kind]
        changed = False
        for it in targets:
            if it.kind == "task_done":
                await self.orch.ship.ack(cfg)
            elif it.kind == "needs_answer":
                await self.orch.ship.clear_questions(cfg)
            else:
                self._dismissed.setdefault(cfg.id, {})[it.kind] = _signature(st, it)
                changed = True
        if changed:
            self._save()
        await self.refresh(cfg.id)
        return self.for_project(cfg)

    async def refresh(self, only: str | None = None) -> None:
        """Recompute attention and publish `project.updated` for every project whose attention changed."""
        try:
            cfgs = self.orch.project_configs()
            if only is not None:
                cfgs = [c for c in cfgs if c.id == only]
            att = self.compute_all(cfgs)
        except Exception as exc:
            log.error("attention refresh failed: %r", exc)
            return
        notifier = getattr(self.orch, "notifier", None)
        if notifier is not None:
            try:
                notifier.observe_all(cfgs, att)  # macOS notification for newly appeared kinds (deduped on disk)
            except Exception as exc:
                log.error("notifications failed: %r", exc)
        for pid, items in att.items():
            sig = json.dumps([it.model_dump(mode="json") for it in items], sort_keys=True)
            if self._published.get(pid, "[]") == sig:
                continue
            self._published[pid] = sig
            try:
                project = await self.orch.get_project(pid)
            except Exception as exc:
                log.error("could not build project %s: %r", pid, exc)
                continue
            if project is None:
                continue
            project.attention = items
            await self.orch.bus.publish(Event(type="project.updated", project_id=pid,
                                              data={"project": project.model_dump(mode="json"), "reason": "attention"}))


__all__ = ["AttentionService", "ship_attention", "PRIORITY"]
