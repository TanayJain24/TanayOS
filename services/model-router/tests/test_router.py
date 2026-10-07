from __future__ import annotations

import json

import httpx
import pytest

from conftest import down_transport, ollama_chat_response, run
from tanayos_router import OllamaProvider, build_router, match_projects

# (message, intent, project) with Ollama unavailable. Most are decided by rules; a few
# ambiguous ones exercise the fallback path.
CASES = [
    ("Fix the authentication bug in Pantheon", "coding_task", "pantheon"),
    ("what's currently running?", "system_query", None),
    ("how much claude have I used", "usage_query", None),
    ("what's the derivative of x^2 sin x", "general_question", None),
    ("tweak the reward weights in racing generations", "coding_task", "racing-generations"),
    ("what am I working on", "system_query", None),
    ("the opencv pipeline for iceberg detection keeps crashing, debug it", "coding_task", "rov"),
    ("fix the x18 thruster mapping", "coding_task", "rov"),
    ("Refactor the reality capture point cloud loader", "coding_task", "rov"),
    ("show me all agents", "system_query", None),
    # orchestrator integration: these must be system_query with Ollama down
    ("what agents are running?", "system_query", None),
    ("what's running", "system_query", None),
    ("show my agents", "system_query", None),
    ("what tasks are blocked", "system_query", None),
    ("what did claude do today", "system_query", None),
    ("what has claude been doing?", "system_query", None),
    ("what did the agents do today", "system_query", None),
    ("is claude still working on pantheon?", "system_query", "pantheon"),
    ("which agents are active", "system_query", None),
    ("anything blocked?", "system_query", None),
    ("what tasks are blocked in pantheon", "system_query", "pantheon"),
    ("am I close to my claude limit?", "usage_query", None),
    ("how many tokens did I burn today", "usage_query", None),
    ("/start pantheon add dark mode", "command", "pantheon"),
    ("/agents", "command", None),
    ("please add a dark mode toggle to the pantheon dashboard", "coding_task", "pantheon"),
    ("can you refactor the TanayOS router module", "coding_task", "tanayos"),
    ("write unit tests for the evo simulator", "coding_task", "racing-ai"),
    ("why is the login page broken in pantheon?", "coding_task", "pantheon"),
    ("Pantheon's drills page throws an error when loading", "coding_task", "pantheon"),
    ("start an agent on pantheon to fix the lessons page", "coding_task", "pantheon"),
    ("what's the status of rov", "system_query", "rov"),
    ("start the dev server for pantheon", "command", "pantheon"),
    ("stop all agents", "command", None),
    ("organize my downloads folder", "file_organization", None),
    ("who won the 2018 world cup", "general_question", None),  # fallback
    ("explain photosynthesis", "general_question", None),  # fallback
    ("how does the reward function in racing generations work?", "simple_question", "racing-generations"),  # fallback
]


@pytest.mark.parametrize("message,intent,project", CASES)
def test_routes_without_ollama(message, intent, project, settings, projects, down_provider):
    router = build_router(settings, provider=down_provider)
    d = run(router.route(message, projects))
    assert d.intent == intent, (message, d)
    assert d.project == project, (message, d)
    assert d.decided_by in ("rules", "fallback")


def test_coding_task_fields(settings, projects, down_provider):
    d = run(build_router(settings, provider=down_provider).route("Fix the authentication bug in Pantheon", projects))
    assert d.decided_by == "rules" and d.confidence >= 0.8
    assert d.requires_coding_agent is True
    assert d.agent == "claude_code"
    assert d.risk.value == "medium"
    assert d.tools == ["filesystem", "git", "terminal"]
    assert d.skills == ["pantheon", "git"]
    assert d.task_title == "Fix the authentication bug"


@pytest.mark.parametrize("message", [
    "delete the old branches in pantheon",
    "push pantheon to prod",
    "rotate the supabase credentials in pantheon",
    "please wipe the racing generations results folder",
])
def test_risky_is_high(message, settings, projects, down_provider):
    d = run(build_router(settings, provider=down_provider).route(message, projects))
    assert d.risk.value == "high", d


def test_project_alias_matching(projects):
    ids = lambda m: [x.project.id for x in match_projects(m, projects)]  # noqa: E731
    assert ids("tweak rewards in Racing Generations") == ["racing-generations", "racing-generations"]
    assert ids("racing sim physics") == ["racing-ai", "racing-ai"]
    assert ids("the X19 cameras") == ["rov"]
    assert ids("prefix the file") == []  # "pf" must not match inside words
    assert ids("simulation results") == []  # "sim" must be a whole word


def test_image_routes(settings, projects, down_provider):
    r = build_router(settings, provider=down_provider)
    d = run(r.route("what is this chart showing?", projects, has_image=True))
    assert d.intent == "image_question"
    d = run(r.route("fix this layout bug in pantheon", projects, has_image=True))
    assert d.intent == "coding_task" and d.project == "pantheon"


def _llm_transport(reply: dict | str, seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        return ollama_chat_response(reply)
    return httpx.MockTransport(handler)


def test_llm_used_for_ambiguous(settings, projects):
    seen: list = []
    provider = OllamaProvider(settings, transport=_llm_transport(
        {"intent": "simple_question", "project": "racing-ai", "confidence": 0.8,
         "reason": "question about sim physics", "task_title": ""}, seen))
    usage: list = []

    async def sink(u):
        usage.append(u)

    d = run(build_router(settings, provider=provider, usage_sink=sink).route(
        "the sim's car physics feel off at high speed", projects))
    assert d.decided_by == "llm" and d.intent == "simple_question" and d.project == "racing-ai"
    body = seen[0]
    assert body["think"] is False and body["stream"] is False
    assert body["format"]["properties"]["intent"]["enum"][0] == "coding_task"
    assert body["options"]["temperature"] == 0
    assert usage and usage[0].kind == "classify" and usage[0].input_tokens == 50


def test_llm_think_tags_stripped(settings, projects):
    reply = '<think>hmm</think>{"intent": "general_question", "project": "none", "confidence": 0.9, "reason": "trivia", "task_title": ""}'
    provider = OllamaProvider(settings, transport=_llm_transport(reply, []))
    d = run(build_router(settings, provider=provider).route("who painted the mona lisa", projects))
    assert d.decided_by == "llm" and d.intent == "general_question" and d.project is None


def test_llm_invalid_output_falls_back(settings, projects):
    provider = OllamaProvider(settings, transport=_llm_transport("not json at all", []))
    d = run(build_router(settings, provider=provider).route("who painted the mona lisa", projects))
    assert d.decided_by == "fallback" and d.intent == "general_question"

    provider = OllamaProvider(settings, transport=_llm_transport({"intent": "make_coffee"}, []))
    d = run(build_router(settings, provider=provider).route("how do pantheon lessons get stored?", projects))
    assert d.decided_by == "fallback" and d.intent == "simple_question" and d.project == "pantheon"


def test_llm_coding_without_project_never_launches_agent(settings, projects):
    provider = OllamaProvider(settings, transport=_llm_transport(
        {"intent": "coding_task", "project": "none", "confidence": 0.9, "reason": "code", "task_title": "x"}, []))
    d = run(build_router(settings, provider=provider).route("hmm write me something cool", projects))
    assert d.intent != "coding_task" and d.requires_coding_agent is False


def test_llm_risky_forced_high(settings, projects):
    provider = OllamaProvider(settings, transport=_llm_transport(
        {"intent": "coding_task", "project": "pantheon", "confidence": 0.9, "reason": "x", "task_title": "x"}, []))
    d = run(build_router(settings, provider=provider).route(
        "the pantheon api keys in the env file should go, get rid of them", projects))
    assert d.risk.value == "high"


def test_unreachable_ollama_is_fast(settings, projects):
    provider = OllamaProvider(settings, transport=down_transport())
    d = run(build_router(settings, provider=provider).route("tell me something", projects))
    assert d.decided_by == "fallback"


def test_fallback_prefers_system_for_state_words(settings, projects, down_provider):
    d = run(build_router(settings, provider=down_provider).route("hmm, the agents — status?", projects))
    assert d.intent == "system_query"


SCENARIOS = [
    ("the 3d race against the ai wasn't working for me last time, fix it", "racing-ai"),
    ("check supabase for all the bugs and fix them", "pantheon"),
]


@pytest.mark.parametrize("message,project", SCENARIOS)
def test_user_scenarios_start_without_confirm(message, project, settings, projects, down_provider):
    """chat.coding_task only auto-starts on confident rules decisions (no confirm button)."""
    d = run(build_router(settings, provider=down_provider).route(message, projects))
    assert d.intent == "coding_task" and d.project == project, d
    assert d.decided_by == "rules" and d.confidence >= 0.8 and d.risk.value != "high", d


@pytest.mark.parametrize("message,project", SCENARIOS)
def test_user_scenarios_with_real_project_configs(message, project):
    """Same check against the real projects/*.yaml (read-only), so alias edits can't silently break it."""
    import glob
    from pathlib import Path

    import yaml
    from tanayos_core.models import ProjectConfig
    from tanayos_router.rules import apply_rules

    root = Path(__file__).resolve().parents[3] / "projects"
    files = sorted(glob.glob(str(root / "*.yaml")))
    if not files:
        pytest.skip("no projects/*.yaml")
    cfgs = [ProjectConfig.model_validate({"id": Path(f).stem, **(yaml.safe_load(open(f)) or {})}) for f in files]
    d = apply_rules(message, cfgs)
    assert d.intent == "coding_task" and d.project == project and d.confidence >= 0.8, d


@pytest.mark.parametrize("message", [
    "is the sim running?", "what does not running mean in evo?", "how do I fix the lessons page in pantheon?",
])
def test_fix_signals_dont_overreach(message, settings, projects, down_provider):
    from tanayos_router.rules import apply_rules

    assert apply_rules(message, projects).intent != "coding_task"
