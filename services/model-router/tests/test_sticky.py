"""Sticky routing: inside a project chat, messages that don't clearly name another project stay on it."""
from __future__ import annotations

import pytest

from conftest import run
from tanayos_router import OllamaProvider, apply_rules, build_router, mentioned_project
from tanayos_router.router import CURRENT_HINT
from test_router import _llm_transport


def _cfg(projects, pid):
    return next(p for p in projects if p.id == pid)


@pytest.mark.parametrize("message,intent", [
    ("and make the buttons bigger too", "coding_task"),
    ("make the buttons on the dashboard bigger", "coding_task"),  # "dashboard" is TanayOS' generic alias
    ("fix the login bug", "coding_task"),
    ("restart the dev server", "command"),
    ("what's running", "system_query"),
])
def test_sticky_rules_keep_current_project(projects, message, intent):
    d = apply_rules(message, projects, current_project=_cfg(projects, "pantheon"))
    assert d.intent == intent and d.project == "pantheon", d
    assert d.confidence >= 0.8


def test_without_current_project_behaviour_is_unchanged(projects):
    assert apply_rules("make the buttons on the dashboard bigger", projects).project == "tanayos"
    assert apply_rules("and make the buttons bigger too", projects).project is None


@pytest.mark.parametrize("message,project", [
    ("also the 3d race lags in racing ai", "racing-ai"),
    ("fix the tanayos sidebar", "tanayos"),
    ("move the leaderboard in @pantheon", "pantheon"),
])
def test_explicit_other_project_wins(projects, message, project):
    cur = _cfg(projects, "rov") if project == "pantheon" else _cfg(projects, "pantheon")
    assert mentioned_project(message, projects, cur).id == project
    d = apply_rules(message, projects, current_project=cur)
    assert d.project == project, d


def test_general_question_gets_no_project_in_rules(projects):
    d = apply_rules("what's 2+2", projects, current_project=_cfg(projects, "pantheon"))
    assert d.intent == "general_question" and d.project is None and d.confidence >= 0.8


def test_unclear_question_goes_to_llm_with_hint_after_prefix(settings, projects):
    seen: list = []
    provider = OllamaProvider(settings, transport=_llm_transport({"intent": "general_question", "project": "pantheon"},
                                                                 seen))
    r = build_router(settings, provider=provider)
    d = run(r.route("what's the capital of france", projects, current_project="pantheon",
                    history=[("user", "make the buttons bigger"), ("assistant", "Started agent")]))
    # LLM said general_question + the chat's project -> no project forced on a general question
    assert d.decided_by == "llm" and d.intent == "general_question" and d.project is None
    msgs = seen[-1]["messages"]
    base = r._messages("what's the capital of france", projects)
    assert msgs[:len(base) - 1] == base[:-1]  # cached prefix untouched
    assert msgs[-2] == {"role": "system", "content": CURRENT_HINT.format(name="Pantheon", id="pantheon")}
    assert msgs[-1]["content"] == "what's the capital of france"
    assert any(m["content"].startswith("Earlier conversation") for m in msgs)


def test_llm_project_none_becomes_current_for_project_intents(settings, projects):
    provider = OllamaProvider(settings, transport=_llm_transport({"intent": "simple_question", "project": "none"}, []))
    d = run(build_router(settings, provider=provider).route("how does the leaderboard work", projects,
                                                            current_project="pantheon"))
    assert d.intent == "simple_question" and d.project == "pantheon"


def test_llm_other_unnamed_project_is_kept_for_a_suggestion(settings, projects):
    provider = OllamaProvider(settings, transport=_llm_transport({"intent": "simple_question", "project": "rov"}, []))
    d = run(build_router(settings, provider=provider).route("how does the depth estimate work", projects,
                                                            current_project="pantheon"))
    assert d.decided_by == "llm" and d.project == "rov"  # the chat layer turns this into suggest_move


def test_fallback_keeps_current_project(settings, projects, down_provider):
    r = build_router(settings, provider=down_provider)
    d = run(r.route("how does the leaderboard work", projects, current_project="pantheon"))
    assert d.decided_by == "fallback" and d.project == "pantheon"
    d = run(r.route("solve for x: 2x = 4", projects, current_project="pantheon"))
    assert d.intent == "general_question" and d.project is None
