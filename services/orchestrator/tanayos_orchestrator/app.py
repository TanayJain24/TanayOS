"""FastAPI app: REST under /api + WebSocket /ws. See docs/CONTRACTS.md."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import Body, FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from tanayos_core.models import (
    Agent,
    ChatMessage,
    ChatRequest,
    ClaudeUsageSnapshot,
    Event,
    ModelInfo,
    Project,
    ProjectConfig,
    ProjectStatus,
    Task,
    Topic,
    UsageRecord,
)

from . import fallbacks
from .app_helpers import (
    merged_models,
    normalize_origin,
    origin_str,
    resolve_launch,
    review_match_project,
    review_origins_list,
    usage_summary,
)
from . import integrations
from .chat import ChatService, resolve_chat, topic_exists
from .db import CUSTOM_TOPIC_PREFIX, GENERAL_TOPIC, canonical_chat_id
from .settings import load_settings
from .ship import ShipError, ship_enabled
from .state import Orchestrator

log = logging.getLogger("tanayos.orchestrator")

CORS_ORIGINS = ["http://127.0.0.1:4100", "http://localhost:4100"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    orch = Orchestrator(settings)
    await orch.startup()
    app.state.orch = orch
    app.state.chat = ChatService(orch)
    integration_tasks = [] if settings.force_fallbacks else integrations.start_all(orch)
    log.info("TanayOS orchestrator ready (db=%s) components=%s", settings.db_path, orch.components)
    try:
        yield
    finally:
        for t in integration_tasks:
            t.cancel()
        await orch.shutdown()


app = FastAPI(title="TanayOS Orchestrator", version="0.1.0", lifespan=lifespan)
for _router in integrations.routers():  # Google, Todoist, school, deploys, briefing, memory, doctor, classes
    app.include_router(_router)
app.add_middleware(
    CORSMiddleware, allow_origins=CORS_ORIGINS,
    allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)


@app.exception_handler(fallbacks.AgentManagerUnavailable)
async def _agents_unavailable(_: Request, exc: fallbacks.AgentManagerUnavailable):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(KeyError)
async def _key_error(_: Request, exc: KeyError):
    return JSONResponse(status_code=404, content={"detail": str(exc.args[0] if exc.args else exc)})


@app.exception_handler(FileNotFoundError)
async def _fnf(_: Request, exc: FileNotFoundError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(ShipError)
async def _ship_error(_: Request, exc: ShipError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.exception_handler(Exception)
async def _other(_: Request, exc: Exception):
    # agent-manager domain errors (AgentError, AgentConflictError, ...) are user-facing conflicts, not 500s
    if type(exc).__module__.startswith("tanayos_agents"):
        return JSONResponse(status_code=409, content={"detail": str(exc)})
    log.exception("unhandled error", exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": f"internal error: {exc!r}"})


def O(request: Request) -> Orchestrator:  # noqa: N802
    return request.app.state.orch


# ------------------------------------------------------------------ health

async def _ollama_up(host: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=1.0) as c:
            r = await c.get(host.rstrip("/") + "/api/tags")
            return r.status_code == 200
    except Exception:
        return False


@app.get("/api/health")
async def health(request: Request) -> dict[str, Any]:
    orch = O(request)
    s = orch.settings
    return {
        "ok": True,
        "ollama": await _ollama_up(s.ollama_host),
        "gemini": bool(s.gemini_api_key),
        "claude_enabled": s.claude_enabled,
        "claude_cli": s.claude_enabled and shutil.which(s.claude_bin) is not None,
        "components": orch.components,  # which real components loaded: module name or "fallback"
        "component_details": orch.component_details,
        "db": str(s.db_path),
        "project_load_errors": orch.project_load_errors,
    }


# ------------------------------------------------------------------ projects

class ProjectPatch(BaseModel):
    status: ProjectStatus | None = None
    description: str | None = None


@app.get("/api/projects", response_model=list[Project])
async def list_projects(request: Request):
    return await O(request).build_projects()


@app.get("/api/projects/{project_id}")
async def get_project(project_id: str, request: Request, activity_limit: int = 50) -> dict[str, Any]:
    orch = O(request)
    p = await orch.get_project(project_id)
    if p is None:
        raise HTTPException(404, f"project {project_id!r} not found")
    return {
        "project": p.model_dump(mode="json"),
        "agents": [a.model_dump(mode="json") for a in orch.list_agents(project_id=project_id)],
        "tasks": [t.model_dump(mode="json") for t in orch.db.list_tasks(project_id=project_id)],
        "activity": [e.model_dump(mode="json") for e in orch.db.list_events(limit=activity_limit, project_id=project_id)],
        "ship": await _ship_state_or_none(orch, project_id),
        "ship_config": cfg.ship.model_dump(mode="json") if (cfg := orch.project_config(project_id)) else None,
    }


async def _ship_state_or_none(orch: Orchestrator, project_id: str) -> dict[str, Any] | None:
    cfg = orch.project_config(project_id)
    if cfg is None or not ship_enabled(cfg):
        return None
    return (await orch.ship.refresh(cfg)).model_dump(mode="json")


@app.post("/api/projects", response_model=Project)
async def create_project(cfg: ProjectConfig, request: Request):
    orch = O(request)
    if orch.db.project_row(cfg.id) is not None or (orch.settings.projects_dir / f"{cfg.id}.yaml").exists():
        raise HTTPException(409, f"project {cfg.id!r} already exists")
    orch.write_project_yaml(cfg)
    orch.db.upsert_project_config(cfg)
    project = await orch.get_project(cfg.id)
    await orch.bus.publish(Event(type="project.created", project_id=cfg.id, data=project.model_dump(mode="json")))
    return project


@app.patch("/api/projects/{project_id}", response_model=Project)
async def patch_project(project_id: str, patch: ProjectPatch, request: Request):
    orch = O(request)
    if orch.db.project_row(project_id) is None:
        raise HTTPException(404, f"project {project_id!r} not found")
    orch.db.update_project(
        project_id, status=patch.status.value if patch.status else None, description=patch.description,
    )
    project = await orch.get_project(project_id)
    await orch.bus.publish(Event(type="project.updated", project_id=project_id, data=project.model_dump(mode="json")))
    return project


# ------------------------------------------------------------------ tasks

@app.get("/api/tasks", response_model=list[Task])
async def list_tasks(request: Request, project_id: str | None = None, status: str | None = None, limit: int = 500):
    return O(request).db.list_tasks(project_id=project_id, status=status, limit=limit)


@app.post("/api/tasks", response_model=Task)
async def create_task(request: Request, body: dict[str, Any] = Body(...)):
    orch = O(request)
    try:
        task = Task.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False))
    if orch.db.get_task(task.id):
        raise HTTPException(409, f"task {task.id!r} already exists")
    return await orch.create_task(task)


@app.get("/api/tasks/{task_id}", response_model=Task)
async def get_task(task_id: str, request: Request):
    t = O(request).db.get_task(task_id)
    if t is None:
        raise HTTPException(404, f"task {task_id!r} not found")
    return t


@app.patch("/api/tasks/{task_id}", response_model=Task)
async def patch_task(task_id: str, request: Request, body: dict[str, Any] = Body(...)):
    orch = O(request)
    task = orch.db.get_task(task_id)
    if task is None:
        raise HTTPException(404, f"task {task_id!r} not found")
    body.pop("id", None)
    try:
        return await orch.update_task(task, body)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False))


# ------------------------------------------------------------------ agents

class StartAgent(BaseModel):
    project_id: str
    prompt: str
    task_id: str | None = None
    use_worktree: bool = True


class AgentInput(BaseModel):
    text: str


@app.get("/api/agents", response_model=list[Agent])
async def list_agents(request: Request, project_id: str | None = None, active: int = 0):
    return O(request).list_agents(project_id=project_id, active=bool(active))


@app.post("/api/agents", response_model=Agent)
async def start_agent(body: StartAgent, request: Request):
    orch = O(request)
    cfg = orch.project_config(body.project_id)
    if cfg is None:
        raise HTTPException(404, f"project {body.project_id!r} not found")
    if body.task_id and orch.db.get_task(body.task_id) is None:
        raise HTTPException(404, f"task {body.task_id!r} not found")
    if not cfg.ship.use_worktree:
        # In-place project (e.g. Pantheon on staging): one session per folder, queue, pre-flight, checks.
        res = await orch.ship.submit(cfg, body.prompt, task_id=body.task_id)
        if res.status == "started" and res.agent is not None:
            return res.agent
        if res.status == "queued":
            return JSONResponse(status_code=202, content={
                "queued": True, "position": res.position, "task_id": body.task_id,
                "ship": res.state.model_dump(mode="json"),
            })
        raise HTTPException(503 if res.unavailable else 409, res.error or "could not start the agent")
    return await orch.start_agent(cfg, body.prompt, task_id=body.task_id, use_worktree=body.use_worktree)


def _known_agent(orch: Orchestrator, agent_id: str) -> None:
    if orch.get_agent(agent_id) is None:
        raise HTTPException(404, f"agent {agent_id!r} not found")


@app.get("/api/agents/{agent_id}", response_model=Agent)
async def get_agent(agent_id: str, request: Request):
    a = O(request).get_agent(agent_id)
    if a is None:
        raise HTTPException(404, f"agent {agent_id!r} not found")
    return a


@app.post("/api/agents/{agent_id}/stop", response_model=Agent)
async def stop_agent(agent_id: str, request: Request):
    orch = O(request)
    _known_agent(orch, agent_id)
    agent = await orch.agent_manager.stop(agent_id)
    orch.record_agent(agent)
    return agent


@app.post("/api/agents/{agent_id}/restart", response_model=Agent)
async def restart_agent(agent_id: str, request: Request):
    orch = O(request)
    _known_agent(orch, agent_id)
    agent = await orch.agent_manager.restart(agent_id)
    orch.record_agent(agent)
    return agent


@app.post("/api/agents/{agent_id}/input")
async def agent_input(agent_id: str, body: AgentInput, request: Request) -> dict[str, bool]:
    orch = O(request)
    _known_agent(orch, agent_id)
    await orch.agent_manager.send_input(agent_id, body.text)
    return {"ok": True}


@app.get("/api/agents/{agent_id}/output")
async def agent_output(agent_id: str, request: Request, since: int = Query(0, ge=0)) -> dict[str, Any]:
    orch = O(request)
    page = getattr(orch.agent_manager, "output_page", None)
    if page is not None:  # real manager: ring buffer with absolute sequence numbers
        chunks, nxt = page(agent_id, since)
        chunks = list(chunks)
    else:
        chunks = list(orch.agent_manager.output(agent_id, since))
        nxt = since + len(chunks)
    if not chunks and orch.get_agent(agent_id) is None:
        raise HTTPException(404, f"agent {agent_id!r} not found")
    return {"chunks": chunks, "next": max(nxt, since)}


@app.get("/api/agents/{agent_id}/diff")
async def agent_diff(agent_id: str, request: Request) -> dict[str, str]:
    orch = O(request)
    _known_agent(orch, agent_id)
    return {"diff": await orch.agent_manager.diff(agent_id)}


# ------------------------------------------------------------------ ship workflow (see CONTRACTS.md)

class ShipPushBody(BaseModel):
    confirm: bool = False


class ShipPromoteBody(BaseModel):
    confirm: bool = False
    verified_staging: bool = False


def _cfg_or_404(orch: Orchestrator, project_id: str) -> ProjectConfig:
    cfg = orch.project_config(project_id)
    if cfg is None:
        raise HTTPException(404, f"project {project_id!r} not found")
    return cfg


@app.get("/api/projects/{project_id}/ship")
async def ship_state(project_id: str, request: Request) -> dict[str, Any]:
    orch = O(request)
    return (await orch.ship.refresh(_cfg_or_404(orch, project_id))).model_dump(mode="json")


@app.post("/api/projects/{project_id}/ship/checks")
async def ship_checks(project_id: str, request: Request) -> dict[str, Any]:
    orch = O(request)
    return (await orch.ship.rerun_checks(_cfg_or_404(orch, project_id))).model_dump(mode="json")


@app.post("/api/projects/{project_id}/ship/push")
async def ship_push(project_id: str, request: Request, body: ShipPushBody | None = None) -> dict[str, Any]:
    orch = O(request)
    cfg = _cfg_or_404(orch, project_id)
    st = await orch.ship.push(cfg, confirm=bool(body and body.confirm))
    return st.model_dump(mode="json")


@app.post("/api/projects/{project_id}/ship/promote")
async def ship_promote(project_id: str, request: Request, body: ShipPromoteBody | None = None) -> dict[str, Any]:
    orch = O(request)
    cfg = _cfg_or_404(orch, project_id)
    st = await orch.ship.promote(cfg, confirm=bool(body and body.confirm),
                                 verified_staging=bool(body and body.verified_staging))
    return st.model_dump(mode="json")


class ReportCheckBody(BaseModel):
    section: Literal["fixed", "not_fixed"]
    index: int
    checked: bool = True


@app.post("/api/projects/{project_id}/ship/ack")
async def ship_ack(project_id: str, request: Request) -> dict[str, Any]:
    """Clear `ready_notice` (the user clicked "Open localhost" or dismissed the notice)."""
    orch = O(request)
    return (await orch.ship.ack(_cfg_or_404(orch, project_id))).model_dump(mode="json")


class AttentionClearBody(BaseModel):
    kind: Literal["ready_to_push", "task_done", "checks_failed", "needs_answer", "needs_work", "needs_confirmation",
                  "agent_failed"] | None = None


@app.get("/api/projects/{project_id}/attention")
async def project_attention(project_id: str, request: Request) -> list[dict[str, Any]]:
    orch = O(request)
    return [a.model_dump(mode="json") for a in orch.attention.for_project(_cfg_or_404(orch, project_id))]


@app.post("/api/projects/{project_id}/attention/clear")
async def project_attention_clear(project_id: str, request: Request,
                                  body: AttentionClearBody | None = None) -> dict[str, Any]:
    """Dismiss one attention kind (or all): task_done acks the ship notice, needs_answer clears the questions,
    others stay hidden until the run/stage or suggestion changes. Returns the Project (with `attention`)."""
    orch = O(request)
    cfg = _cfg_or_404(orch, project_id)
    await orch.attention.clear(cfg, body.kind if body else None)
    project = await orch.get_project(project_id)
    if project is None:
        raise HTTPException(404, f"project {project_id!r} not found")
    return project.model_dump(mode="json")


@app.post("/api/projects/{project_id}/ship/report/check")
async def ship_report_check(project_id: str, body: ReportCheckBody, request: Request) -> dict[str, Any]:
    """Tick/untick a report item while verifying (persisted; publishes ship.updated)."""
    orch = O(request)
    st = await orch.ship.check_report_item(_cfg_or_404(orch, project_id), body.section, body.index, body.checked)
    return st.model_dump(mode="json")


class ReportVerdictBody(BaseModel):
    section: Literal["fixed", "not_fixed"]
    index: int
    verdict: Literal["unchecked", "fixed", "needs_work"]
    note: str | None = None  # omitted = keep the current note


@app.post("/api/projects/{project_id}/ship/report/verdict")
async def ship_report_verdict(project_id: str, body: ReportVerdictBody, request: Request) -> dict[str, Any]:
    """The user's verdict (+ note) on one report item from the side panel (persisted; publishes ship.updated)."""
    orch = O(request)
    st = await orch.ship.set_verdict(_cfg_or_404(orch, project_id), body.section, body.index, body.verdict,
                                     body.note)
    return st.model_dump(mode="json")


class SendBackBody(BaseModel):
    note: str | None = None


@app.post("/api/projects/{project_id}/ship/send-back")
async def ship_send_back(project_id: str, request: Request, body: SendBackBody | None = None) -> dict[str, Any]:
    """Start (or queue) a follow-up Claude run for every needs_work item ->
    {status: "started"|"queued", agent_id?, position?, items}."""
    orch = O(request)
    return await orch.ship.send_back(_cfg_or_404(orch, project_id), body.note if body else None)


@app.get("/api/review/origins")
async def review_origins(request: Request) -> dict[str, Any]:
    """Normalized origins TanayOS can review (ship links, local_url, staging_url, review_origins; localhost ==
    127.0.0.1) -> {origins: [{origin, project_id}]}. The extension matches tabs locally against this list."""
    return {"origins": review_origins_list(O(request))}


@app.get("/api/review/match")
async def review_match(request: Request, origin: str | None = Query(None, min_length=1),
                       url: str | None = Query(None, min_length=1)) -> dict[str, Any]:
    """Which project is this browser tab? `origin` (preferred) or `url` — only scheme://host:port is ever used.
    Matches against ship links, local_url, staging_url and review_origins; a project whose ship has a report wins.
    -> {project_id, project_name, ship}."""
    if not origin and not url:
        raise HTTPException(422, "pass ?origin=<scheme://host[:port]>")
    orch = O(request)
    o = normalize_origin(origin or url)
    cfg = review_match_project(orch, origin_str(o)) if o else None
    if cfg is None:
        raise HTTPException(404, f"no project matches {origin_str(o) if o else 'that origin'}")
    st = await orch.ship.refresh(cfg) if ship_enabled(cfg) else orch.ship.state(cfg)
    return {"project_id": cfg.id, "project_name": cfg.name, "ship": st.model_dump(mode="json")}


@app.get("/api/projects/{project_id}/dev-server")
async def dev_server_status(project_id: str, request: Request) -> dict[str, Any]:
    """Process status: {running, url, pid, managed, listening, state: running|starting|stopped|crashed, started_at,
    uptime_s, log, log_tail?, crashed?}."""
    orch = O(request)
    return await asyncio.to_thread(orch.devservers.status, _cfg_or_404(orch, project_id))


class DevServerStartBody(BaseModel):
    open: bool = False  # open the browser once it's ready (only on an explicit request)


@app.post("/api/projects/{project_id}/dev-server/start")
async def dev_server_start(project_id: str, request: Request, body: DevServerStartBody | None = None) -> dict[str, Any]:
    orch = O(request)
    cfg = _cfg_or_404(orch, project_id)
    try:
        info = await orch.devservers.start(cfg)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc))
    await orch.devservers.ensure(cfg)  # background readiness probe (+ warm-up)

    if body is not None and body.open:
        async def open_when_ready() -> None:
            ok, _ = await orch.devservers.wait_ready(cfg, orch.ship.server_timeout_s)
            if ok and info.get("url"):
                orch.devservers.open_url(info["url"])

        orch.ship._spawn(open_when_ready())
    return info


@app.post("/api/projects/{project_id}/dev-server/stop")
async def dev_server_stop(project_id: str, request: Request) -> dict[str, Any]:
    orch = O(request)
    return await orch.devservers.stop(_cfg_or_404(orch, project_id))


@app.post("/api/projects/{project_id}/dev-server/restart")
async def dev_server_restart(project_id: str, request: Request) -> dict[str, Any]:
    """Stop (TanayOS-managed only) + start + readiness probe. 409 for a server started outside TanayOS."""
    orch = O(request)
    cfg = _cfg_or_404(orch, project_id)
    try:
        await orch.devservers.restart(cfg)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(409, str(exc))
    return await asyncio.to_thread(orch.devservers.status, cfg)


class DevServerEnsureBody(BaseModel):
    path: str | None = None  # "/calendar?x=1" — kept when opening the site
    url: str | None = None  # a full URL; must be the project's local or staging/review origin


def _launch_view(orch: Orchestrator, cfg: ProjectConfig, path: str | None, url: str | None) -> tuple[str, str | None]:
    """-> ("local", path) or ("remote", url). Raises 400 for anything that isn't this project's own site."""
    try:
        kind, value = resolve_launch(cfg, path, url)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return kind, value


async def _ensure_or_status(request: Request, project_id: str, path: str | None, url: str | None,
                            start: bool) -> dict[str, Any]:
    orch = O(request)
    cfg = _cfg_or_404(orch, project_id)
    kind, value = _launch_view(orch, cfg, path, url)
    if kind == "remote":  # staging etc.: nothing to start locally
        return {"project_id": cfg.id, "state": "ready", "url": value, "path": None, "remote": True,
                "detail": "remote site"}
    try:
        return await (orch.devservers.ensure(cfg, value) if start else orch.devservers.probe_status(cfg, value))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/projects/{project_id}/dev-server/ensure")
async def dev_server_ensure(project_id: str, request: Request, body: DevServerEnsureBody | None = None) -> dict[str, Any]:
    """Make the project's site come up: starts the dev server if it's down and returns at once
    {state: "ready"|"starting"|"failed", url, path, detail, elapsed_s, log_tail?}. A background probe waits for
    the target URL to answer < 500 (publishing `devserver.status`). Used by the web app's /launch page."""
    b = body or DevServerEnsureBody()
    return await _ensure_or_status(request, project_id, b.path, b.url, start=True)


@app.get("/api/projects/{project_id}/dev-server/status")
async def dev_server_probe_status(project_id: str, request: Request, path: str | None = None,
                                  url: str | None = None) -> dict[str, Any]:
    """Same shape as /ensure but never starts anything ("stopped" when the server is down)."""
    return await _ensure_or_status(request, project_id, path, url, start=False)


# ------------------------------------------------------------------ chat

@app.post("/api/chat", response_model=ChatMessage)
async def chat(req: ChatRequest, request: Request):
    if not req.message.strip() and not req.attachments:
        raise HTTPException(422, "empty message")
    return await request.app.state.chat.handle(req)


@app.get("/api/chat/history")
async def chat_history(request: Request, response: Response, conversation_id: str = "default",
                       limit: int | None = Query(None, ge=1, le=1000), before: str | None = None,
                       paged: bool = False):
    """Messages of a chat, oldest first. Without `before`/`paged`: a plain `ChatMessage[]` (newest `limit`, default
    100; headers `X-Has-More`, `X-Conversation-Id`). With `before=<message id | ISO ts>` or `paged=1`:
    `{conversation_id, messages, has_more}` — the page (default 50) before that point / the newest page.
    Old (merged) conversation ids resolve to their topic's canonical chat."""
    orch = O(request)
    cid = resolve_chat(orch, conversation_id) or conversation_id
    page_mode = paged or before is not None
    try:
        msgs, has_more = orch.db.chat_page(cid, limit or (50 if page_mode else 100), before or None)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if page_mode:
        return {"conversation_id": cid, "messages": [m.model_dump(mode="json") for m in msgs], "has_more": has_more}
    response.headers["X-Has-More"] = "1" if has_more else "0"
    response.headers["X-Conversation-Id"] = cid
    return [m.model_dump(mode="json") for m in msgs]


class ChatMoveBody(BaseModel):
    message_ids: list[str]
    to_conversation_id: str


@app.post("/api/chat/move")
async def chat_move(body: ChatMoveBody, request: Request) -> dict[str, Any]:
    """Re-file messages into another chat (Undo of an auto-move = move them back; "Keep here" needs no call).
    An auto-created (legacy) chat left empty by the move is removed (listed in `removed_conversation_ids`);
    canonical topic chats never are. Old ids resolve to their canonical chat."""
    orch = O(request)
    if not body.message_ids:
        raise HTTPException(422, "message_ids must not be empty")
    dest = resolve_chat(orch, body.to_conversation_id)
    if dest is None or orch.db.get_conversation(dest) is None:
        raise HTTPException(404, f"conversation {body.to_conversation_id!r} not found")
    moved, removed = orch.db.move_messages(body.message_ids, dest)
    return {"moved": moved, "removed_conversation_ids": removed, "to_conversation_id": dest}


# ------------------------------------------------------------------ topics

def _check_topic(orch: Orchestrator, topic: str | None) -> str:
    t = (topic or "").strip() or GENERAL_TOPIC
    if not topic_exists(orch, t):
        raise HTTPException(422, f"unknown topic {t!r}")
    return t


def _topics(orch: Orchestrator) -> list[Topic]:
    db = orch.db
    out_ids: list[tuple[str, str, str, str | None, Any]] = [(GENERAL_TOPIC, "General", "general", None, None)]
    for cfg in orch.project_configs():
        row = db.project_row(cfg.id)
        out_ids.append((cfg.id, cfg.name, "project", cfg.color, row["created_at"] if row else None))
    for r in db.custom_topics():
        out_ids.append((r["id"], r["title"], "custom", r["color"], r["created_at"]))
    for tid, title, *_ in out_ids:  # every topic has its one chat
        db.ensure_topic_chat(tid, title)
    stats = db.topic_stats()

    def mk(tid: str, title: str, kind: str, color: str | None = None, created_at: Any = None) -> Topic:
        st = stats.pop(tid, None) or {}
        return Topic(id=tid, title=title, kind=kind, color=color, created_at=created_at,  # type: ignore[arg-type]
                     conversation_id=canonical_chat_id(tid), conversation_count=st.get("conversation_count", 0),
                     message_count=st.get("message_count", 0), updated_at=st.get("updated_at"),
                     last_message_at=st.get("last_message_at"))

    out = [mk(*t) for t in out_ids]
    for tid in list(stats):  # chats filed under a project that no longer exists: keep them visible
        out.append(mk(tid, db.topic_title(tid), "project"))
    return out


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "topic"


class TopicBody(BaseModel):
    title: str
    color: str | None = None


def _custom_or_error(orch: Orchestrator, topic_id: str) -> None:
    if orch.db.custom_topic(topic_id) is not None:
        return
    if topic_exists(orch, topic_id):
        raise HTTPException(400, f"{topic_id!r} is a built-in topic; only custom topics can be changed")
    raise HTTPException(404, f"topic {topic_id!r} not found")


@app.get("/api/topics", response_model=list[Topic])
async def topics_list(request: Request):
    """General, every project, then custom topics; each with its one chat (`conversation_id` = chat-<id>),
    message_count, updated_at and last_message_at (newest message, for unread dots)."""
    return _topics(O(request))


@app.post("/api/topics", response_model=Topic)
async def topics_create(body: TopicBody, request: Request):
    """Create a custom topic and its single chat."""
    orch = O(request)
    title = body.title.strip()[:80]
    if not title:
        raise HTTPException(422, "title must not be empty")
    base = CUSTOM_TOPIC_PREFIX + _slug(title)
    tid, i = base, 2
    while topic_exists(orch, tid) or orch.db.get_conversation(canonical_chat_id(tid)) is not None:
        tid, i = f"{base}-{i}", i + 1
    orch.db.create_topic(tid, title, body.color)
    orch.db.ensure_topic_chat(tid, title)
    return next(t for t in _topics(orch) if t.id == tid)


@app.patch("/api/topics/{topic_id}", response_model=Topic)
async def topics_patch(topic_id: str, body: TopicBody, request: Request):
    orch = O(request)
    _custom_or_error(orch, topic_id)
    title = body.title.strip()[:80]
    if not title:
        raise HTTPException(422, "title must not be empty")
    orch.db.rename_topic(topic_id, title)  # the topic's chat is renamed with it
    return next(t for t in _topics(orch) if t.id == topic_id)


@app.delete("/api/topics/{topic_id}")
async def topics_delete(topic_id: str, request: Request) -> dict[str, Any]:
    """Delete a custom topic AND its chat + messages (the UI confirms first)."""
    orch = O(request)
    _custom_or_error(orch, topic_id)
    n = orch.db.delete_topic(topic_id)
    return {"deleted": topic_id, "deleted_conversation_id": canonical_chat_id(topic_id),
            "deleted_messages": n["messages"], "moved_to_general": 0}


# ------------------------------------------------------------------ conversations

class ConversationCreateBody(BaseModel):
    title: str | None = None
    topic: str | None = None


class ConversationPatchBody(BaseModel):
    title: str | None = None
    topic: str | None = None


def _conversation_or_404(orch: Orchestrator, conversation_id: str) -> dict[str, Any]:
    cid = resolve_chat(orch, conversation_id)
    conv = orch.db.get_conversation(cid) if cid else None
    if conv is None:
        raise HTTPException(404, f"conversation {conversation_id!r} not found")
    return conv


@app.get("/api/conversations")
async def conversations_list(request: Request, limit: int = Query(200, ge=1, le=1000),
                             topic: str | None = None) -> list[dict[str, Any]]:
    """[{id, title, created_at, updated_at, message_count, topic, canonical}], most recently updated first."""
    return O(request).db.list_conversations(limit, topic=topic or None)


@app.post("/api/conversations")
async def conversations_create(request: Request, body: ConversationCreateBody | None = None) -> dict[str, Any]:
    """One chat per topic: returns the topic's canonical chat (default general); never creates a second one."""
    orch = O(request)
    topic = _check_topic(orch, body.topic if body else None)
    return orch.db.get_conversation(orch.db.ensure_topic_chat(topic))  # type: ignore[return-value]


@app.get("/api/conversations/{conversation_id}")
async def conversations_get(conversation_id: str, request: Request) -> dict[str, Any]:
    return _conversation_or_404(O(request), conversation_id)


@app.patch("/api/conversations/{conversation_id}")
async def conversations_patch(conversation_id: str, body: ConversationPatchBody, request: Request) -> dict[str, Any]:
    """Canonical chats: `title` renames a custom topic (and its chat); project/general titles are fixed (400);
    `topic` can't change (400; move messages with /chat/move). Legacy non-canonical chats: as before."""
    orch = O(request)
    if body.title is None and body.topic is None:
        raise HTTPException(422, "nothing to change (title or topic)")
    title = body.title.strip() if body.title is not None else None
    if title is not None and not title:
        raise HTTPException(422, "title must not be empty")
    topic = _check_topic(orch, body.topic) if body.topic is not None else None
    conv = _conversation_or_404(orch, conversation_id)
    cid = conv["id"]
    if conv["canonical"]:
        if topic is not None and topic != conv["topic"]:
            raise HTTPException(400, "a topic has exactly one chat; move messages with POST /api/chat/move")
        if title is not None and title != conv["title"]:
            if orch.db.custom_topic(conv["topic"]) is None:
                raise HTTPException(400, "project and General chats are named after their topic")
            orch.db.rename_topic(conv["topic"], title[:80])
        return orch.db.get_conversation(cid)  # type: ignore[return-value]
    if title is not None:
        conv = orch.db.rename_conversation(cid, title[:120])
    if topic is not None:
        conv = orch.db.set_conversation_topic(cid, topic)
    if conv is None:
        raise HTTPException(404, f"conversation {conversation_id!r} not found")
    return conv


@app.post("/api/conversations/{conversation_id}/clear")
async def conversations_clear(conversation_id: str, request: Request) -> dict[str, Any]:
    """Delete a chat's messages, keep the chat -> the (now empty) Conversation + `cleared: n`."""
    orch = O(request)
    conv = _conversation_or_404(orch, conversation_id)
    n = orch.db.clear_conversation(conv["id"])
    return {**orch.db.get_conversation(conv["id"]), "cleared": n}  # type: ignore[dict-item]


@app.delete("/api/conversations/{conversation_id}")
async def conversations_delete(conversation_id: str, request: Request) -> dict[str, Any]:
    """Canonical topic chats can't be deleted (400; use POST /conversations/{id}/clear). Legacy chats: deleted."""
    orch = O(request)
    conv = _conversation_or_404(orch, conversation_id)
    if conv["canonical"]:
        raise HTTPException(400, "a topic's chat can't be deleted; clear it with POST /api/conversations/{id}/clear")
    orch.db.delete_conversation(conv["id"])
    return {"deleted": conv["id"]}


# ------------------------------------------------------------------ models & usage

@app.get("/api/models", response_model=list[ModelInfo])
async def models(request: Request):
    return await merged_models(O(request))


@app.get("/api/usage/claude", response_model=ClaudeUsageSnapshot)
async def usage_claude(request: Request):
    return await O(request).claude_snapshot()


@app.get("/api/usage/summary")
async def usage_summary_route(request: Request, days: float = Query(1.0, gt=0, le=365)) -> dict[str, Any]:
    return usage_summary(O(request), days)


@app.post("/api/usage", response_model=UsageRecord)
async def record_usage(rec: UsageRecord, request: Request):
    """Not in CONTRACTS.md: lets out-of-process tools report usage. Same path as usage_sink."""
    await O(request).usage_sink(rec)
    return rec


# ------------------------------------------------------------------ notification settings

class NotificationSettingsBody(BaseModel):
    enabled: bool | None = None
    kinds: dict[str, bool] | None = None  # partial: only the kinds to change


@app.get("/api/settings/notifications")
async def notification_settings(request: Request) -> dict[str, Any]:
    """{enabled, kinds: {needs_answer, needs_work, needs_confirmation, checks_failed, agent_failed, ready_to_push,
    task_done}} from data/settings.json (all true by default; needs_work is never notified regardless)."""
    return O(request).notifier.settings.get()


@app.put("/api/settings/notifications")
async def notification_settings_put(body: NotificationSettingsBody, request: Request) -> dict[str, Any]:
    try:
        return O(request).notifier.settings.update(enabled=body.enabled, kinds=body.kinds)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/settings/notifications/test")
async def notification_test(request: Request) -> dict[str, Any]:
    """Post one sample macOS notification now (ignores the enabled toggle). {sent, method}."""
    return O(request).notifier.send_test()


# ------------------------------------------------------------------ activity

@app.get("/api/activity", response_model=list[Event])
async def activity(
    request: Request, limit: int = Query(50, ge=1, le=1000), project_id: str | None = None, include_output: int = 0,
):
    return O(request).db.list_events(limit=limit, project_id=project_id, include_output=bool(include_output))


# ------------------------------------------------------------------ websocket

@app.websocket("/ws")
async def ws(websocket: WebSocket):
    orch: Orchestrator = websocket.app.state.orch
    await websocket.accept()
    queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=5000)

    async def enqueue(e: Event) -> None:
        try:
            queue.put_nowait(e)
        except asyncio.QueueFull:
            pass  # slow client: drop rather than grow unbounded

    unsubscribe = orch.bus.subscribe(enqueue)
    try:
        projects = await orch.build_projects()
        snap = await orch.claude_snapshot()
        await websocket.send_json({
            "type": "hello",
            "data": {
                "projects": [p.model_dump(mode="json") for p in projects],
                "agents": [a.model_dump(mode="json") for a in orch.list_agents()],
                "usage": snap.model_dump(mode="json"),
                "components": orch.components,
                "ship": orch.ship.states_for(orch.project_configs()),  # {project_id: ShipState}
            },
        })

        async def sender() -> None:
            while True:
                e = await queue.get()
                await websocket.send_text(e.model_dump_json())

        async def receiver() -> None:
            while True:
                msg = await websocket.receive_json()
                if isinstance(msg, dict) and msg.get("type") == "agent.input" and msg.get("agent_id"):
                    try:
                        await orch.agent_manager.send_input(msg["agent_id"], str(msg.get("text", "")))
                    except Exception as exc:
                        await websocket.send_json({"type": "error", "data": {"message": str(exc)}})
                elif isinstance(msg, dict) and msg.get("type") == "ping":
                    await websocket.send_json({"type": "pong", "data": {}})

        tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:
            exc = t.exception()
            if exc and not isinstance(exc, WebSocketDisconnect):
                log.debug("ws closed: %r", exc)
    except WebSocketDisconnect:
        pass
    finally:
        unsubscribe()
