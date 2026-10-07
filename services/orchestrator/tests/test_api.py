import time

from tanayos_core.models import Agent, AgentStatus, Event


def wait_for(fn, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    return fn()


def test_health_reports_fallbacks(client, env):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["ollama"] is False
    assert set(body["components"]) == {"router", "answerer", "agent_manager", "usage_monitor"}
    assert all(v == "fallback" for v in body["components"].values())
    assert (env["data"] / "tanayos.db").exists()


def test_project_list_with_git(client):
    r = client.get("/api/projects")
    assert r.status_code == 200
    projects = {p["id"]: p for p in r.json()}
    assert set(projects) == {"demo", "ghost", "plain"}
    demo = projects["demo"]
    assert demo["git"]["is_repo"] is True
    assert demo["git"]["branch"] in ("master", "main")
    assert demo["git"]["changed_files"] == 1
    assert demo["git"]["last_commit"] == "initial commit"
    assert projects["ghost"]["git"]["is_repo"] is False
    assert projects["plain"]["git"]["is_repo"] is False


def test_project_detail_patch_and_create(client, env):
    r = client.get("/api/projects/demo")
    assert r.status_code == 200
    assert set(r.json()) == {"project", "agents", "tasks", "activity", "ship", "ship_config"}
    assert r.json()["ship"]["project_id"] == "demo"  # in place is the default for every project
    assert r.json()["ship"]["current_branch"] in ("master", "main")
    assert client.get("/api/projects/nope").status_code == 404

    r = client.patch("/api/projects/demo", json={"status": "PAUSED", "description": "new desc"})
    assert r.status_code == 200
    assert r.json()["status"] == "PAUSED" and r.json()["description"] == "new desc"

    r = client.post("/api/projects", json={"id": "fresh", "name": "Fresh", "path": "/tmp/nowhere-fresh"})
    assert r.status_code == 200, r.text
    assert (env["projects"] / "fresh.yaml").exists()
    assert client.post("/api/projects", json={"id": "fresh", "name": "Fresh", "path": "/x"}).status_code == 409


def test_task_crud(client):
    r = client.post("/api/tasks", json={"title": "Write tests", "project_id": "demo"})
    assert r.status_code == 200, r.text
    task = r.json()
    assert task["status"] == "TODO" and task["id"].startswith("task-")

    assert client.post("/api/tasks", json={"project_id": "demo"}).status_code == 422

    r = client.get("/api/tasks", params={"project_id": "demo"})
    assert [t["id"] for t in r.json()] == [task["id"]]
    assert client.get("/api/tasks", params={"status": "DONE"}).json() == []

    r = client.patch(f"/api/tasks/{task['id']}", json={"status": "DONE", "priority": 1})
    assert r.status_code == 200
    assert r.json()["status"] == "DONE" and r.json()["completed_at"] and r.json()["priority"] == 1
    assert client.patch("/api/tasks/task-nope", json={"status": "DONE"}).status_code == 404

    # project counts reflect open tasks; graph edge written
    client.post("/api/tasks", json={"title": "Open one", "project_id": "demo"})
    demo = next(p for p in client.get("/api/projects").json() if p["id"] == "demo")
    assert demo["active_tasks"] == 1
    orch = client.app.state.orch
    rels = orch.graph.query(src_type="Project", src_id="demo", rel="HAS_TASK")
    assert len(rels) == 2

    # events persisted
    types = wait_for(lambda: {e["type"] for e in client.get("/api/activity").json()} >= {"task.created", "task.completed"})
    assert types


def test_chat_slash_command(client):
    r = client.post("/api/chat", json={"message": "/projects"})
    assert r.status_code == 200
    msg = r.json()
    assert msg["role"] == "assistant" and msg["provider"] == "system"
    assert "Demo" in msg["content"] and "Ghost" in msg["content"]

    r = client.post("/api/chat", json={"message": "/start demo add a README"})
    assert r.status_code == 200
    assert "couldn't start an agent" in r.json()["content"]
    assert client.get("/api/tasks", params={"project_id": "demo"}).json()[0]["status"] == "TODO"

    hist = client.get("/api/chat/history").json()
    assert [m["role"] for m in hist] == ["user", "assistant", "user", "assistant"]
    assert hist[0]["content"] == "/projects"


def test_chat_routed_via_fallback_router(client):
    r = client.post("/api/chat", json={"message": "what agents are running?"})
    body = r.json()
    assert body["route"]["intent"] == "system_query"
    assert body["route"]["decided_by"] == "fallback"
    assert "**Status**" in body["content"]

    r = client.post("/api/chat", json={"message": "how much claude usage do I have left"})
    assert r.json()["route"]["intent"] == "usage_query"
    assert "Claude Code usage" in r.json()["content"]

    r = client.post("/api/chat", json={"message": "tell me about the sandbox project"})
    body = r.json()
    assert body["route"]["intent"] == "simple_question"
    assert body["route"]["project"] == "demo"
    assert "unavailable" in body["content"]

    r = client.post("/api/chat", json={"message": "what's in this?", "attachments": [{"data_b64": "AAAA"}]})
    assert r.json()["handoff_url"] == "https://chatgpt.com/"


def test_websocket_hello_and_events(client):
    with client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert {"projects", "agents", "usage"} <= set(hello["data"])
        assert len(hello["data"]["projects"]) == 3
        assert {w["window"] for w in hello["data"]["usage"]["windows"]} == {"5h", "7d"}

        client.post("/api/tasks", json={"title": "via ws", "project_id": "demo"})
        evt = ws.receive_json()
        assert evt["type"] == "task.created" and evt["data"]["title"] == "via ws"


def test_agent_endpoints_503_without_manager(client):
    r = client.post("/api/agents", json={"project_id": "demo", "prompt": "hi"})
    assert r.status_code == 503
    assert client.get("/api/agents").json() == []
    assert client.post("/api/agents/agent-nope/stop").status_code == 404


def test_models_and_usage(client):
    import asyncio
    from tanayos_core.models import UsageRecord

    orch = client.app.state.orch
    asyncio.run(orch.usage_sink(UsageRecord(provider="ollama", model="qwen3:8b", input_tokens=10, output_tokens=5,
                                            project_id="demo")))
    models = client.get("/api/models").json()
    assert models[0]["name"] == "qwen3:8b" and models[0]["requests_today"] == 1 and models[0]["tokens_today"] == 15
    s = client.get("/api/usage/summary", params={"days": 1}).json()
    assert s["by_model"]["ollama:qwen3:8b"]["requests"] == 1
    assert s["by_project"]["demo"]["input_tokens"] == 10
    assert len(s["records"]) == 1
    snap = client.get("/api/usage/claude").json()
    assert len(snap["windows"]) == 2


class FakeAgentManager:
    """In-memory agent manager that publishes like the real one would."""

    def __init__(self, bus):
        self.bus = bus
        self.agents = {}
        self.last_skill_context = None

    async def start(self, *, project, prompt, task_id=None, skill_context="", use_worktree=True):
        self.last_skill_context = skill_context
        a = Agent(project_id=project.id, task_id=task_id, working_directory=project.path, status=AgentStatus.RUNNING,
                  task=prompt)
        self.agents[a.id] = a
        await self.bus.publish(Event(type="agent.started", agent_id=a.id, project_id=project.id, task_id=task_id,
                                     data=a.model_dump(mode="json")))
        return a

    async def stop(self, agent_id):
        a = self.agents[agent_id] = self.agents[agent_id].model_copy(update={"status": AgentStatus.STOPPED})
        return a

    async def restart(self, agent_id):
        return self.agents[agent_id]

    async def send_input(self, agent_id, text):
        pass

    def get(self, agent_id):
        return self.agents.get(agent_id)

    def list(self):
        return list(self.agents.values())

    def output(self, agent_id, since=0):
        return ["hello\r\n", "world\r\n"][since:]

    async def diff(self, agent_id):
        return "diff --git a b"


def test_coding_task_with_agent_manager(client):
    orch = client.app.state.orch
    fake = FakeAgentManager(orch.bus)
    orch.agent_manager = fake

    r = client.post("/api/chat", json={"message": "fix the login bug in sandbox"})
    body = r.json()
    assert body["route"]["intent"] == "coding_task", body
    # not a confident rules decision (keyword fallback) -> ask first, don't launch
    assert body["agent_id"] is None and body["suggested_command"].startswith("/start demo ")
    body = client.post("/api/chat", json={"message": body["suggested_command"]}).json()
    assert body["provider"] == "claude_code" and body["agent_id"]
    agent_id = body["agent_id"]
    assert "Demo skill" in fake.last_skill_context

    task = client.get("/api/tasks", params={"project_id": "demo"}).json()[0]
    assert task["status"] == "IN_PROGRESS" and task["assigned_agent"] == agent_id

    assert client.get(f"/api/agents/{agent_id}/output", params={"since": 1}).json() == {"chunks": ["world\r\n"], "next": 2}
    assert client.get(f"/api/agents/{agent_id}/diff").json()["diff"].startswith("diff")
    assert client.get("/api/agents", params={"active": 1}).json()[0]["id"] == agent_id

    # agent completes -> task DONE, agent row updated, graph edges present
    import asyncio
    fake.agents[agent_id] = fake.agents[agent_id].model_copy(update={"status": AgentStatus.COMPLETED})
    asyncio.run(orch.on_event(Event(type="agent.completed", agent_id=agent_id, project_id="demo",
                                    data={"exit_code": 0, "summary": "done"})))
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "DONE"
    assert orch.db.get_agent(agent_id).status == AgentStatus.COMPLETED
    assert orch.graph.query(src_type="Task", src_id=task["id"], rel="ASSIGNED_TO")[0].dst_id == agent_id
    assert orch.graph.query(src_type="Agent", src_id=agent_id, rel="WORKS_IN")[0].dst_id == "demo"
