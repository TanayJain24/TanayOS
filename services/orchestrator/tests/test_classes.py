"""Classes (docs/CONTRACTS.md "Classes"): the Classes group + class subtopics (one chat each), the topics
parent/kind migration, seeding from course-code folders, settings CRUD, context(), routing/moving into class chats,
homework answered by the Gemini chain with the class directions, and Claude runs in the class folder (one session
per folder, external-session check, never pushed). Fake answerer + FakeAgentManager; no real models or Claude."""
import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient

from tanayos_core.models import AgentStatus, Event
from test_api import FakeAgentManager

DIRECTIONS = "- Explain step by step.\n- Never give final answers for graded homework; give hints."
CONTEXT = "Professor: Dr. Neville. Grading: 40% homework, 60% exams."
CLAUDE_MD = "Use numpy only; keep scripts in hw folders."


class FakeAnswerer:
    def __init__(self):
        self.calls = []

    async def answer(self, message, decision, *, context="", attachments=None):
        self.calls.append({"message": message, "intent": decision.intent, "context": context})

        class R:
            text = f"answer to: {message}"
            provider = "gemini:test" if decision.intent == "general_question" else "ollama:test"
            usage = None
            handoff_url = None
        return R()

    async def models(self):
        return []


@pytest.fixture()
def sem(tmp_path, monkeypatch):
    root = tmp_path / "PurdueSem5"
    for name in ("CS373", "CS471", "Finance", "EvoRacingSim", "TanayOS", "RacingGenerations"):
        (root / name).mkdir(parents=True)
    (root / "CS471" / "CS 43900 Homework 4 Fall 2026").mkdir()
    (root / "CS471" / "CLAUDE.md").write_text("folder instructions")
    (root / "CS373" / "CS 37300 HW1 Fall 2026.pdf").write_text("x")
    monkeypatch.setenv("TANAYOS_CLASSES_ROOT", str(root))
    return root


@pytest.fixture()
def cl(env, sem):
    from tanayos_orchestrator.app import app

    with TestClient(app) as c:
        orch = c.app.state.orch
        orch.answerer = FakeAnswerer()
        orch.agent_manager = FakeAgentManager(orch.bus)
        orch.ship.claude_procs_override = []  # no real `ps` scan for external Claude sessions
        c.orch = orch
        r = c.get("/api/integrations/classes")  # seeds the group + CS373/CS471
        assert r.status_code == 200, r.text
        yield c


def say(c, msg, conv="chat-general"):
    r = c.post("/api/chat", json={"message": msg, "conversation_id": conv})
    assert r.status_code == 200, r.text
    return r.json()


def set_settings(c, cid="class-cs373"):
    r = c.patch(f"/api/integrations/classes/{cid}", json={"directions": DIRECTIONS, "context": CONTEXT,
                                                          "claude_md": CLAUDE_MD})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ migration


def test_topics_parent_migration(tmp_path):
    from tanayos_orchestrator.db import Database

    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE topics (id TEXT PRIMARY KEY, title TEXT NOT NULL, color TEXT, created_at TEXT NOT NULL)")
    con.execute("INSERT INTO topics VALUES ('topic-habits','Habits',NULL,'2026-01-01')")
    con.commit()
    con.close()

    db = Database(path)
    cols = {r["name"] for r in db.query("PRAGMA table_info(topics)")}
    assert {"parent", "kind"} <= cols
    assert db.custom_topic("topic-habits")["kind"] == "custom"
    backups = list(tmp_path.glob("old.db.bak-topicparents-*"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert {r[1] for r in old.execute("PRAGMA table_info(topics)")} == {"id", "title", "color", "created_at"}
    old.close()
    db.close()

    db = Database(path)  # idempotent: no second backup, data intact
    assert len(list(tmp_path.glob("old.db.bak-topicparents-*"))) == 1
    assert [r["id"] for r in db.custom_topics()] == ["topic-habits"]
    db.ensure_group_topic("classes", "Classes")
    db.create_topic("class-cs373", "CS 373", parent="classes", kind="class")
    assert db.custom_topic("classes") is None and db.topic_row("classes")["kind"] == "group"
    assert [r["id"] for r in db.custom_topics()] == ["topic-habits", "class-cs373"]
    assert [r["id"] for r in db.child_topics("classes")] == ["class-cs373"]
    db.close()

    fresh = Database(tmp_path / "fresh.db")
    assert not list(tmp_path.glob("fresh.db.bak-*"))
    assert {"parent", "kind"} <= {r["name"] for r in fresh.query("PRAGMA table_info(topics)")}
    fresh.close()


# ------------------------------------------------------------------ seed + topics


def test_seed_detects_course_folders(cl, sem):
    body = cl.get("/api/integrations/classes").json()
    assert body["group"] == {"id": "classes", "title": "Classes", "kind": "group"}
    classes = {c["id"]: c for c in body["classes"]}
    assert set(classes) == {"class-cs373", "class-cs471"}  # Finance / TanayOS / EvoRacingSim aren't classes
    c373 = classes["class-cs373"]
    assert c373["title"] == "CS 373 · Data Mining & Machine Learning" and c373["code"] == "cs373"
    assert c373["conversation_id"] == "chat-class-cs373" and c373["parent"] == "classes"
    assert c373["folder"] == str(sem / "CS373") and c373["folder_exists"]
    c471 = classes["class-cs471"]
    assert "cs439" in c471["aliases"] and c471["folder_has_claude_md"]

    topics = {t["id"]: t for t in cl.get("/api/topics").json()}
    assert "classes" not in topics  # the group is a folder: no chat
    assert topics["class-cs373"]["conversation_id"] == "chat-class-cs373"
    assert cl.get("/api/conversations/chat-class-cs373").status_code == 200
    assert cl.get("/api/conversations/chat-classes").status_code == 404

    # the seed runs once: a deleted class doesn't come back
    assert cl.delete("/api/integrations/classes/class-cs471").status_code == 200
    ids = [c["id"] for c in cl.get("/api/integrations/classes").json()["classes"]]
    assert ids == ["class-cs373"]
    det = cl.get("/api/integrations/classes/detect").json()
    assert {f["code"]: f["exists"] for f in det["folders"]} == {"cs373": True, "cs471": False}


def test_crud(cl, sem):
    assert cl.post("/api/integrations/classes", json={"code": "finance"}).status_code == 422
    assert cl.post("/api/integrations/classes", json={"code": "CS 373"}).status_code == 409
    r = cl.post("/api/integrations/classes", json={"code": "MA 265", "aliases": ["linalg", "ma 265"]})
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["id"] == "class-ma265" and c["title"] == "MA 265 · Linear Algebra" and c["aliases"] == ["linalg"]
    assert c["folder"] is None and not c["folder_exists"]
    assert "Explain step by step" in c["settings"]["directions"]  # starter template

    c = set_settings(cl)
    assert c["settings"]["directions"] == DIRECTIONS and c["settings"]["claude_md"] == CLAUDE_MD
    assert (cl.orch.settings.data_dir / "classes" / "cs373" / "directions.md").read_text() == DIRECTIONS

    r = cl.patch("/api/integrations/classes/cs373", json={"name": "Data Mining"})
    assert r.json()["title"] == "CS 373 · Data Mining"
    assert cl.get("/api/conversations/chat-class-cs373").json()["title"] == "CS 373 · Data Mining"
    r = cl.put("/api/integrations/classes/class-cs373/files/context", json={"content": "new ctx"})
    assert r.status_code == 200 and r.json()["content"] == "new ctx"
    assert cl.put("/api/integrations/classes/class-cs373/files/nope", json={"content": "x"}).status_code == 404
    assert cl.patch("/api/integrations/classes/class-cs373", json={"folder": "/definitely/not/here"}).status_code == 422
    r = cl.patch("/api/integrations/classes/class-cs373", json={"folder": ""})
    assert r.json()["folder"] is None
    r = cl.patch("/api/integrations/classes/class-cs373", json={"folder": str(sem / "CS373")})
    assert r.json()["folder_exists"]

    say(cl, "hello", "chat-class-ma265")
    r = cl.delete("/api/integrations/classes/class-ma265").json()
    assert r["deleted_conversation_id"] == "chat-class-ma265" and r["deleted_messages"] == 2
    assert cl.get("/api/integrations/classes/class-ma265").status_code == 404
    assert not (cl.orch.settings.data_dir / "classes" / "ma265").exists()


# ------------------------------------------------------------------ context


def test_context(cl):
    from tanayos_orchestrator import integrations
    from tanayos_orchestrator.integrations import classes

    set_settings(cl)
    ctx = classes.context(cl.orch, topic="class-cs373", message="what is entropy")
    assert "CS 373" in ctx and "Never give final answers" in ctx and "Dr. Neville" in ctx
    assert CLAUDE_MD not in ctx  # CLAUDE.md only for Claude runs
    run = classes.context(cl.orch, project="class-cs373", topic="class-cs373", message="write a script")
    assert CLAUDE_MD in run and "Class folder" in run
    assert "Never give final answers" in classes.context(cl.orch, topic="general", message="cs373 hw question")
    assert classes.context(cl.orch, topic="general", message="what is entropy") == ""
    assert classes.context(cl.orch, project="demo", topic="demo", message="cs373") == ""  # real projects: none
    assert "Never give final answers" in integrations.context_for(cl.orch, topic="class-cs373", message="x")
    codes = [c["code"] for c in classes.list_classes(cl.orch)]
    assert codes == ["cs373", "cs471"]


# ------------------------------------------------------------------ routing + answers


def test_named_class_moves_and_answers_with_directions(cl):
    set_settings(cl)
    b = say(cl, "explain naive bayes for cs373")
    assert b["moved"]["topic"] == "class-cs373" and b["moved"]["from_conversation_id"] == "chat-general"
    assert b["conversation_id"] == "chat-class-cs373" and "CS 373" in b["moved"]["reason"]
    assert b["route"]["intent"] == "general_question" and "class:class-cs373" in b["route"]["tools"]
    assert b["provider"] == "gemini:test"
    call = cl.orch.answerer.calls[-1]
    assert call["intent"] == "general_question" and call["context"].startswith("## Class: CS 373")
    assert "Never give final answers" in call["context"]
    hist = cl.get("/api/chat/history", params={"conversation_id": "chat-class-cs373"}).json()
    assert [m["role"] for m in hist] == ["user", "assistant"]

    # Undo: move the exchange back
    ids = [m["id"] for m in hist]
    r = cl.post("/api/chat/move", json={"message_ids": ids, "to_conversation_id": "chat-general"})
    assert r.status_code == 200 and r.json()["moved"] == 2
    assert cl.get("/api/chat/history", params={"conversation_id": "chat-class-cs373"}).json() == []
    assert cl.get("/api/conversations/chat-class-cs373").status_code == 200  # canonical chat never removed


def test_class_chat_is_sticky(cl):
    set_settings(cl)
    b = say(cl, "what is entropy?", "chat-class-cs373")
    assert b["moved"] is None and b["conversation_id"] == "chat-class-cs373"
    assert b["route"]["intent"] == "general_question" and b["route"]["project"] is None
    assert "Never give final answers" in cl.orch.answerer.calls[-1]["context"]
    # by course name alias, from another class's chat
    b = say(cl, "cs439 question: how does A* search work", "chat-class-cs373")
    assert b["moved"]["topic"] == "class-cs471"
    # a project named in a class chat goes to the project (like any other chat)
    b = say(cl, "fix the login bug in demo", "chat-class-cs373")
    assert b["route"]["project"] == "demo" and b["moved"]["topic"] == "demo"
    # state questions keep working in a class chat
    b = say(cl, "/status", "chat-class-cs373")
    assert "Status" in b["content"]


def test_memory_and_other_hooks_still_get_class_chat_messages(cl, monkeypatch):
    from tanayos_orchestrator.integrations import classes
    from tanayos_core.models import ChatMessage

    class Hook:
        @staticmethod
        async def handle_chat(orch, req, decision):
            if "remember" in req.message:
                return ChatMessage(conversation_id=req.conversation_id, role="assistant", content="noted",
                                   provider="system")
            return None

    monkeypatch.setattr(classes, "_later_hooks", lambda: [("memory", Hook)])
    assert say(cl, "remember that I prefer hints", "chat-class-cs373")["content"] == "noted"
    assert say(cl, "what is a decision tree", "chat-class-cs373")["provider"] == "gemini:test"


# ------------------------------------------------------------------ Claude runs in the class folder


def test_coding_request_runs_claude_in_class_folder(cl, sem):
    set_settings(cl)
    fake = cl.orch.agent_manager
    b = say(cl, "write a script for CS373 hw2 that plots the clusters", "chat-tanayos")
    assert b["moved"]["topic"] == "class-cs373" and b["route"]["intent"] == "coding_task"
    assert b["provider"] == "claude_code" and b["agent_id"], b
    a = fake.agents[b["agent_id"]]
    assert a.project_id == "class-cs373" and a.working_directory == str(sem / "CS373")
    assert CLAUDE_MD in fake.last_skill_context and "Never give final answers" in fake.last_skill_context
    assert "Never `git push`" in fake.last_skill_context
    task = cl.orch.db.get_task(a.task_id)
    assert task.project_id == "class-cs373"

    # one session per folder: the next request queues
    b2 = say(cl, "write a script for hw3 too", "chat-class-cs373")
    assert b2["agent_id"] is None and "queued at position 1" in b2["content"]

    # the agent finishes -> summary in the class chat, then the queued request starts
    from tanayos_orchestrator.integrations import classes_runs
    fake.agents[a.id] = a.model_copy(update={"status": AgentStatus.COMPLETED, "summary": "Wrote hw2/plot.py"})
    asyncio.run(classes_runs.on_event(cl.orch, Event(type="agent.completed", agent_id=a.id, project_id="class-cs373",
                                                     data={"summary": "Wrote hw2/plot.py"})))
    hist = cl.get("/api/chat/history", params={"conversation_id": "chat-class-cs373"}).json()
    contents = [m["content"] for m in hist]
    assert any("Claude finished in the **CS 373** folder" in t and "Wrote hw2/plot.py" in t for t in contents)
    assert any(t.startswith("Started Claude Code agent") for t in contents[-1:])
    assert classes_runs.queued("class-cs373") == 0


def test_external_session_blocks_class_run(cl, monkeypatch):
    from tanayos_orchestrator.integrations import classes_runs

    class P:
        pid = 4242
        started = "10:00"

    monkeypatch.setattr(classes_runs, "external_sessions", lambda orch, info: [P()])
    b = say(cl, "write a script for cs471 hw3")
    assert b["agent_id"] is None and "another Claude instance is already running" in b["content"]
    assert not cl.orch.agent_manager.agents


def test_risky_class_run_asks_and_button_confirms(cl):
    b = say(cl, "delete the old outputs folder in cs373", "chat-class-cs373")
    assert b["agent_id"] is None and b["suggested_command"].startswith("Start Claude in class-cs373: ")
    b2 = say(cl, "yes", "chat-class-cs373")
    assert b2["provider"] == "claude_code" and b2["agent_id"], b2


def test_class_without_folder_answers_instead(cl):
    cl.post("/api/integrations/classes", json={"code": "MA 265"})
    b = say(cl, "write a script for ma265 hw1")
    assert b["moved"]["topic"] == "class-ma265" and b["agent_id"] is None
    assert b["route"]["intent"] == "general_question" and b["provider"] == "gemini:test"
