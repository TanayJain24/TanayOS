"""Todoist integration: public API, two-way sync, chat, ship-report offers, briefing/doctor, REST. No network:
a fake Todoist runs behind httpx.MockTransport."""
import asyncio
import json
import uuid
from datetime import date, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from tanayos_core.models import ChatRequest, Event, ReportItem, RouterDecision, ShipReport, Task, TaskStatus

TOKEN = "0123456789abcdef0123456789abcdef01234567"


class FakeTodoist:
    def __init__(self) -> None:
        self.projects = [{"id": "inbox1", "name": "Inbox", "parent_id": None, "inbox_project": True}]
        self.tasks: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.changed: set[str] = set()
        self.sync_n = 0
        self.bad_due = set()
        self.token = TOKEN

    def task(self, content, **kw) -> dict:
        tid = uuid.uuid4().hex[:10]
        t = {"id": tid, "content": content, "checked": False, "is_deleted": False, "labels": [], "priority": 1,
             "project_id": "inbox1", "due": None, **kw}
        self.tasks[tid] = t
        self.changed.add(tid)
        return t

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.replace("/api/v1", "")
        self.calls.append((req.method, path))
        if req.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401, text="Forbidden")
        body = json.loads(req.content) if req.content and req.headers.get("content-type", "").startswith(
            "application/json") else {}
        if path == "/projects" and req.method == "GET":
            return httpx.Response(200, json={"results": self.projects, "next_cursor": None})
        if path == "/projects" and req.method == "POST":
            p = {"id": uuid.uuid4().hex[:8], "name": body["name"], "parent_id": body.get("parent_id")}
            self.projects.append(p)
            return httpx.Response(200, json=p)
        if path == "/tasks" and req.method == "POST":
            if body.get("due_string") in self.bad_due:
                return httpx.Response(400, text="Date is invalid")
            due = None
            if body.get("due_string"):
                due = {"string": body["due_string"], "date": date.today().isoformat()}
            elif body.get("due_date"):
                due = {"string": body["due_date"], "date": body["due_date"]}
            t = self.task(body["content"], description=body.get("description", ""),
                          project_id=body.get("project_id") or "inbox1", labels=body.get("labels", []),
                          priority=body.get("priority", 1), due=due)
            return httpx.Response(200, json=t)
        if path == "/tasks" and req.method == "GET":
            return httpx.Response(200, json={"results": [t for t in self.tasks.values() if not t["checked"]],
                                             "next_cursor": None})
        if path == "/tasks/filter":
            q = req.url.params.get("query", "")
            today = date.today().isoformat()
            res = []
            for t in self.tasks.values():
                d = (t.get("due") or {}).get("date")
                if t["checked"] or not d:
                    continue
                if ("overdue" in q and d < today) or ("today" in q and d == today) or ("7 days" in q and d >= today):
                    res.append(t)
            return httpx.Response(200, json={"results": res, "next_cursor": None})
        if path.startswith("/tasks/"):
            parts = path.split("/")
            t = self.tasks.get(parts[2])
            if t is None:
                return httpx.Response(404, text="not found")
            if len(parts) == 3:
                return httpx.Response(200, json=t)
            t["checked"] = parts[3] == "close"
            self.changed.add(t["id"])
            return httpx.Response(204)
        if path == "/sync":
            form = parse_qs(req.content.decode())
            token = form["sync_token"][0]
            if token == "*":
                items = [t for t in self.tasks.values() if not t["checked"]]
            else:
                items = [self.tasks[i] for i in self.changed]
            self.changed = set()
            self.sync_n += 1
            return httpx.Response(200, json={"items": items, "sync_token": f"tok{self.sync_n}", "full_sync": token == "*"})
        return httpx.Response(404, text=f"unhandled {req.method} {path}")

    def count(self, method, path):
        return sum(1 for c in self.calls if c == (method, path))


@pytest.fixture()
def fake(env, monkeypatch):
    monkeypatch.setenv("TANAYOS_SECRETS_FILE", "1")
    from tanayos_orchestrator.integrations import todoist_client

    f = FakeTodoist()
    monkeypatch.setattr(todoist_client, "TRANSPORT", httpx.MockTransport(f.handler))
    return f


@pytest.fixture()
def orch(fake):
    from tanayos_orchestrator.settings import load_settings
    from tanayos_orchestrator.state import Orchestrator

    o = Orchestrator(load_settings())
    o.load_projects()
    return o


@pytest.fixture()
def td(orch):
    from tanayos_orchestrator.integrations import todoist

    todoist.set_token(orch, TOKEN)
    return todoist


def run(coro):
    return asyncio.run(coro)


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


def decision():
    return RouterDecision(intent="simple_question")


# ------------------------------------------------------------------ public API
def test_add_task_idempotent_with_label_and_project_mapping(td, orch, fake):
    async def go():
        a = await td.add_task(orch, "CS373 HW4", project="demo", due_date="2026-10-14", labels=["school"],
                              source="school", source_id="bs:1")
        b = await td.add_task(orch, "CS373 HW4 (renamed)", project="demo", source="school", source_id="bs:1")
        c = await td.add_task(orch, "Another", project="demo", source="school", source_id="bs:2")
        return a, b, c

    a, b, c = run(go())
    assert not a["existing"] and b["existing"] and b["id"] == a["id"]
    assert a["url"] == f"https://todoist.com/app/task/{a['id']}"
    assert fake.count("POST", "/tasks") == 2
    t = fake.tasks[a["id"]]
    assert t["labels"] == ["tanayos", "school"]
    names = {p["name"]: p for p in fake.projects}
    assert "TanayOS" in names and names["Demo"]["parent_id"] == names["TanayOS"]["id"]
    assert t["project_id"] == names["Demo"]["id"] == fake.tasks[c["id"]]["project_id"]
    assert fake.count("POST", "/projects") == 2  # parent + child created once
    assert td.store(orch).config()["project_map"]["demo"] == names["Demo"]["id"]


def test_add_task_concurrent_same_source_creates_once(td, orch, fake):
    async def go():
        return await asyncio.gather(*[td.add_task(orch, "x", source="gmail", source_id="m1") for _ in range(5)])

    res = run(go())
    assert len({r["id"] for r in res}) == 1 and fake.count("POST", "/tasks") == 1


def test_add_task_unparseable_due_falls_back_to_description(td, orch, fake):
    fake.bad_due.add("when pigs fly")
    res = run(td.add_task(orch, "Thing", due_string="when pigs fly"))
    t = fake.tasks[res["id"]]
    assert t["due"] is None and "Due: when pigs fly" in t["description"]


def test_not_connected_raises(orch, fake):
    from tanayos_orchestrator.integrations import todoist

    with pytest.raises(todoist.TodoistNotConnected):
        run(todoist.add_task(orch, "x"))
    assert fake.calls == []


def test_complete_task_marks_tanayos_task_done_and_is_idempotent(td, orch, fake):
    async def go():
        task = await orch.create_task(Task(title="Write report"))
        res = await td.add_task(orch, task.title, source="tanayos", source_id=task.id, task_id=task.id)
        await td.complete_task(orch, source="tanayos", source_id=task.id)
        await td.complete_task(orch, res["id"])
        return task, res

    task, res = run(go())
    assert fake.tasks[res["id"]]["checked"] is True
    assert fake.count("POST", f"/tasks/{res['id']}/close") == 1
    assert orch.db.get_task(task.id).status == TaskStatus.DONE


# ------------------------------------------------------------------ TanayOS → Todoist
def test_task_events_follow_sync_mode(td, orch, fake):
    async def go(mode):
        td.store(orch).update_config(sync_mode=mode)
        task = await orch.create_task(Task(title=f"task in {mode} mode", project_id="demo", priority=1))
        await td.on_event(orch, Event(type="task.created", task_id=task.id, project_id="demo"))
        return task

    t_remind = run(go("remind"))
    assert td.store(orch).by_task(t_remind.id) is None
    t_all = run(go("all"))
    link = td.store(orch).by_task(t_all.id)
    assert link and fake.tasks[link["todoist_id"]]["priority"] == 3
    # duplicate event is a no-op
    run(td.on_event(orch, Event(type="task.created", task_id=t_all.id)))
    assert fake.count("POST", "/tasks") == 1

    async def finish():
        new = await orch.update_task(orch.db.get_task(t_all.id), {"status": TaskStatus.DONE})
        await td.on_event(orch, Event(type="task.completed", task_id=new.id, data=new.model_dump(mode="json")))
        reopened = await orch.update_task(new, {"status": TaskStatus.TODO})
        await td.on_event(orch, Event(type="task.updated", task_id=new.id, data=reopened.model_dump(mode="json")))

    run(finish())
    assert fake.count("POST", f"/tasks/{link['todoist_id']}/close") == 1
    assert fake.count("POST", f"/tasks/{link['todoist_id']}/reopen") == 1
    assert fake.tasks[link["todoist_id"]]["checked"] is False


# ------------------------------------------------------------------ Todoist → TanayOS
def test_sync_completion_marks_tanayos_task_done_incrementally(td, orch, fake):
    async def setup():
        task = await orch.create_task(Task(title="Linked"))
        res = await td.add_task(orch, "Linked", source="tanayos", source_id=task.id, task_id=task.id)
        return task, res

    task, res = run(setup())
    first = run(td.sync_now(orch))
    assert first["ok"] and first["full"]
    assert td.store(orch).config()["sync_token"] == "tok1"
    fake.tasks[res["id"]]["checked"] = True  # completed in the Todoist app
    fake.changed.add(res["id"])
    second = run(td.sync_now(orch))
    assert second["ok"] and not second["full"] and second["changed"] == 1
    assert orch.db.get_task(task.id).status == TaskStatus.DONE
    assert td.store(orch).by_todoist(res["id"])["completed"] is True
    # reopened in Todoist → TanayOS back to TODO
    fake.tasks[res["id"]]["checked"] = False
    fake.changed.add(res["id"])
    run(td.sync_now(orch))
    assert orch.db.get_task(task.id).status == TaskStatus.TODO


def test_full_sync_settles_links_completed_while_offline(td, orch, fake):
    async def setup():
        task = await orch.create_task(Task(title="Done elsewhere"))
        res = await td.add_task(orch, task.title, source="tanayos", source_id=task.id, task_id=task.id)
        return task, res

    task, res = run(setup())
    fake.tasks[res["id"]]["checked"] = True
    gone = run(td.add_task(orch, "Deleted", source="x", source_id="1"))
    del fake.tasks[gone["id"]]
    out = run(td.sync_now(orch))
    assert out["ok"] and out["changed"] == 2
    assert orch.db.get_task(task.id).status == TaskStatus.DONE
    assert td.store(orch).by_todoist(gone["id"])["deleted"] is True


def test_sync_records_auth_failure(td, orch, fake):
    fake.token = "other"
    out = run(td.sync_now(orch))
    assert not out["ok"]
    conf = td.store(orch).config()
    assert conf["last_sync"]["ok"] is False and conf["token_check"]["ok"] is False


# ------------------------------------------------------------------ chat
def chat(td, orch, text, conversation_id="default"):
    return run(td.handle_chat(orch, ChatRequest(message=text, conversation_id=conversation_id), decision()))


def test_chat_remind_creates_task_with_due_and_link(td, orch, fake):
    reply = chat(td, orch, "remind me to call mom tomorrow at 5pm")
    t = next(iter(fake.tasks.values()))
    assert t["content"] == "Call mom" and t["due"]["string"] == "tomorrow at 5pm"
    assert f"https://todoist.com/app/task/{t['id']}" in reply.content and "Added to Todoist" in reply.content
    link = td.store(orch).by_todoist(t["id"])
    assert link["task_id"] and orch.db.get_task(link["task_id"]).title == "Call mom"


def test_chat_add_in_project_chat_maps_project(td, orch, fake):
    reply = chat(td, orch, "add fix lint to todoist by friday", conversation_id="chat-demo")
    t = next(iter(fake.tasks.values()))
    demo = next(p for p in fake.projects if p["name"] == "Demo")
    assert t["project_id"] == demo["id"] and t["due"]["string"] == "friday"
    assert "TanayOS / Demo" in reply.content


def test_chat_reads_due_today(td, orch, fake):
    today = date.today()
    fake.task("Pay rent", due={"string": "today", "date": today.isoformat()})
    fake.task("Old thing", due={"string": "monday", "date": (today - timedelta(days=3)).isoformat()})
    fake.task("Future", due={"string": "next month", "date": (today + timedelta(days=30)).isoformat()})
    reply = chat(td, orch, "what's on my todo list today")
    assert "Pay rent" in reply.content and "Old thing" in reply.content and "overdue" in reply.content
    assert "Future" not in reply.content
    assert reply.content.index("Old thing") < reply.content.index("Pay rent")


def test_chat_mark_done(td, orch, fake):
    t = fake.task("Buy milk")
    fake.task("Call the bank")
    reply = chat(td, orch, "mark buy milk done")
    assert fake.tasks[t["id"]]["checked"] and "Buy milk" in reply.content


def test_chat_declines_unrelated_and_implicit_done_without_match(td, orch, fake):
    assert chat(td, orch, "fix the countdown bug in demo") is None
    assert chat(td, orch, "add a dark mode toggle to demo") is None
    assert chat(td, orch, "mark the agent run done") is None  # nothing matches, Todoist not named


def test_chat_not_connected(orch, fake):
    from tanayos_orchestrator.integrations import todoist

    r = run(todoist.handle_chat(orch, ChatRequest(message="what's on my todoist today"), decision()))
    assert "isn't connected" in r.content
    r2 = run(todoist.handle_chat(orch, ChatRequest(message="remind me to stretch"), decision()))
    assert "Saved **Stretch** as a TanayOS task" in r2.content
    assert any(t.title == "Stretch" for t in orch.db.list_tasks())
    assert run(todoist.handle_chat(orch, ChatRequest(message="mark stretch done"), decision())) is None
    assert fake.calls == []


def test_nlp_parsing():
    from tanayos_orchestrator.integrations import todoist_nlp as n

    a = n.parse("Remind me tomorrow to submit the CS373 HW").add
    assert (a.content, a.due_string) == ("Submit the CS373 HW", "tomorrow")
    a = n.parse("remind me to email prof every monday at 9am").add
    assert (a.content, a.due_string) == ("Email prof", "every monday at 9am")
    a = n.parse("add finish essay to my todo list by friday p1").add
    assert (a.content, a.due_string, a.priority) == ("Finish essay", "friday", 4)
    a = n.parse("remind me to review week 5 notes on oct 12").add
    assert (a.content, a.due_string) == ("Review week 5 notes", "oct 12")
    assert n.parse("todo: pay rent in 3 days").add.due_string == "in 3 days"
    assert n.parse("whats overdue in todoist").scope == "overdue"
    assert n.parse("show my todoist tasks this week").scope == "week"
    assert n.parse("check off call mom").query == "call mom"
    assert n.parse("how do I deploy pantheon") is None


def test_llm_split_is_optional(orch):
    from tanayos_orchestrator.integrations import todoist_nlp as n

    add = n.AddRequest(content="Submit essay after the weekend")
    assert run(n.llm_split(orch, add)) is add  # tests force fallbacks: no model call


# ------------------------------------------------------------------ ship reports
def _report(orch, pid="demo", agent="agent_1"):
    st = orch.ship.state(pid)
    st.agent_id = agent
    st.report = ShipReport(summary="s", fixed=[ReportItem(title="ok")], not_fixed=[
        ReportItem(title="Stripe webhook", blocker="Needs STRIPE_SECRET in .env", detail="Left a TODO"),
        ReportItem(title="Flaky test", blocker=""),
        ReportItem(title="Deploy", blocker="Vercel token missing"),
    ])


def test_from_report_preview_create_idempotent(td, orch, fake):
    _report(orch)
    cand = td.report_candidates(orch, "demo")
    assert [i["title"] for i in cand["items"]] == ["Stripe webhook", "Deploy"] and cand["pending"] == 2
    res = run(td.add_from_report(orch, "demo", [cand["items"][0]["key"]]))
    assert len(res["created"]) == 1
    t = fake.tasks[res["created"][0]["id"]]
    assert t["content"] == "Demo: Stripe webhook" and "STRIPE_SECRET" in t["description"]
    assert t["labels"] == ["tanayos", "blocker"]
    res2 = run(td.add_from_report(orch, "demo"))
    assert len(res2["created"]) == 1 and res2["existing"] == 1
    assert td.report_candidates(orch, "demo")["pending"] == 0


def test_report_offer_only_auto_creates_when_enabled(td, orch, fake):
    _report(orch)
    run(td.offer_report(orch, "demo"))
    assert fake.count("POST", "/tasks") == 0  # offered (notification), not created
    assert [o["project_id"] for o in td.report_offers(orch)] == ["demo"]
    td.store(orch).update_config(auto_from_report=True)
    run(td.offer_report(orch, "demo"))
    assert fake.count("POST", "/tasks") == 0  # same report already offered
    _report(orch, agent="agent_2")
    run(td.offer_report(orch, "demo"))
    assert fake.count("POST", "/tasks") == 2


# ------------------------------------------------------------------ briefing / doctor
def test_briefing_and_doctor(td, orch, fake):
    today = date.today()
    fake.task("Due now", due={"string": "today", "date": today.isoformat()})
    fake.task("Late", due={"string": "yesterday", "date": (today - timedelta(days=1)).isoformat()})
    sec = run(td.briefing(orch))
    assert sec["title"].startswith("Todoist") and sec["lines"][0] == "1 overdue, 1 due today."
    checks = run(td.doctor(orch))
    assert checks[0]["ok"] and "token valid" in checks[0]["detail"]
    n = fake.count("GET", "/projects")
    run(td.doctor(orch))
    assert fake.count("GET", "/projects") == n  # cached check
    run(td.sync_now(orch))
    assert run(td.doctor(orch))[1]["ok"]


def test_briefing_none_when_not_connected(orch, fake):
    from tanayos_orchestrator.integrations import todoist

    assert run(todoist.briefing(orch)) is None
    assert run(todoist.doctor(orch))[0]["ok"]


# ------------------------------------------------------------------ REST
def test_rest_endpoints(client, fake):
    r = client.get("/api/integrations/todoist/status")
    assert r.status_code == 200 and r.json()["connected"] is False
    assert client.put("/api/integrations/todoist/token", json={"token": "nope"}).status_code == 400
    assert client.put("/api/integrations/todoist/token", json={"token": "f" * 40}).status_code == 401
    r = client.put("/api/integrations/todoist/token", json={"token": TOKEN})
    assert r.status_code == 200 and r.json()["connected"] and r.json()["token_hint"] == "…4567"
    assert client.post("/api/integrations/todoist/test").json()["ok"] is True
    r = client.put("/api/integrations/todoist/settings", json={"sync_mode": "all", "auto_from_report": True})
    assert r.json()["settings"]["sync_mode"] == "all"
    assert client.put("/api/integrations/todoist/settings", json={"sync_mode": "bogus"}).status_code == 400
    r = client.post("/api/integrations/todoist/mapping/demo/auto")
    row = next(m for m in r.json()["mappings"] if m["project_id"] == "demo")
    assert row["todoist_project_name"] == "TanayOS / Demo"
    projects = client.get("/api/integrations/todoist/projects").json()
    assert any(p["path"] == "TanayOS / Demo" for p in projects)
    r = client.put("/api/integrations/todoist/mapping", json={"project_id": "demo", "todoist_project_id": "inbox1"})
    assert next(m for m in r.json()["mappings"] if m["project_id"] == "demo")["todoist_project_id"] == "inbox1"
    r = client.post("/api/integrations/todoist/tasks", json={"content": "From API", "source": "t", "source_id": "1"})
    assert r.status_code == 200 and not r.json()["existing"]
    assert client.post("/api/integrations/todoist/tasks",
                       json={"content": "From API", "source": "t", "source_id": "1"}).json()["existing"]
    assert client.post("/api/integrations/todoist/sync").json()["ok"]

    _report(client.app.state.orch)
    assert client.get("/api/integrations/todoist/from-report/demo").json()["pending"] == 2
    assert client.get("/api/integrations/todoist/report-offers").json()[0]["project_id"] == "demo"
    r = client.post("/api/integrations/todoist/from-report/demo")
    assert r.status_code == 200 and len(r.json()["created"]) == 2 and r.json()["report"]["pending"] == 0
    assert client.post("/api/integrations/todoist/from-report/nope").status_code == 404

    assert client.delete("/api/integrations/todoist/token").json()["connected"] is False
    assert client.post("/api/integrations/todoist/sync").status_code == 409
