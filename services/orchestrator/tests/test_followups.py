"""Conversation-aware routing: the user's real failing chat log, follow-ups ("yes implement that"), corrections,
router history scoped to the current conversation. The local model is a fake that reproduces the bad answers
qwen gave in the real log; agents are the in-memory FakeAgentManager (no real Claude ever runs)."""
import json
import subprocess

import httpx
import pytest
from fastapi.testclient import TestClient

from tanayos_core.models import ChatMessage, RouterDecision
from test_api import FakeAgentManager

M1 = ("on tanayos i like the bottom bar with agents tasks models but could u just put that on the left instead "
      "same exact style tho")
M2 = "idk figure it out and code it up"
M3 = ("for tanayos move the bottom bar to the left hand side the one which has agents tasks models files and "
      "activity and settings")
M4 = "yes implement that, i dont need a plan first, its pretty straightforward"
M5 = "no no thats for tanay os moving the bottom bar to the left hand side"
PLAN = "Plan:\n1. Move BottomBar into a left Sidebar component\n2. Keep the same styles"

# what qwen3:4b-instruct answered in the real log (wrong on purpose)
BAD_LLM = {
    M1: {"intent": "file_organization", "project": "tanayos"},
    M2: {"intent": "research", "project": "none"},
    M3: {"intent": "file_organization", "project": "tanayos"},
    M4: {"intent": "coding_task", "project": "racing-generations"},
    M5: {"intent": "file_organization", "project": "tanayos"},
}


def _repo(path):
    path.mkdir()
    g = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(g + ["init", "-q"], cwd=path, check=True)
    (path / "f.txt").write_text("x")
    subprocess.run(g + ["add", "."], cwd=path, check=True)
    subprocess.run(g + ["commit", "-q", "-m", "init"], cwd=path, check=True)
    return path


@pytest.fixture()
def fu(env, tmp_path):
    for pid, name, aliases in [
        ("tanayos", "TanayOS", ["tanayos", "tanay os", "this app", "dashboard"]),
        ("racing-generations", "Racing Generations", ["racing generations", "generations", "rewards"]),
        ("racing-ai", "Racing AI", ["racing", "racing ai", "evo", "sim"]),
    ]:
        repo = _repo(tmp_path / f"repo-{pid}")
        (env["projects"] / f"{pid}.yaml").write_text(json.dumps(
            {"id": pid, "name": name, "path": str(repo), "aliases": aliases}))

    from tanayos_orchestrator.app import app
    from tanayos_router import OllamaProvider, Settings, build_router

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        last = body["messages"][-1]["content"]
        reply = BAD_LLM.get(last, {"intent": "general_question", "project": "none"})
        return httpx.Response(200, json={"message": {"role": "assistant", "content": json.dumps(reply)},
                                         "prompt_eval_count": 10, "eval_count": 5})

    with TestClient(app) as c:
        orch = c.app.state.orch
        settings = Settings(ollama_host="http://ollama.test:11434", data_dir=tmp_path / "rd")
        orch.router = build_router(settings, provider=OllamaProvider(settings, transport=httpx.MockTransport(handler)))
        orch.agent_manager = FakeAgentManager(orch.bus)
        c.seen = seen
        c.fake = orch.agent_manager
        yield c


def say(c, msg, conv="default"):
    r = c.post("/api/chat", json={"message": msg, "conversation_id": conv})
    assert r.status_code == 200, r.text
    return r.json()


def seed(c, conv, *msgs):
    for m in msgs:
        c.app.state.orch.db.save_chat(m.model_copy(update={"conversation_id": conv}))


def user(text, intent, project, by="llm"):
    return ChatMessage(role="user", content=text,
                       route=RouterDecision(intent=intent, project=project, decided_by=by, confidence=0.7))


def plan_reply(project="tanayos", text=PLAN):
    return ChatMessage(role="assistant", content=text, provider="ollama:qwen3:4b-instruct",
                       route=RouterDecision(intent="file_organization", project=project, agent="local",
                                            decided_by="llm"))


def started_prompt(c, agent_id):
    return c.fake.agents[agent_id].task


def test_real_log_sequence(fu):
    b1 = say(fu, M1)
    assert b1["route"]["intent"] == "coding_task" and b1["route"]["project"] == "tanayos", b1
    assert b1["route"]["decided_by"] == "rules" and b1["agent_id"], b1  # confident -> started, no plan
    assert "bottom bar" in started_prompt(fu, b1["agent_id"])
    # typed in the legacy "default" chat (= General), names TanayOS -> filed into the TanayOS chat (the UI follows)
    assert b1["moved"]["from_conversation_id"] == "chat-general" and b1["moved"]["topic"] == "tanayos"
    conv = b1["conversation_id"]
    assert conv == b1["moved"]["to_conversation_id"] == "chat-tanayos"

    b2 = say(fu, M2, conv)  # follow-up to #1, which is already running -> no duplicate agent
    assert b2["route"]["intent"] == "coding_task" and b2["route"]["project"] == "tanayos", b2
    assert b2["agent_id"] == b1["agent_id"] and "Already on it" in b2["content"]

    b3 = say(fu, M3, conv)
    assert b3["route"]["intent"] == "coding_task" and b3["route"]["project"] == "tanayos", b3

    b4 = say(fu, M4, conv)
    assert b4["route"]["intent"] == "coding_task" and b4["route"]["project"] == "tanayos", b4
    assert b4["route"]["reason"].startswith("follow-up to previous request")

    b5 = say(fu, M5, conv)
    assert all(b["conversation_id"] == conv and not b.get("moved") for b in (b2, b3, b4, b5))
    assert b5["route"]["intent"] == "coding_task" and b5["route"]["project"] == "tanayos", b5

    assert all(a.project_id == "tanayos" for a in fu.fake.agents.values())
    assert not any(t["project_id"] == "racing-generations" for t in fu.get("/api/tasks").json())
    # none of these went to the local model's planner, and #1/#3 never even reached the LLM
    asked = [b["messages"][-1]["content"] for b in fu.seen]
    assert M1 not in asked and M3 not in asked and M4 not in asked


def test_code_it_up_after_plan_starts_with_plan(fu):
    seed(fu, "s1", user(M1, "file_organization", "tanayos"), plan_reply())
    b = say(fu, M2, "s1")
    assert b["route"]["intent"] == "coding_task" and b["route"]["project"] == "tanayos", b
    assert b["route"]["decided_by"] == "rules" and b["agent_id"], b
    p = started_prompt(fu, b["agent_id"])
    assert M1 in p and "## Plan discussed in chat (use as guidance, verify against the real code)" in p
    assert "Move BottomBar into a left Sidebar" in p and f"Follow-up from user: {M2}" in p


def test_yes_implement_that_uses_previous_project_not_llm_guess(fu):
    seed(fu, "s2", user(M3, "file_organization", "tanayos"), plan_reply())
    b = say(fu, M4, "s2")
    assert b["route"]["intent"] == "coding_task" and b["route"]["project"] == "tanayos", b
    assert b["agent_id"] and fu.fake.agents[b["agent_id"]].project_id == "tanayos"
    p = started_prompt(fu, b["agent_id"])
    assert "move the bottom bar to the left hand side" in p and "Follow-up from user: yes implement that" in p
    assert not fu.seen  # deterministic: the LLM (which said racing-generations) was never asked


def test_correction_after_wrong_project(fu):
    import asyncio

    orch = fu.app.state.orch
    wrong = asyncio.run(fu.fake.start(project=orch.project_config("racing-generations"), prompt=M4))
    seed(fu, "s3", user(M3, "file_organization", "tanayos"), plan_reply(),
         user(M4, "coding_task", "racing-generations"),
         ChatMessage(role="assistant", content="Started agent", agent_id=wrong.id, provider="claude_code",
                     route=RouterDecision(intent="coding_task", project="racing-generations", agent="claude_code")))
    b = say(fu, M5, "s3")
    assert b["route"]["intent"] == "coding_task" and b["route"]["project"] == "tanayos", b
    assert b["agent_id"] and b["agent_id"] != wrong.id
    p = started_prompt(fu, b["agent_id"])
    assert M3 in p and PLAN.splitlines()[1] in p and M5 in p
    assert wrong.id in b["content"]  # tells the user the wrong-project agent is still running


def test_yes_runs_suggested_command(fu):
    seed(fu, "s4", user("the tanayos header looks weird", "coding_task", "tanayos"),
         ChatMessage(role="assistant", content="Start Claude on it?", suggested_command="/start tanayos fix the header",
                     suggested_label="Start Claude on TanayOS",
                     route=RouterDecision(intent="coding_task", project="tanayos", decided_by="llm")))
    b = say(fu, "yeah do it", "s4")
    assert b["agent_id"] and started_prompt(fu, b["agent_id"]) == "fix the header"
    assert b["route"]["project"] == "tanayos" and b["route"]["reason"] == "follow-up: ran the suggested command"


def test_yes_after_status_question_is_not_a_coding_task(fu):
    seed(fu, "s5", user("what's the status of tanayos", "system_query", "tanayos", by="rules"),
         ChatMessage(role="assistant", content="**TanayOS** — ACTIVE", provider="system"))
    b = say(fu, "yes", "s5")
    assert b["route"]["intent"] != "coding_task" and not b["agent_id"]
    assert not fu.fake.agents


def test_router_history_is_current_conversation_only(fu):
    say(fu, "what is the capital of peru", "other")
    seed(fu, "cur", user("how does the reward function in racing generations work?", "simple_question",
                         "racing-generations"),
         ChatMessage(role="assistant", content="It sums progress and penalties. " + "x" * 400, provider="ollama:q",
                     route=RouterDecision(intent="simple_question", project="racing-generations")))
    fu.seen.clear()
    say(fu, "hmm and what about speed", "cur")
    msgs = fu.seen[-1]["messages"]
    # fixed prefix (system + 3 few-shot pairs) stays first so Ollama's prompt cache still covers it
    assert msgs[0]["role"] == "system" and [m["role"] for m in msgs[1:7]] == ["user", "assistant"] * 3
    assert msgs[7] == {"role": "system",
                       "content": "Earlier conversation (resolve references like 'that', 'it', 'yes' using it):"}
    hist = [m["content"] for m in msgs[8:-2]]
    assert hist[0].startswith("how does the reward function") and len(hist[1]) <= 200
    assert not any("peru" in m["content"] for m in msgs)
    assert msgs[-1] == {"role": "user", "content": "hmm and what about speed"}


@pytest.mark.parametrize("message,intent,project", [
    ("sort my downloads into folders", "file_organization", None),
    ("move the summary function to utils in racing ai", "coding_task", "racing-ai"),
])
def test_other_routes_unchanged(fu, message, intent, project):
    b = say(fu, message, "x")
    assert b["route"]["intent"] == intent and b["route"]["project"] == project, b


# ------------------------------------------------------------------ conversations

def test_conversations_one_chat_per_topic(fu):
    c = fu
    conv = c.post("/api/conversations").json()  # no topic -> General's one chat
    assert conv["id"] == "chat-general" and conv["title"] == "General" and conv["message_count"] == 0
    assert set(conv) == {"id", "title", "created_at", "updated_at", "message_count", "topic", "canonical"}
    assert conv["topic"] == "general" and conv["canonical"] is True
    assert c.post("/api/conversations", json={"title": "x"}).json()["id"] == "chat-general"  # never a second one

    say(c, "Can you explain how a router decides intents?", conv["id"])  # names no project -> stays
    say(c, "and another thing", conv["id"])
    got = c.get(f"/api/conversations/{conv['id']}").json()
    assert got["title"] == "General" and got["message_count"] == 4  # canonical chats aren't auto-titled

    say(c, "/projects")  # legacy "default" conversation id -> General's chat
    lst = c.get("/api/conversations").json()
    assert [x["id"] for x in lst] == ["chat-general"] and lst[0]["message_count"] == 6

    assert c.patch("/api/conversations/chat-general", json={"title": "Router notes"}).status_code == 400
    assert c.patch("/api/conversations/chat-general", json={"topic": "tanayos"}).status_code == 400
    assert c.patch("/api/conversations/nope", json={"title": "x"}).status_code == 404

    assert c.delete("/api/conversations/chat-general").status_code == 400  # canonical: clear instead
    r = c.post("/api/conversations/chat-general/clear")
    assert r.status_code == 200 and r.json()["cleared"] == 6 and r.json()["message_count"] == 0
    assert r.json()["id"] == "chat-general"
    assert c.get("/api/chat/history", params={"conversation_id": "chat-general"}).json() == []
    assert c.post("/api/conversations/nope/clear").status_code == 404
    assert c.delete("/api/conversations/nope").status_code == 404


def test_title_cleaning():
    from tanayos_orchestrator.chat import conversation_title

    assert conversation_title("can you fix the login bug in pantheon please?") == "Fix the login bug in pantheon"
    assert conversation_title("hey, could u move the sidebar?") == "Move the sidebar"
    assert conversation_title("   ") == "New chat"
    assert conversation_title("what's 2+2?") == "What's 2+2"


def test_unprompted_messages_go_to_origin_conversation(fu):
    import asyncio

    orch = fu.app.state.orch
    a = fu.post("/api/conversations").json()["id"]
    started = say(fu, "for tanayos move the bottom bar to the left", a)
    assert started["agent_id"]
    topic_chat = started["conversation_id"]  # filed into the TanayOS topic chat, and the run started from there
    assert started["moved"]["to_conversation_id"] == topic_chat == "chat-tanayos" != a
    say(fu, "who won the 2018 world cup", a)  # General is now the most recently updated

    cfg = orch.project_config("tanayos")
    st = orch.ship.state(cfg)
    assert st.agent_id == started["agent_id"]
    asyncio.run(orch.ship._chat("tanayos", "TanayOS is ready to push"))
    hist = fu.get("/api/chat/history", params={"conversation_id": topic_chat}).json()
    assert hist[-1]["content"] == "TanayOS is ready to push"
    assert all(m["content"] != "TanayOS is ready to push" for m in
               fu.get("/api/chat/history", params={"conversation_id": a}).json())

    st.agent_id, st.task_id = "agent-unknown", None  # no origin -> the project's topic chat
    asyncio.run(orch.ship._chat("tanayos", "orphan summary"))
    hist = fu.get("/api/chat/history", params={"conversation_id": topic_chat}).json()
    assert hist[-1]["content"] == "orphan summary"
    asyncio.run(orch.ship._chat("racing-ai", "never chatted about"))  # created on demand
    assert fu.get("/api/chat/history", params={"conversation_id": "chat-racing-ai"}).json()[-1]["content"] == \
        "never chatted about"


def test_site_down_message_starts_dev_server_not_claude(tmp_path, monkeypatch):
    """'pantheon localhost isnt working refresh it' -> TanayOS ensures the dev server; no Claude agent."""
    import tanayos_orchestrator.chat as chat_mod
    from tanayos_router.rules import is_site_action
    assert is_site_action("pantheon localhost isnt working refresh it")
    assert not is_site_action("pantheon login page has an error on localhost")
    assert chat_mod.is_site_action is is_site_action
