"""TanayOS model router.

    router = build_router()                      # Router: await router.route(msg, projects, has_image=...)
    answerer = build_answerer(usage_sink=sink)   # await answerer.answer(msg, decision, context=..., attachments=...)
"""
from .answerer import AnswerResult, ChainAnswerer, build_answerer
from .executors import ExecutionResult, run_codex_priority, run_free_stack
from .gemini import GeminiClient, GeminiError, GeminiUnavailable
from .key_manager import KeyManager, KeyRotator, collect_keys, key_manager, rotator
from .ollama import LocalResult, OllamaError, OllamaProvider, OllamaUnavailable, strip_think
from .router import ExecutionDecision, HybridRouter, build_router, classify_execution, wants_codex
from .rules import (
    FollowUp, apply_rules, best_project, detect_followup, enforce_change_requests, is_change_request, mentioned_project,
    is_risky, match_projects,
)
from .settings import Settings
from .state import RouterState

__all__ = [
    "AnswerResult", "ChainAnswerer", "build_answerer",
    "ExecutionResult", "run_codex_priority", "run_free_stack",
    "GeminiClient", "GeminiError", "GeminiUnavailable",
    "KeyManager", "KeyRotator", "collect_keys", "key_manager", "rotator",
    "ExecutionDecision", "classify_execution", "wants_codex",
    "LocalResult", "OllamaError", "OllamaProvider", "OllamaUnavailable", "strip_think",
    "HybridRouter", "build_router",
    "apply_rules", "best_project", "mentioned_project", "is_risky", "match_projects",
    "FollowUp", "detect_followup", "enforce_change_requests", "is_change_request",
    "Settings", "RouterState",
]
