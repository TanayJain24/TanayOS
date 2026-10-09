"""TanayOS model router.

    router = build_router()                      # Router: await router.route(msg, projects, has_image=...)
    answerer = build_answerer(usage_sink=sink)   # await answerer.answer(msg, decision, context=..., attachments=...)
"""
from .answerer import AnswerResult, ChainAnswerer, build_answerer
from .gemini import GeminiClient, GeminiError, GeminiUnavailable
from .ollama import LocalResult, OllamaError, OllamaProvider, OllamaUnavailable, strip_think
from .router import HybridRouter, build_router
from .rules import (
    FollowUp, apply_rules, best_project, detect_followup, enforce_change_requests, is_change_request, mentioned_project,
    is_risky, match_projects,
)
from .settings import Settings
from .state import RouterState

__all__ = [
    "AnswerResult", "ChainAnswerer", "build_answerer",
    "GeminiClient", "GeminiError", "GeminiUnavailable",
    "LocalResult", "OllamaError", "OllamaProvider", "OllamaUnavailable", "strip_think",
    "HybridRouter", "build_router",
    "apply_rules", "best_project", "mentioned_project", "is_risky", "match_projects",
    "FollowUp", "detect_followup", "enforce_change_requests", "is_change_request",
    "Settings", "RouterState",
]
