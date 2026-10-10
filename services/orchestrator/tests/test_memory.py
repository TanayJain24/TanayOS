"""Memory integration: explicit capture via chat, automatic capture (fake local model), recall/injection, REST."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from tanayos_core.models import ChatMessage
from test_api import FakeAgentManager

from tanayos_orchestrator.integrations import memory, memory_capture as cap
from tanayos_orchestrator.integrations.memory_store import (
    CONTEXT_HEADER,
    MemoryError,
    MemoryStore,
    format_context,
    is_email_content,
    is_sensitive,
)

API = "/api/integrations/memory"


def say(c, text, conv="default"):
    r = c.post("/api/chat", json={"message": text, "conversation_id": conv})
    assert r.status_code == 200, r.text
    return r.json()


def orch_of(c):
    return c.app.state.orch


def items(c, **params):
    return c.get(API, params=params).json()["items"]


# ---------------------------------------------------------------- parsing

@pytest.mark.parametrize("msg,action,text,kind", [
    ("remember that I prefer pnpm over npm", "remember", "I prefer pnpm over npm", "preference"),
    ("Please remember: my advisor is Dr. Lee", "remember", "My advisor is Dr. Lee", "person"),
    ("from now on, keep answers short", "remember", "Keep answers short", "preference"),
    ("use bullet points from now on", "remember", "Use bullet points", "preference"),
    ("always run the tests before pushing", "remember", "Always run the tests before pushing", "preference"),
    ("never use emojis in commit messages", "remember", "Never use emojis in commit messages", "preference"),
    ("forget that I prefer pnpm", "forget", "I prefer pnpm", None),
    ("forget that", "forget", "", None),
    ("forget memory mem_0123abcdef", "forget_id", "mem_0123abcdef", None),
    ("restore memory mem_0123abcdef", "restore_id", "mem_0123abcdef", None),
    ("note that the staging site is on vercel", "remember", "The staging site is on vercel", "fact"),
])
def test_parse_commands(msg, action, text, kind):
    cmd = cap.parse_command(msg)
    assert cmd is not None and cmd.action == action and cmd.text == text
    if kind:
        assert cmd.kind == kind


@pytest.mark.parametrize("msg", [
    "remember to buy milk tomorrow",  # a reminder, not a memory
    "do you remember what I said about pnpm?",
    "never mind, fix the login bug",
    "always getting this error in pantheon",
    "what do you remember about me?",
    "fix the bug in the memory section",
    "/start demo always run tests",
    "note the bug in login",
    "forget it",
])
def test_parse_declines(msg):
    assert cap.parse_command(msg) is None


def test_secret_and_email_filters():
    assert is_sensitive("my password is hunter2")
    assert is_sensitive("my github token")
    assert is_sensitive("reach me at tanay@example.com")
    assert is_sensitive("card 4111 1111 1111 1111")
    assert not is_sensitive("never commit api keys")
    assert not is_sensitive("due 2026-10-12, I like pnpm")
    assert is_email_content("the email from my professor says the exam moved")
    assert is_email_content("From: bob\nSubject: hi")
    assert not is_email_content("I prefer short emails")


# ---------------------------------------------------------------- store

def test_store_crud_validation_and_recall(tmp_path):
    st = MemoryStore(tmp_path / "m.sqlite")
    a = st.add("I prefer pnpm over npm", kind="preference", pinned=True)
    b = st.add("Pantheon deploys to Vercel", scope="project:pantheon", kind="fact")
    st.add("Racing sim uses Unity", scope="project:racing", kind="fact")
    with pytest.raises(MemoryError):
        st.add("x" * 201)
    with pytest.raises(MemoryError):
        st.add("my password is hunter2")
    with pytest.raises(MemoryError):
        st.add("fine", scope="bogus")
    assert st.update(b["id"], text="Pantheon deploys to Vercel previews")["text"] == "Pantheon deploys to Vercel previews"
    assert st.update("mem_missing", text="x") is None
    got = st.recall(["project:pantheon", "global"], "how do we deploy to vercel?")
    assert [i["id"] for i in got] == [a["id"], b["id"]]  # pinned first; other project's items excluded
    assert st.list(q="vercel")[0]["id"] == b["id"]
    assert st.clear_scope("project:racing") == 1
    assert st.delete(a["id"]) and not st.delete(a["id"])
    assert st.settings() == {"auto_capture": True}
    assert st.update_settings(auto_capture=False) == {"auto_capture": False}


def test_recall_scoring_prefers_relevant_and_recent(tmp_path):
    st = MemoryStore(tmp_path / "m.sqlite")
    old = st.add("I like tailwind for styling", kind="preference")
    st.conn.execute("UPDATE memory_items SET created_at=? WHERE id=?",
                    ((datetime.now(timezone.utc) - timedelta(days=120)).isoformat(), old["id"]))
    new = st.add("I study at Purdue", kind="fact")
    assert st.recall(["global"], "")[0]["id"] == new["id"]  # recency
    assert st.recall(["global"], "tailwind styling question")[0]["id"] == old["id"]  # keyword overlap


def test_format_context_caps_lines_and_chars():
    many = [{"text": f"Fact number {i} " + "y" * 60} for i in range(40)]
    text = format_context([("About you", many)])
    lines = [l for l in text.splitlines() if l.startswith("- ")]
    assert text.startswith(CONTEXT_HEADER)
    assert len(lines) <= 12 and len(text) <= 1200
    assert format_context([("About you", [])]) == ""


# ---------------------------------------------------------------- chat capture

def test_explicit_remember_reply_undo_and_restore(client):
    r = say(client, "remember that I prefer pnpm over npm")
    assert r["content"].startswith("Got it — I'll remember: “I prefer pnpm over npm”")
    assert r["suggested_label"] == "Undo" and r["suggested_command"].startswith("forget memory mem_")
    assert r["route"] is None  # no "needs confirmation" glow for an Undo button
    [it] = items(client)
    assert it["scope"] == "global" and it["kind"] == "preference" and it["origin"] == "explicit"
    # duplicate
    assert "already remember" in say(client, "remember that I prefer pnpm over npm")["content"]
    # undo -> restore
    u = say(client, r["suggested_command"])
    assert "forgot" in u["content"] and u["suggested_command"].startswith("restore memory ")
    assert items(client) == []
    say(client, u["suggested_command"])
    assert [i["text"] for i in items(client)] == ["I prefer pnpm over npm"]


def test_preferences_are_pinned_and_scoped_to_project_chat(client):
    orch = orch_of(client)
    conv = orch.db.ensure_topic_chat("demo", "Demo")
    r = say(client, "always run the tests before pushing", conv)
    assert "for Demo" in r["content"]
    [it] = items(client)
    assert it["scope"] == "project:demo" and it["pinned"] is True
    # personal facts said in a project chat are about the user
    say(client, "remember that I'm a junior at Purdue", conv)
    assert {i["scope"] for i in items(client)} == {"project:demo", "global"}
    # a named project wins
    say(client, "remember that for plain we deploy with docker")
    assert any(i["scope"] == "project:plain" for i in items(client))


def test_forget_best_match_and_forget_that(client):
    say(client, "remember that my favorite editor is Zed")
    say(client, "remember that the demo repo uses python 3.12")
    r = say(client, "forget that my favorite editor is zed")
    assert "forgot" in r["content"].lower()
    assert [i["text"] for i in items(client)] == ["The demo repo uses python 3.12"]
    r = say(client, "forget that")  # the latest thing remembered in this chat
    assert "forgot" in r["content"].lower() and items(client) == []
    assert "don't have a memory" in say(client, "forget that I like cats")["content"]


def test_refuses_secrets_and_email_content(client):
    r = say(client, "remember that my bank account is 123456789012")
    assert "won't keep passwords" in r["content"]
    assert items(client) == []
    # (the gmail integration may claim email-ish messages first; memory itself must refuse too)
    orch = orch_of(client)

    class Req:
        message = "remember that the email from my professor says the exam moved to friday"
        conversation_id = "chat-general"

    r = asyncio.run(memory.handle_chat(orch, Req(), None))
    assert "don't store anything from emails" in r.content
    assert items(client) == []


# ---------------------------------------------------------------- automatic capture

class FakeProvider:
    def __init__(self, items):
        self.items = items
        self.calls = []

    async def classify_messages(self, messages, schema, *, timeout=None):
        self.calls.append(messages)
        return {"items": self.items}


def _seed(orch, conv, texts):
    for t in texts:
        orch.db.save_chat(ChatMessage(conversation_id=conv, role="user", content=t))


def test_auto_capture_every_ten_messages_strict_filters(client, monkeypatch):
    orch = orch_of(client)
    store = memory.store_for(orch)
    conv = orch.db.ensure_topic_chat("demo", "Demo")
    texts = ["i prefer tailwind over css modules for the demo ui", "my password is hunter2",
             "From: prof\nSubject: exam\nthe exam moved"] + [f"fix bug {i}" for i in range(7)]
    _seed(orch, conv, texts)
    fake = FakeProvider([
        {"text": "I prefer tailwind over CSS modules", "kind": "preference", "scope": "topic", "confidence": 0.9},
        {"text": "My password is hunter2", "kind": "fact", "scope": "user", "confidence": 0.99},  # secret
        {"text": "The exam moved per the email", "kind": "fact", "scope": "user", "confidence": 0.9},  # email
        {"text": "I own a sailboat in Monaco", "kind": "fact", "scope": "user", "confidence": 0.9},  # not said
    ])
    monkeypatch.setattr(cap, "provider_for", lambda o: fake)

    async def run():
        out = []
        for _ in range(10):
            out += await cap.note_user_message(orch, store, conv)
        return out

    stored = asyncio.run(run())
    assert len(fake.calls) == 1  # once per 10 messages
    prompt = fake.calls[0][1]["content"]
    assert "hunter2" not in prompt and "Subject:" not in prompt  # never mined
    assert [s["text"] for s in stored] == ["I prefer tailwind over CSS modules"]
    s = stored[0]
    assert s["scope"] == "project:demo" and s["origin"] == "auto" and not s["pinned"] and not s["reviewed"]
    # duplicates of existing memories are dropped next round
    stored = asyncio.run(run())
    assert stored == []


def test_auto_capture_respects_toggle(client, monkeypatch):
    orch = orch_of(client)
    fake = FakeProvider([{"text": "I like rust", "kind": "preference", "scope": "user", "confidence": 0.9}])
    monkeypatch.setattr(cap, "provider_for", lambda o: fake)
    assert client.put(f"{API}/settings", json={"auto_capture": False}).json() == {"auto_capture": False}
    store = memory.store_for(orch)
    _seed(orch, "default", ["i like rust"] * 10)

    async def run():
        for _ in range(12):
            await cap.note_user_message(orch, store, "default")

    asyncio.run(run())
    assert fake.calls == []


def test_auto_capture_survives_model_failure(client, monkeypatch):
    orch = orch_of(client)

    class Broken:
        async def classify_messages(self, *a, **k):
            raise RuntimeError("ollama down")

    monkeypatch.setattr(cap, "provider_for", lambda o: Broken())
    _seed(orch, "default", ["hello"] * 10)
    assert asyncio.run(cap.auto_capture(orch, memory.store_for(orch), "default", "general")) == []


# ---------------------------------------------------------------- recall / injection

def test_context_block_scoped_and_touches_last_used(client):
    orch = orch_of(client)
    store = memory.store_for(orch)
    a = store.add("I prefer concise answers", kind="preference", pinned=True)
    store.add("Demo uses pytest with -q", scope="project:demo", kind="workflow")
    store.add("Plain is a static site", scope="project:plain")
    text = memory.context(orch, project="demo", topic="demo", message="how do I run pytest?")
    assert text.startswith(CONTEXT_HEADER)
    assert "About you:\n- I prefer concise answers" in text
    assert "This project (Demo):\n- Demo uses pytest with -q" in text
    assert "static site" not in text
    assert store.get(a["id"])["last_used_at"] is not None
    assert memory.context(orch, project=None, topic=None, message="hi").count("- ") == 1  # global only


def test_context_reaches_local_answers_and_claude_runs(client, monkeypatch):
    orch = orch_of(client)
    memory.store_for(orch).add("I prefer pnpm over npm", kind="preference", pinned=True)
    seen = {}

    class Answerer:
        async def answer(self, message, decision, attachments=None, context=None):
            seen["context"] = context

            class R:
                text, provider = "ok", "fake"
            return R()

    monkeypatch.setattr(orch, "answerer", Answerer())
    say(client, "what's a good name for a cat?")
    assert "I prefer pnpm over npm" in seen["context"]

    fam = FakeAgentManager(orch.bus)
    monkeypatch.setattr(orch, "agent_manager", fam)
    asyncio.run(orch.start_agent(orch.project_config("demo"), "fix the thing"))
    assert "I prefer pnpm over npm" in fam.last_skill_context


# ---------------------------------------------------------------- REST

def test_rest_endpoints(client):
    r = client.post(API, json={"text": "I live in West Lafayette", "kind": "fact"})
    assert r.status_code == 200
    mid = r.json()["id"]
    assert client.post(API, json={"text": "my password is x1"}).status_code == 400
    assert client.post(API, json={"text": "ok", "scope": "nope"}).status_code == 400
    client.post(API, json={"text": "Demo needs node 20", "scope": "project:demo", "kind": "workflow"})
    body = client.get(API).json()
    assert body["count"] == 2 and body["settings"] == {"auto_capture": True}
    labels = {s["scope"]: s["label"] for s in body["scopes"]}
    assert labels["global"] == "You" and labels["project:demo"] == "Demo"
    assert [i["text"] for i in items(client, q="node")] == ["Demo needs node 20"]
    assert [i["text"] for i in items(client, scope="global")] == ["I live in West Lafayette"]
    p = client.patch(f"{API}/{mid}", json={"text": "I live in Lafayette, IN", "kind": "fact"})
    assert p.status_code == 200 and p.json()["text"] == "I live in Lafayette, IN"
    assert client.patch(f"{API}/{mid}", json={"text": ""}).status_code == 400
    assert client.patch(f"{API}/mem_nope", json={"text": "x"}).status_code == 404
    assert client.put(f"{API}/{mid}/pin", json={"pinned": True}).json()["pinned"] is True
    ex = client.get(f"{API}/export")
    assert "attachment" in ex.headers["content-disposition"] and len(ex.json()["items"]) == 2
    assert client.delete(API, params={"scope": "project:demo"}).json()["deleted"] == 1
    assert client.delete(f"{API}/{mid}").json()["deleted"] is True
    assert client.delete(f"{API}/{mid}").status_code == 404
    assert client.get(API).json()["count"] == 0


def test_doctor_reports_store(client):
    [res] = memory.doctor(orch_of(client))
    assert res["ok"] and "automatic capture on" in res["detail"]
