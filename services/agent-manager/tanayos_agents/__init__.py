"""TanayOS agent manager: Claude Code agents in PTYs/worktrees + Claude usage monitoring."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from tanayos_core import EventBus

from .config import DEFAULT_ALLOWED_TOOLS, AgentSettings
from .manager import AgentConflictError, AgentError, ClaudeAgentManager
from .usage import ClaudeUsageMonitorImpl, ClaudeUsageScanner, level_for, peak_window

__all__ = [
    "build_agent_manager", "build_claude_usage_monitor", "ClaudeAgentManager", "ClaudeUsageMonitorImpl",
    "ClaudeUsageScanner", "AgentSettings", "AgentError", "AgentConflictError", "DEFAULT_ALLOWED_TOOLS",
    "level_for", "peak_window",
]


def build_agent_manager(bus: EventBus, data_dir: Path, settings: AgentSettings | None = None) -> ClaudeAgentManager:
    """Implements tanayos_core.interfaces.AgentManager (plus cleanup_worktree/output_page/shutdown)."""
    return ClaudeAgentManager(bus, Path(data_dir), settings)


def build_claude_usage_monitor(settings: Any = None) -> ClaudeUsageMonitorImpl:
    """Implements tanayos_core.interfaces.ClaudeUsageMonitor. `settings` may be None (env only),
    a dict, or an object with optional attrs claude_limit_5h_tokens, claude_limit_7d_tokens,
    claude_projects_dir, projects (list of ProjectConfig, to key by_project by project id)."""
    return ClaudeUsageMonitorImpl(settings)
