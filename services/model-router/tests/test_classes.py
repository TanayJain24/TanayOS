"""Class routing (docs/CONTRACTS.md "Classes"): course mentions, sticky class chats, homework -> Gemini chain,
work in the class folder -> coding_task. Deterministic: the local model must never be asked."""
import asyncio

import httpx
import pytest

from tanayos_router import OllamaProvider, build_router
from tanayos_router.rules import ClassRef, class_of, is_class_coding, match_class, route_class

CLASSES = [
    ClassRef(id="class-cs373", code="cs373", name="Data Mining & Machine Learning", has_folder=True),
    ClassRef(id="class-cs471", code="cs471", name="Introduction to Artificial Intelligence",
             aliases=("cs439", "cs 439", "ai class"), has_folder=True),
    ClassRef(id="class-ma265", code="ma265", name="Linear Algebra", has_folder=False),
]


@pytest.mark.parametrize("msg,cid,by_code", [
    ("when is the cs373 homework due", "class-cs373", True),
    ("question about CS 373 lecture 4", "class-cs373", True),
    ("CS-373 hw2", "class-cs373", True),
    ("the CS 37300 HW1 pdf", "class-cs373", True),
    ("explain the data mining lecture", "class-cs373", False),
    ("data mining & machine learning notes", "class-cs373", False),
    ("cs439 homework 4", "class-cs471", True),
    ("help with the ai class project", "class-cs471", False),
    ("artificial intelligence search algorithms", "class-cs471", False),
    ("linear algebra question", "class-ma265", False),
    ("ask in class-cs471", "class-cs471", True),
])
def test_match_class(msg, cid, by_code):
    m = match_class(msg, CLASSES)
    assert m is not None and m.ref.id == cid and m.by_code is by_code, (msg, m)


@pytest.mark.parametrize("msg", ["what's on my calendar", "fix the pantheon bug", "mining bitcoin", "cs3730", "cs37"])
def test_match_class_none(msg):
    assert match_class(msg, CLASSES) is None


@pytest.mark.parametrize("msg", [
    "write a script for CS373 hw2",
    "can you write a python script that plots the clusters",
    "debug my kmeans.py",
    "implement the naive bayes classifier in hw2 code",
    "for cs373 write a notebook for problem 3",
    "fix the error in my hw1 code",
    "run the starter code and tell me what fails",
    "start claude on the hw3 folder",
])
def test_class_coding(msg):
    assert is_class_coding(msg), msg


@pytest.mark.parametrize("msg", [
    "how does k-means work",
    "explain gradient descent step by step",
    "solve problem 3 of hw2",
    "what does this function do",
    "is my proof of the bound right?",
    "make sure I understand bayes rule",
])
def test_class_not_coding(msg):
    assert not is_class_coding(msg), msg


def test_named_class_from_general(projects):
    d = route_class("explain bayes rule for cs 373", projects, CLASSES)
    assert d is not None and d.intent == "general_question" and d.agent == "external" and d.project is None
    assert class_of(d) == "class-cs373" and d.decided_by == "rules" and d.confidence >= 0.85
    d = route_class("write a script for CS373 hw2", projects, CLASSES)
    assert d.intent == "coding_task" and d.requires_coding_agent and d.project is None
    assert class_of(d) == "class-cs373" and d.task_title


def test_sticky_class_chat(projects):
    d = route_class("what is entropy?", projects, CLASSES, current_class="class-cs373")
    assert d.intent == "general_question" and class_of(d) == "class-cs373" and "CS 373 chat" in d.reason
    d = route_class("and the second part?", projects, CLASSES, current_class="class-cs373")
    assert class_of(d) == "class-cs373"
    # another class named inside a class chat -> that class
    assert class_of(route_class("cs471 hw question", projects, CLASSES, current_class="class-cs373")) == "class-cs471"


def test_not_class(projects):
    assert route_class("what is entropy?", projects, CLASSES) is None  # no class, no class chat
    assert route_class("/status", projects, CLASSES, current_class="class-cs373") is None
    assert route_class("how much claude usage today", projects, CLASSES, current_class="class-cs373") is None
    assert route_class("what's running", projects, CLASSES, current_class="class-cs373") is None
    # a project named inside a class chat goes to the project
    assert route_class("fix the lesson card overflow in pantheon", projects, CLASSES,
                       current_class="class-cs373") is None
    # project named by name + class only by name -> project
    assert route_class("add a data mining page to tanayos", projects, CLASSES) is None
    # project named by name + class by code -> project (explicit project wins)
    assert route_class("add a cs373 tab to tanayos", projects, CLASSES) is None
    # a generic project alias doesn't steal a class message
    d = route_class("write a script for the cs373 dashboard", projects, CLASSES)
    assert class_of(d) == "class-cs373"
    assert route_class("anything", projects, [], current_class="class-cs373") is None


def test_coding_without_folder_is_answered(projects):
    d = route_class("write a script for ma265 hw1", projects, CLASSES)
    assert d.intent == "general_question" and class_of(d) == "class-ma265" and "no MA 265 folder" in d.reason


def test_image_in_class_chat(projects):
    d = route_class("what's wrong here", projects, CLASSES, current_class="class-cs471", has_image=True)
    assert d.intent == "image_question" and class_of(d) == "class-cs471"


def test_risky_class_coding(projects):
    d = route_class("delete all the files in the cs373 hw1 folder", projects, CLASSES)
    assert d.intent == "coding_task" and d.risk.value == "high"


def test_router_routes_classes_without_llm(settings, projects):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(500)

    r = build_router(settings, provider=OllamaProvider(settings, transport=httpx.MockTransport(handler)))
    d = asyncio.run(r.route("what is entropy?", projects, classes=CLASSES, current_class="class-cs373"))
    assert d.intent == "general_question" and class_of(d) == "class-cs373"
    d = asyncio.run(r.route("write a script for cs471 hw3", projects, classes=CLASSES, current_project="tanayos"))
    assert d.intent == "coding_task" and class_of(d) == "class-cs471" and d.project is None
    assert calls == []
    # without classes the router behaves as before
    d = asyncio.run(r.route("fix the leaderboard bug in pantheon", projects, classes=CLASSES,
                            current_class="class-cs373"))
    assert d.project == "pantheon" and class_of(d) is None
