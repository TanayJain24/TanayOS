"""Topic chats (docs/CONTRACTS.md "Topic chats"): migration, sticky routing inside a project chat, placement
(move / suggest_move / stay), topics CRUD, /chat/move (Undo). Fake LLM + FakeAgentManager; no real Claude."""
import json
import sqlite3

import test_followups
from test_followups import fu, say  # noqa: F401  (fixture)


def new_chat(c, topic=None, title=None):
    body = {k: v for k, v in {"topic": topic, "title": title}.items() if v is not None}
    r = c.post("/api/conversations", json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def history(c, conv):
    return c.get("/api/chat/history", params={"conversation_id": conv}).json()


# ------------------------------------------------------------------ migration

OLD_SCHEMA = """
CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL, config TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ACTIVE', description TEXT NOT NULL DEFAULT '',
    description_override INTEGER NOT NULL DEFAULT 0, last_activity TEXT, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL);
CREATE TABLE chat_messages (id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, role TEXT NOT NULL,
    content TEXT NOT NULL, created_at TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT 'New chat',
    titled INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
"""


def _old_db(path):
    con = sqlite3.connect(path)
    con.executescript(OLD_SCHEMA)
    for pid in ("pantheon", "racing-ai"):
        con.execute("INSERT INTO projects VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (pid, pid, "/x", "{}", "ACTIVE", "", 0, None, "2026-01-01", "2026-01-01"))
    n = 0

    def msg(conv, role, project, intent="coding_task"):
        nonlocal n
        n += 1
        route = {"intent": intent, "project": project} if project is not None or role == "user" else None
        data = {"id": f"m{n}", "conversation_id": conv, "role": role, "content": "x",
                "created_at": f"2026-01-01T00:00:{n:02d}+00:00", "route": route}
        con.execute("INSERT INTO chat_messages VALUES (?,?,?,?,?,?)",
                    (f"m{n}", conv, role, "x", data["created_at"], json.dumps(data)))

    msg("p", "user", "pantheon"); msg("p", "assistant", "racing-ai"); msg("p", "user", "pantheon")  # noqa: E702
    msg("p", "user", "racing-ai")                                          # 2 pantheon vs 1 racing-ai
    msg("tie", "user", "pantheon"); msg("tie", "user", "racing-ai")        # noqa: E702  tie -> general
    msg("gen", "user", None, "general_question")                           # no project -> general
    msg("gone", "user", "deleted-project")                                 # unknown project -> general
    msg("default", "user", "racing-ai")                                    # legacy, no conversations row
    con.execute("INSERT INTO conversations VALUES ('p','Pantheon stuff',1,'2026-01-01','2026-01-01')")
    con.commit()
    con.close()


def test_migration_assigns_topics_then_merges_into_one_chat_per_topic(tmp_path):
    from tanayos_orchestrator.db import Database

    path = tmp_path / "old.db"
    _old_db(path)
    db = Database(path)
    convs = {c["id"]: (c["topic"], c["message_count"], c["canonical"]) for c in db.list_conversations()}
    # topics_v1 filed p -> pantheon, default -> racing-ai, the rest -> general; then each topic became one chat
    assert convs == {"chat-pantheon": ("pantheon", 4, True), "chat-general": ("general", 4, True),
                     "chat-racing-ai": ("racing-ai", 1, True)}
    assert db.get_conversation("chat-pantheon")["title"] == "pantheon"  # = the topic (project name) title
    assert db.get_conversation("chat-general")["title"] == "General"
    assert [m.id for m in db.chat_history("chat-general")] == ["m5", "m6", "m7", "m8"]  # created_at order kept
    assert all(m.conversation_id == "chat-pantheon" for m in db.chat_history("chat-pantheon"))
    for old, canon in {"p": "chat-pantheon", "tie": "chat-general", "gen": "chat-general", "gone": "chat-general",
                       "default": "chat-racing-ai"}.items():
        assert db.resolve_conversation(old) == canon
    db.close()

    db = Database(path)  # a restart neither fails nor changes anything
    assert {c["id"]: (c["topic"], c["message_count"], c["canonical"]) for c in db.list_conversations()} == convs
    db.close()


def _topics_era_db(path):
    """A DB as the multi-chat topic folders left it: several chats per topic, origins, an auto-filed chat."""
    from tanayos_core.models import ChatMessage
    from tanayos_orchestrator.db import ONE_CHAT_MIGRATION, Database

    db = Database(path)
    db.execute("DELETE FROM meta WHERE key=?", (ONE_CHAT_MIGRATION,))
    db.create_topic("topic-school", "School")
    db.create_conversation("conv-a", "Pantheon login", "pantheon")
    db.create_conversation("conv-b", "Pantheon", "pantheon", auto_created=True)
    db.create_conversation("conv-c", "Homework", "topic-school")
    db.create_conversation("conv-empty", "New chat", "general")
    t = "2026-01-01T00:00:%02d+00:00"
    order = [("conv-b", 1), ("conv-a", 2), ("conv-b", 3), ("conv-a", 4), ("conv-c", 5), ("default", 6)]
    for conv, i in order:
        db.save_chat(ChatMessage(id=f"m{i}", conversation_id=conv, role="user", content=f"msg {i}", created_at=t % i))
    db.set_origin("agent-1", "conv-a")
    db.set_origin("task-1", "conv-b")
    db.set_origin("agent-2", "default")
    db.close()


def test_one_chat_migration_repoints_origins_and_is_idempotent(tmp_path):
    from tanayos_orchestrator.db import Database

    path = tmp_path / "t.db"
    _topics_era_db(path)
    db = Database(path)
    convs = {c["id"]: (c["topic"], c["title"], c["message_count"]) for c in db.list_conversations()}
    assert convs == {"chat-pantheon": ("pantheon", "pantheon", 4), "chat-topic-school": ("topic-school", "School", 1),
                     "chat-general": ("general", "General", 1)}
    assert [m.id for m in db.chat_history("chat-pantheon")] == ["m1", "m2", "m3", "m4"]
    assert db.origin_conversation("agent-1") == db.origin_conversation("task-1") == "chat-pantheon"
    assert db.origin_conversation("agent-2") == "chat-general"
    assert db.resolve_conversation("conv-empty") == "chat-general"  # empty chats are merged (dropped) too
    assert db.get_conversation("conv-a") is None
    assert list(tmp_path.glob("t.db.bak-onechat-*")), "the migration backs the DB up first"
    snapshot = (convs, [tuple(r) for r in db.query("SELECT * FROM chat_messages ORDER BY id")],
                [tuple(r) for r in db.query("SELECT old_id, conversation_id FROM conversation_aliases ORDER BY 1")])
    db.close()

    # forcing it to run again (meta row gone) is a no-op on already-canonical data
    from tanayos_orchestrator.db import ONE_CHAT_MIGRATION
    db = Database(path)
    db.execute("DELETE FROM meta WHERE key=?", (ONE_CHAT_MIGRATION,))
    db.close()
    db = Database(path)
    again = ({c["id"]: (c["topic"], c["title"], c["message_count"]) for c in db.list_conversations()},
             [tuple(r) for r in db.query("SELECT * FROM chat_messages ORDER BY id")],
             [tuple(r) for r in db.query("SELECT old_id, conversation_id FROM conversation_aliases ORDER BY 1")])
    assert again == snapshot


def test_old_conversation_ids_keep_working_over_the_api(fu):
    db = fu.app.state.orch.db
    db.execute("INSERT INTO conversation_aliases(old_id,conversation_id,created_at) VALUES ('conv-old','chat-tanayos','x')")
    b = say(fu, "for tanayos move the bottom bar to the left", "conv-old")  # an old client
    assert b["conversation_id"] == "chat-tanayos" and not b["moved"]
    assert [m["id"] for m in history(fu, "conv-old")] == [m["id"] for m in history(fu, "chat-tanayos")]
    assert fu.get("/api/conversations/conv-old").json()["id"] == "chat-tanayos"
    r = fu.post("/api/chat/move", json={"message_ids": [b["id"]], "to_conversation_id": "conv-old"})
    assert r.status_code == 200 and r.json()["moved"] == 0 and r.json()["to_conversation_id"] == "chat-tanayos"
    # an id nobody knows: POST /chat lands in General (never a stray second chat); GET 404s
    assert say(fu, "who won the 2018 world cup", "conv-never-seen")["conversation_id"] == "chat-general"
    assert fu.get("/api/conversations/conv-never-seen").status_code == 404
    assert fu.get("/api/conversations/chat-nope").status_code == 404
    assert fu.get("/api/conversations/chat-racing-ai").json()["canonical"] is True  # created on demand


def test_history_pagination(fu):
    from datetime import datetime, timedelta, timezone

    from tanayos_core.models import ChatMessage

    db = fu.app.state.orch.db
    cid = db.ensure_topic_chat("tanayos")
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(120):
        db.save_chat(ChatMessage(id=f"p{i:03d}", conversation_id=cid, role="user", content=str(i),
                                 created_at=t0 + timedelta(seconds=i)))
    page = fu.get("/api/chat/history", params={"conversation_id": cid, "paged": 1}).json()
    assert page["conversation_id"] == cid and page["has_more"] is True
    assert [m["id"] for m in page["messages"]] == [f"p{i:03d}" for i in range(70, 120)]  # newest 50, oldest first
    page2 = fu.get("/api/chat/history", params={"conversation_id": cid, "before": "p070"}).json()
    assert [m["id"] for m in page2["messages"]] == [f"p{i:03d}" for i in range(20, 70)] and page2["has_more"]
    page3 = fu.get("/api/chat/history", params={"conversation_id": cid, "before": "p020", "limit": 50}).json()
    assert [m["id"] for m in page3["messages"]] == [f"p{i:03d}" for i in range(20)] and page3["has_more"] is False
    ts = (t0 + timedelta(seconds=10)).isoformat().replace("+00:00", "Z")
    by_ts = fu.get("/api/chat/history", params={"conversation_id": cid, "before": ts, "limit": 5}).json()
    assert [m["id"] for m in by_ts["messages"]] == [f"p{i:03d}" for i in range(5, 10)] and by_ts["has_more"]
    assert fu.get("/api/chat/history", params={"conversation_id": cid, "before": "garbage"}).status_code == 422
    # legacy shape: a plain list (+ X-Has-More header)
    r = fu.get("/api/chat/history", params={"conversation_id": cid, "limit": 100})
    assert isinstance(r.json(), list) and len(r.json()) == 100 and r.headers["x-has-more"] == "1"
    assert r.headers["x-conversation-id"] == cid
    # router/follow-up history still reads the last few messages only
    assert [m.id for m in db.chat_history(cid, limit=3)] == ["p117", "p118", "p119"]


# ------------------------------------------------------------------ sticky routing + placement

def test_followup_in_project_chat_stays_on_project(fu):
    conv = new_chat(fu, "tanayos")
    b1 = say(fu, "for tanayos move the bottom bar to the left", conv)
    assert b1["route"]["project"] == "tanayos" and b1["conversation_id"] == conv and not b1["moved"]
    # names no project: before topic chats this lost TanayOS
    b2 = say(fu, "and make the buttons bigger too", conv)
    assert b2["route"]["intent"] == "coding_task" and b2["route"]["project"] == "tanayos", b2
    assert "queued" in b2["content"] and "TanayOS" in b2["content"]  # the first run still holds the folder
    assert b2["route"]["task_title"] == "Make the buttons bigger too"
    assert b2["conversation_id"] == conv and not b2["moved"] and not b2["suggest_move"]
    # "dashboard" is a TanayOS alias, but inside another project's chat it means that project's dashboard
    rg = new_chat(fu, "racing-generations")
    b3 = say(fu, "make the buttons on the dashboard bigger", rg)
    assert b3["route"]["project"] == "racing-generations" and b3["conversation_id"] == rg and not b3["moved"]


def test_unnamed_coding_request_in_project_chat(fu):
    conv = new_chat(fu, "racing-ai")
    b = say(fu, "fix the login bug", conv)
    assert b["route"]["intent"] == "coding_task" and b["route"]["project"] == "racing-ai", b
    assert b["agent_id"] and b["conversation_id"] == conv
    # the task/agent origin is this topic chat
    assert fu.app.state.orch.db.origin_conversation(b["agent_id"]) == conv


def test_explicit_other_project_moves_into_its_topic_chat(fu):
    src = new_chat(fu, "tanayos")
    say(fu, "for tanayos move the bottom bar to the left", src)
    b = say(fu, "move the summary function to utils in racing ai", src)
    assert b["route"]["project"] == "racing-ai"
    mv = b["moved"]
    assert mv["from_conversation_id"] == src and mv["topic"] == "racing-ai" and mv["reason"] == "mentions Racing AI"
    dest = b["conversation_id"]
    assert dest == mv["to_conversation_id"] == "chat-racing-ai" != src  # the target topic's one chat
    conv = fu.get(f"/api/conversations/{dest}").json()
    assert conv["topic"] == "racing-ai" and conv["title"] == "Racing AI" and conv["message_count"] == 2
    hist = history(fu, dest)
    assert [m["role"] for m in hist] == ["user", "assistant"] and hist[0]["content"].startswith("move the summary")
    assert all(m["conversation_id"] == dest for m in hist)
    assert len(history(fu, src)) == 2  # only the first exchange
    assert fu.app.state.orch.db.origin_conversation(b["agent_id"]) == dest  # summaries go to the topic chat

    # the next racing-ai message from anywhere goes to that same racing-ai chat
    other = new_chat(fu)
    b2 = say(fu, "fix the crash in racing ai", other)
    assert b2["conversation_id"] == dest and b2["moved"]["from_conversation_id"] == other


def test_moved_events_carry_destination(fu):
    from tanayos_core.models import Event

    seen: list[Event] = []
    bus = fu.app.state.orch.bus
    real = bus.publish

    async def grab(e):
        seen.append(e)
        await real(e)

    bus.publish = grab
    b = say(fu, "move the summary function to utils in racing ai", "default")
    chat_events = [e for e in seen if e.type == "chat.message"]
    assert [e.data["role"] for e in chat_events] == ["user", "assistant"]
    assert all(e.data["conversation_id"] == b["conversation_id"] != "default" for e in chat_events)
    assert chat_events[1].data["moved"]["to_conversation_id"] == b["conversation_id"]


def test_low_confidence_other_project_only_suggests(fu, monkeypatch):
    msg = "how do the reward weights interact here"
    monkeypatch.setitem(test_followups.BAD_LLM, msg, {"intent": "simple_question", "project": "racing-generations"})
    conv = new_chat(fu, "tanayos")
    b = say(fu, msg, conv)
    assert b["route"]["decided_by"] == "llm" and b["route"]["project"] == "racing-generations"
    assert b["conversation_id"] == conv and not b["moved"]
    assert b["suggest_move"] == {"topic": "racing-generations", "conversation_id": "chat-racing-generations",
                                 "label": "Move to Racing Generations"}
    assert len(history(fu, conv)) == 2


def test_general_question_in_project_chat_stays(fu):
    conv = new_chat(fu, "tanayos")
    say(fu, "for tanayos move the bottom bar to the left", conv)
    b = say(fu, "who won the 2018 world cup", conv)
    assert b["route"]["intent"] == "general_question" and b["route"]["project"] is None
    assert b["conversation_id"] == conv and not b["moved"] and not b["suggest_move"]
    b = say(fu, "what's 2+2", conv)
    assert b["conversation_id"] == conv and not b["moved"] and b["route"]["project"] is None


def test_status_question_in_project_chat_is_scoped(fu):
    conv = new_chat(fu, "tanayos")
    b = say(fu, "what's running", conv)
    assert b["route"]["intent"] == "system_query" and b["route"]["project"] == "tanayos"
    assert b["content"].startswith("**TanayOS**") and b["conversation_id"] == conv


# ------------------------------------------------------------------ /chat/move (Undo)

def test_chat_move_undo_moves_back_and_keeps_canonical_chats(fu):
    src = new_chat(fu, "tanayos")
    b = say(fu, "move the summary function to utils in racing ai", src)
    dest = b["conversation_id"]
    assert dest == "chat-racing-ai"
    ids = [m["id"] for m in history(fu, dest)]
    r = fu.post("/api/chat/move", json={"message_ids": ids, "to_conversation_id": src})
    assert r.status_code == 200 and r.json() == {"moved": 2, "removed_conversation_ids": [], "to_conversation_id": src}
    hist = history(fu, src)
    assert [m["id"] for m in hist] == ids and all(m["conversation_id"] == src for m in hist)
    assert fu.get(f"/api/conversations/{dest}").json()["message_count"] == 0  # the topic's chat stays (empty)
    # the run that message started now reports to the chat it was moved back to
    assert fu.app.state.orch.db.origin_conversation(b["agent_id"]) == src
    # moving again is a no-op; bad requests
    assert fu.post("/api/chat/move", json={"message_ids": ids, "to_conversation_id": src}).json()["moved"] == 0
    assert fu.post("/api/chat/move", json={"message_ids": [], "to_conversation_id": src}).status_code == 422
    assert fu.post("/api/chat/move", json={"message_ids": ids, "to_conversation_id": "nope"}).status_code == 404


def test_chat_move_between_topic_chats(fu):
    a, b = new_chat(fu), new_chat(fu, "racing-ai")
    say(fu, "who won the 2018 world cup", a)
    ids = [m["id"] for m in history(fu, a)]
    assert fu.post("/api/chat/move", json={"message_ids": ids, "to_conversation_id": b}).json() == \
        {"moved": 2, "removed_conversation_ids": [], "to_conversation_id": b}
    assert fu.get(f"/api/conversations/{a}").json()["message_count"] == 0


# ------------------------------------------------------------------ topics + conversations REST

def test_topics_crud(fu):
    topics = fu.get("/api/topics").json()
    ids = [t["id"] for t in topics]
    assert ids[0] == "general" and {"tanayos", "racing-ai", "demo"} <= set(ids)
    tan = next(t for t in topics if t["id"] == "tanayos")
    assert tan["kind"] == "project" and tan["title"] == "TanayOS" and tan["conversation_id"] == "chat-tanayos"
    assert tan["conversation_count"] == 1 and tan["message_count"] == 0 and tan["last_message_at"] is None
    assert all(t["conversation_id"] == f"chat-{t['id']}" for t in topics)
    assert fu.get("/api/conversations/chat-tanayos").json()["title"] == "TanayOS"  # each topic's chat exists

    r = fu.post("/api/topics", json={"title": "Classes & Homework"})
    assert r.status_code == 200
    t = r.json()
    assert t["id"] == "topic-classes-homework" and t["kind"] == "custom" and t["title"] == "Classes & Homework"
    assert t["conversation_id"] == "chat-topic-classes-homework" and t["conversation_count"] == 1
    assert fu.post("/api/topics", json={"title": "Classes & Homework"}).json()["id"] == "topic-classes-homework-2"
    assert fu.post("/api/topics", json={"title": "  "}).status_code == 422

    conv = new_chat(fu, t["id"])
    assert conv == t["conversation_id"]
    assert [c["id"] for c in fu.get("/api/conversations", params={"topic": t["id"]}).json()] == [conv]
    b = say(fu, "who won the 2018 world cup", conv)  # general question in a custom topic: stays
    assert b["conversation_id"] == conv and not b["moved"]
    got = next(x for x in fu.get("/api/topics").json() if x["id"] == t["id"])
    assert got["conversation_count"] == 1 and got["message_count"] == 2 and got["updated_at"]
    assert got["last_message_at"] and got["last_message_at"][:19] == b["created_at"][:19]

    assert fu.patch(f"/api/topics/{t['id']}", json={"title": "School"}).json()["title"] == "School"
    assert fu.get(f"/api/conversations/{conv}").json()["title"] == "School"  # chat title = topic title
    # renaming the custom topic's chat renames the topic
    assert fu.patch(f"/api/conversations/{conv}", json={"title": "Uni"}).json()["title"] == "Uni"
    assert next(x for x in fu.get("/api/topics").json() if x["id"] == t["id"])["title"] == "Uni"
    assert fu.patch("/api/topics/tanayos", json={"title": "x"}).status_code == 400
    assert fu.patch("/api/topics/general", json={"title": "x"}).status_code == 400
    assert fu.patch("/api/topics/topic-nope", json={"title": "x"}).status_code == 404
    assert fu.delete("/api/topics/tanayos").status_code == 400

    r = fu.delete(f"/api/topics/{t['id']}")  # deletes its chat and messages too (the UI confirms)
    assert r.status_code == 200 and r.json() == {"deleted": t["id"], "deleted_conversation_id": conv,
                                                 "deleted_messages": 2, "moved_to_general": 0}
    assert fu.get(f"/api/conversations/{conv}").status_code == 404
    assert history(fu, conv) == []
    assert t["id"] not in [x["id"] for x in fu.get("/api/topics").json()]
    assert fu.get("/api/conversations/chat-general").json()["message_count"] == 0  # nothing moved to General


def test_conversation_create_returns_the_topic_chat(fu):
    assert fu.post("/api/conversations", json={"topic": "nope"}).status_code == 422
    conv = new_chat(fu, "tanayos")
    assert conv == "chat-tanayos" and new_chat(fu, "tanayos", "Another one") == conv  # never a second chat
    got = fu.get(f"/api/conversations/{conv}").json()
    assert got["topic"] == "tanayos" and got["title"] == "TanayOS" and got["canonical"] is True
    assert len(fu.get("/api/conversations", params={"topic": "tanayos"}).json()) == 1
    assert fu.patch(f"/api/conversations/{conv}", json={"topic": "racing-ai"}).status_code == 400
    assert fu.patch(f"/api/conversations/{conv}", json={"topic": "tanayos"}).status_code == 200  # no-op
    assert fu.patch(f"/api/conversations/{conv}", json={"title": "Sim work"}).status_code == 400  # project chat
    assert fu.patch(f"/api/conversations/{conv}", json={}).status_code == 422
    assert fu.patch(f"/api/conversations/{conv}", json={"topic": "nope"}).status_code == 422
    assert fu.patch("/api/conversations/nope", json={"topic": "general"}).status_code == 404
    assert fu.delete(f"/api/conversations/{conv}").status_code == 400
    # a general chat: a racing-ai message moves out of it into racing-ai's chat
    b = say(fu, "fix the crash in racing ai", new_chat(fu))
    assert b["moved"] and b["conversation_id"] == "chat-racing-ai"


def test_slash_and_followups_never_move(fu):
    conv = new_chat(fu, "tanayos")
    b = say(fu, "/start racing-ai fix the crash", conv)
    assert b["conversation_id"] == conv and not b["moved"]


def test_yes_after_an_aside_runs_the_pending_suggestion(fu, monkeypatch):
    msg = "also the 3d race lags in racing ai"
    monkeypatch.setitem(test_followups.BAD_LLM, msg, {"intent": "coding_task", "project": "racing-ai"})
    conv = new_chat(fu, "racing-ai")
    b = say(fu, msg, conv)
    assert b["suggested_command"] == f"/start racing-ai {msg}" and not b["agent_id"]  # LLM guess -> asks first
    say(fu, "what's the capital of france", conv)  # an aside
    y = say(fu, "yes do it", conv)
    assert y["agent_id"] and fu.fake.agents[y["agent_id"]].project_id == "racing-ai"
    assert fu.fake.agents[y["agent_id"]].task == msg and y["conversation_id"] == conv


def test_refers_back_request_gets_earlier_chat_context():
    """'and do the same on the calendar page' carries the earlier request into Claude's prompt."""
    from tanayos_orchestrator.chat import _REFERS_BACK
    assert _REFERS_BACK.search("and do the same on the calendar page")
    assert not _REFERS_BACK.search("add a dark mode toggle to settings")
