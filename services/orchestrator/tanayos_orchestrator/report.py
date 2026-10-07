"""Ship report helpers: the instructions appended to the agent prompt, parsing the ```ship-report block
Claude ends with, and the concise chat summaries posted on completion and after a push. Deterministic."""
from __future__ import annotations

import json
import re
from typing import Any

from tanayos_core.models import ProjectConfig, ReportItem, ShipReport, ShipState

NO_REPORT_NOTE = "No structured report: Claude didn't end with a valid ship-report block; see the agent summary."

REPORT_INSTRUCTIONS = """\
Start by writing a todo list (TodoWrite, or TaskCreate/TaskUpdate if that's what you have), one item per \
bug/sub-task, and keep it updated as you go: the user watches it as a progress bar.

Use subagents (the Agent/Task tool) for independent investigations or fixes when it speeds things up.

Finish your final message with a fenced code block tagged ship-report containing JSON:
```ship-report
{"summary": "...", "fixed": [{"title": "...", "detail": "...", "files": ["..."], "how_to_verify": "..."}], \
"not_fixed": [{"title": "...", "detail": "...", "blocker": "..."}], "notes": ["..."], "questions": ["..."]}
```
Keep every item short — the user ticks them off in a narrow side panel:
- title: ≤ 8 words, what the user would notice (no file names), e.g. "Past assignments open from the calendar".
- how_to_verify: ONE imperative line, ≤ 15 words, starting with where to go, e.g. \
"Calendar → click a past assignment → it opens the assignment".
- detail: at most one sentence on what you changed. blocker: at most one sentence.
List every bug you were asked about or found in either \
fixed or not_fixed. questions = anything you need the user to answer or decide before you can continue \
(e.g. "Which table do you mean: drills or practice_runs?"); use [] when there is nothing to ask."""


def preexisting_note(files: list[str], limit: int = 40) -> str:
    shown = ", ".join(f"`{f}`" for f in files[:limit]) + (f" (+{len(files) - limit} more)" if len(files) > limit else "")
    return (f"These files already had uncommitted changes by the user before you started: [{shown}]. "
            "They may be the user's work in progress. Do not revert them. Only include them in your commit if "
            "your fix genuinely depends on them, and say so in notes.")


def workspace_note(preexisting: list[str]) -> str:
    parts = [REPORT_INSTRUCTIONS]
    if preexisting:
        parts.append(preexisting_note(preexisting))
    return "\n\n".join(parts)


def parse_porcelain(out: str) -> list[str]:
    """`git status --porcelain` -> file paths (renames give the new path)."""
    files: list[str] = []
    for line in out.splitlines():
        if len(line) < 4 or line[2] != " ":
            continue
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        path = path.strip()
        if len(path) >= 2 and path[0] == path[-1] == '"':
            path = path[1:-1]
        if path and path not in files:
            files.append(path)
    return files


# ------------------------------------------------------------------ parsing
_BLOCK = re.compile(r"```[ \t]*(?:json[ \t]+)?ship-report[^\n]*\n(.*?)(?:```|\Z)", re.DOTALL | re.IGNORECASE)


def _s(v: Any, n: int = 2000) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        v = "; ".join(str(x) for x in v)
    return str(v).strip()[:n]


def _files(v: Any) -> list[str]:
    if isinstance(v, str):
        return [x.strip() for x in v.split(",") if x.strip()]
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()][:50]
    return []


HOW_TO_VERIFY_MAX = 140


def cap_line(text: str, n: int = HOW_TO_VERIFY_MAX) -> str:
    """One line, at most n chars, cut at a word boundary with "…" (defensive: Claude is asked for ≤ 15 words)."""
    t = " ".join((text or "").split())
    if len(t) <= n:
        return t
    cut = t[: n - 1]
    if " " in cut[n // 2:]:
        cut = cut[: cut.rindex(" ")]
    return cut.rstrip(" ,;:-→") + "…"


def _item(v: Any) -> ReportItem | None:
    if isinstance(v, str):
        return ReportItem(title=_s(v, 300)) if v.strip() else None
    if not isinstance(v, dict):
        return None
    title = _s(v.get("title") or v.get("bug") or v.get("name") or v.get("summary"), 300)
    detail = _s(v.get("detail") or v.get("details") or v.get("description") or v.get("fix"))
    if not title and not detail:
        return None
    return ReportItem(
        title=title or detail[:120], detail=detail if title else "", files=_files(v.get("files")),
        how_to_verify=cap_line(_s(v.get("how_to_verify") or v.get("verify") or v.get("how_to_test"))),
        blocker=_s(v.get("blocker") or v.get("reason") or v.get("why")),
    )


def _items(v: Any) -> list[ReportItem]:
    if not isinstance(v, list):
        return []
    return [i for i in (_item(x) for x in v) if i is not None][:100]


def _load_json(body: str) -> Any:
    try:
        return json.loads(body)
    except (json.JSONDecodeError, ValueError):
        a, b = body.find("{"), body.rfind("}")
        if a != -1 and b > a:
            try:
                return json.loads(body[a:b + 1])
            except (json.JSONDecodeError, ValueError):
                return None
    return None


def parse_ship_report(text: str | None) -> ShipReport:
    """Last ```ship-report block in Claude's final message -> ShipReport. Missing/invalid -> a report whose
    summary is the start of the result text and whose notes say there was no structured report."""
    text = text or ""
    blocks = _BLOCK.findall(text)
    data = _load_json(blocks[-1]) if blocks else None
    if not isinstance(data, dict):
        plain = _BLOCK.sub("", text).strip()
        return ShipReport(summary=plain[:400], notes=[NO_REPORT_NOTE], questions=trailing_questions(text))
    notes = data.get("notes")
    if isinstance(notes, str):
        notes = [notes]
    return ShipReport(
        summary=_s(data.get("summary"), 2000) or _BLOCK.sub("", text).strip()[:400],
        fixed=_items(data.get("fixed")),
        not_fixed=_items(data.get("not_fixed") or data.get("notFixed") or data.get("unfixed")),
        notes=[_s(n, 1000) for n in (notes or []) if _s(n)][:30] if isinstance(notes, list) else [],
        # an explicit "questions" key wins (even []); without one, fall back to the prose around the block
        questions=_questions(data.get("questions")) if "questions" in data else trailing_questions(text),
    )


# ------------------------------------------------------------------ open questions
_FENCE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_SENTENCE = re.compile(r"[^.!?\n]*\?")
# "addressed to the user": second person / asking for a decision, not a rhetorical "why did this fail?"
_TO_USER = re.compile(r"\b(you|your|should i|shall i|do i|can i|would you|want me|which|prefer|okay|ok to|confirm)\b",
                      re.IGNORECASE)


def trailing_questions(text: str | None, limit: int = 3) -> list[str]:
    """Heuristic for runs without a structured report: questions in the final paragraph addressed to the user
    ("Which one do you mean …?", "Should I also migrate …?"). Code blocks are ignored."""
    plain = _FENCE.sub("", _BLOCK.sub("", text or "")).strip()
    paras = [p.strip() for p in re.split(r"\n\s*\n", plain) if p.strip()]
    if not paras:
        return []
    last = paras[-1]
    out: list[str] = []
    for m in _SENTENCE.finditer(last):
        q = " ".join(m.group(0).split()).lstrip("-*•> ").strip()
        if len(q) > 3 and _TO_USER.search(q) and q not in out:
            out.append(q[:300])
    return out[:limit]


def _questions(v: Any) -> list[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    return [_s(q, 300) for q in v if _s(q)][:10]


# ------------------------------------------------------------------ links + chat summaries
def _norm_url(u: str) -> str:
    return u.strip().rstrip("/").lower().replace("://127.0.0.1", "://localhost")


def build_links(cfg: ProjectConfig, local_url: str | None) -> list[dict[str, str]]:
    links: list[dict[str, str]] = []
    if local_url:
        links.append({"label": "Local", "url": local_url})
    if cfg.staging_url and all(_norm_url(cfg.staging_url) != _norm_url(x["url"]) for x in links):
        links.append({"label": "Staging", "url": cfg.staging_url})
    return links


def _one_line(s: str, n: int = 160) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


one_line = _one_line


def send_back_prompt(cfg: ProjectConfig, items: list[ReportItem], note: str | None = None) -> str:
    """Follow-up prompt for POST .../ship/send-back: every needs_work item with what Claude said it did and the
    user's note. The workspace rules + ship-report instructions are appended by the normal in-place path."""
    lines = ["The user verified your previous fixes on the running site. These still need work:", ""]
    for n, i in enumerate(items, 1):
        lines.append(f"{n}. {i.title}")
        if i.detail or i.files:
            said = i.detail.strip() or "(no detail given)"
            if i.files:
                said += f" (files: {', '.join(i.files)})"
            lines.append(f"   What you said you did: {said}")
        if i.blocker:
            lines.append(f"   Blocker you reported: {i.blocker}")
        if i.how_to_verify:
            lines.append(f"   How to verify: {i.how_to_verify}")
        lines.append(f"   User's note: {i.note.strip() or '(none; it still does not work as expected)'}")
        lines.append("")
    if note and note.strip():
        lines += [f"Overall note from the user: {note.strip()}", ""]
    lines.append(f"Fix them properly in {cfg.name}; same workspace rules as before (work in place, commit, do NOT "
                 "push). End with a ship-report covering every item above, kept short: title ≤ 8 words, "
                 "how_to_verify one line ≤ 15 words starting with where to go, detail/blocker one sentence.")
    return "\n".join(lines)


def ready_message(cfg: ProjectConfig, st: ShipState, failed_checks: list[str] | None = None) -> str:
    r = st.report or ShipReport()
    lines: list[str] = []
    structured = NO_REPORT_NOTE not in r.notes
    if structured:
        lines.append(f"**{cfg.name}**: Claude finished. {len(r.fixed)} fixed, {len(r.not_fixed)} not fixed.")
    else:
        lines.append(f"**{cfg.name}**: Claude finished (no structured report). {_one_line(r.summary, 240)}")
    for i in r.fixed[:8]:
        lines.append(f"- ✓ {_one_line(i.title, 120)}")
    if r.not_fixed:
        lines.append("\n**Not fixed:**")
        for i in r.not_fixed[:8]:
            lines.append(f"- {_one_line(i.title, 120)}" + (f" — {_one_line(i.blocker, 160)}" if i.blocker else ""))
    if st.links:
        lines.append("\n" + " · ".join(f"[{x['label']}]({x['url']})" for x in st.links))
    if r.questions:
        lines.append(f"\n**Claude needs your answer** (reply with `@{cfg.id} …`):")
        for q in r.questions[:5]:
            lines.append(f"- {_one_line(q, 240)}")
    if failed_checks:
        lines.append(f"\nChecks failed ({', '.join(f'`{c}`' for c in failed_checks)}). Fix them or re-run checks "
                     "before pushing.")
    elif st.commits_ahead > 0 and cfg.ship.push_command:
        lines.append(f"\nChecks passed. Review then click **Push** ({st.commits_ahead} commit"
                     f"{'s' if st.commits_ahead != 1 else ''}).")
    elif not cfg.ship.push_command:
        lines.append("\nChecks passed. Review the changes (no push configured for this project).")
    else:
        lines.append("\nChecks passed. Nothing to push yet (no new commits).")
    return "\n".join(lines)


def pushed_message(cfg: ProjectConfig, st: ShipState, branch: str | None) -> str:
    r = st.report or ShipReport()
    link = st.links[-1]["url"] if st.links else None  # staging when configured, else local
    head = f"Pushed **{cfg.name}** to `{branch or 'the remote'}`."
    lines = [head + (f" Verify on {link}:" if link and r.fixed else (f" Verify on {link}." if link else ""))]
    for i in r.fixed[:12]:
        lines.append(f"- [ ] {_one_line(i.title, 120)}" + (f" — {_one_line(i.how_to_verify, 200)}" if i.how_to_verify else ""))
    if r.not_fixed:
        lines.append("\nNot fixed:")
        for i in r.not_fixed[:8]:
            lines.append(f"- {_one_line(i.title, 120)}" + (f" — {_one_line(i.blocker, 160)}" if i.blocker else ""))
    if r.fixed:
        lines.append("\nVerify with the TanayOS side panel on that page.")
    return "\n".join(lines)


__all__ = ["REPORT_INSTRUCTIONS", "NO_REPORT_NOTE", "workspace_note", "preexisting_note", "parse_porcelain",
           "parse_ship_report", "trailing_questions", "build_links", "ready_message", "pushed_message",
           "send_back_prompt", "one_line", "cap_line"]
