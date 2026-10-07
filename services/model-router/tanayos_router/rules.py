"""Deterministic routing rules. Fast, no LLM. Returns a RouterDecision with a confidence; the
hybrid router only trusts it when confidence >= 0.8, otherwise it asks the local model."""
from __future__ import annotations

import re
from dataclasses import dataclass

from tanayos_core.models import ProjectConfig, RouterDecision, Risk

CONFIDENT = 0.8
CODING_TOOLS = ["filesystem", "git", "terminal"]

# ---------- text helpers ----------

_POLITE = re.compile(
    r"^\s*(?:(?:hey|hi|hello|ok|okay|yo|so|alright)\b[\s,!.]*)?"
    r"(?:(?:please|pls|plz|kindly|can you|could you|would you|will you|can u|"
    r"i need you to|i want you to|i'd like you to|go ahead and|let'?s|lets|quickly|now)\b[\s,]*)*",
    re.IGNORECASE,
)


def _norm(text: str) -> str:
    t = text.replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", t).strip()


def strip_polite(text: str) -> str:
    return _POLITE.sub("", _norm(text), count=1).strip()


def _any(patterns: list[re.Pattern], text: str) -> bool:
    return any(p.search(text) for p in patterns)


def _c(*pats: str) -> list[re.Pattern]:
    return [re.compile(p, re.IGNORECASE) for p in pats]


# ---------- project matching ----------

@dataclass
class ProjectMatch:
    project: ProjectConfig
    term: str
    start: int
    end: int
    primary: bool = False  # matched the project's id or name (stronger than an alias)


def _terms(p: ProjectConfig) -> list[str]:
    terms = {p.id, p.id.replace("-", " "), p.name, *p.aliases}
    return sorted({t.strip().lower() for t in terms if t and t.strip()}, key=len, reverse=True)


def _term_body(term: str) -> str:
    parts = [re.escape(w) for w in re.split(r"[\s\-_]+", term) if w]
    return r"[\s\-_]+".join(parts)


def _term_regex(term: str) -> re.Pattern:
    # case-insensitive, word-boundary; "pantheon's" still matches (apostrophe is not \w)
    return re.compile(rf"(?<![\w-]){_term_body(term)}(?![\w-])", re.IGNORECASE)


def match_projects(message: str, projects: list[ProjectConfig]) -> list[ProjectMatch]:
    """All non-overlapping project mentions, longest term wins (so "racing generations" beats
    "racing"). Sorted by position in the message."""
    text = _norm(message)
    cands: list[ProjectMatch] = []
    for p in projects:
        for term in _terms(p):
            primary = term in {p.id.lower(), p.id.replace("-", " ").lower(), p.name.lower()}
            for m in _term_regex(term).finditer(text):
                cands.append(ProjectMatch(p, term, m.start(), m.end(), primary))
    cands.sort(key=lambda c: (-(c.end - c.start), c.start))
    chosen: list[ProjectMatch] = []
    for c in cands:
        if all(c.end <= o.start or c.start >= o.end for o in chosen):
            chosen.append(c)
    chosen.sort(key=lambda c: c.start)
    return chosen


def best_project(message: str, projects: list[ProjectConfig]) -> ProjectConfig | None:
    matches = match_projects(message, projects)
    if not matches:
        return None
    # id/name mentions beat generic aliases ("pantheon dashboard" -> pantheon, not tanayos'
    # "dashboard" alias); then the longest (most specific) term; ties -> first mentioned.
    return max(matches, key=lambda m: (m.primary, m.end - m.start, -m.start)).project


# ---------- patterns ----------

_CODING_VERBS = (
    r"fix|implement|add|refactor|debug|build|write|create|update|change|tweak|modify|rename|remove|"
    r"delete|optimi[sz]e|migrate|upgrade|wire( up)?|hook up|set ?up|make|tune|adjust|rewrite|"
    r"clean ?up|port|integrate|patch|resolve|convert|replace|move|split|extract|lint|bump|revert|"
    r"deploy|push|merge|commit|investigate|diagnose|speed up|improve|redesign|restyle|style|"
    r"retrain|train|scaffold|generate|document|test|rework|swap|hardcode|parameteri[sz]e|expose|"
    r"rotate|revoke|configure|enable|disable|install|uninstall|cleanup|polish|handle|support|validate"
)
_CODING_IMPERATIVE = re.compile(
    rf"^(?:{_CODING_VERBS})\b"
    r"|^(?:start|spin up|launch|kick off|fire up)\s+(?:an?\s+|a\s+new\s+)?(?:claude(?:\s+code)?|agent|coding\s+agent)\b",
    re.IGNORECASE,
)

_CODING_ANYWHERE = _c(
    r"\bbugs?\b", r"\berrors? (in|on|when|with|from|at)\b", r"\bcrash(es|ed|ing)?\b", r"\bbroken\b",
    r"\bfailing (tests?|builds?|ci)\b", r"\bwrite (some |unit |integration |e2e )?tests?\b",
    r"\b(doesn'?t|does not|don'?t|do not|won'?t|isn'?t|is not|aren'?t|are not|wasn'?t|was not|weren'?t|were not|"
    r"didn'?t|did not|never|not|stopped|stops) (work|works|working|worked|compile|compiling|build|building|load|loading|"
    r"render|rendering)\b",
    # a trailing imperative: "the 3d race wasn't working last time, fix it"
    r"\bfix (it|this|that|them|these|those|everything)\b", r"(?:,|;|\.|\band|\bthen)\s+(?:please\s+|pls\s+)?fix\b",
    r"\bstack ?trace\b", r"\bexception\b", r"\btraceback\b", r"\bregression\b", r"\b(typeerror|syntaxerror|nullpointer|segfault)\b",
    r"\bunit tests?\b", r"\bpull request\b", r"\bfeature\b.*\b(add|implement|build)\b",
)

_QUESTION_START = re.compile(
    r"^(what|what's|whats|how|why|when|where|who|which|is|are|does|do|did|can|could|should|would|"
    r"explain|tell me|describe|define|summari[sz]e|compare)\b",
    re.IGNORECASE,
)

_SYSTEM = _c(
    r"\bwhat'?s\s+(currently\s+|still\s+|now\s+)?running\b",
    r"\bwhat\s+is\s+(currently\s+|still\s+|now\s+)?running\b",
    r"\b(anything|something|which agents?|agents?)\s+(currently\s+|still\s+)?running\b",
    r"\brunning\s+(agents?|tasks?|jobs?)\b",
    r"\b(show|list|see|view|display|get)\s+(me\s+)?((all|the|my|active|running|current|open|pending)\s+)*(agents?|tasks?|projects?|todos?|jobs?)\b",
    r"\bwhat\s+am\s+i\s+(currently\s+|even\s+)?(working\s+on|doing)\b",
    r"\b(what'?s|what\s+is|what\s+are|anything|is\s+anything|which\s+\w+\s+(are|is)|am\s+i)\s+(currently\s+)?blocked\b",
    r"\bblocked\s+(tasks?|projects?|agents?)\b",
    r"\b(tasks?|agents?|projects?|todos?)\s+(are|is)\s+(currently\s+|still\s+)?(blocked|running|stuck|waiting|open|pending|in\s+progress)\b",
    r"\b(which|what)\s+(tasks?|agents?|projects?)\s+(are|is|do|have)\b",
    r"\b(my|open|pending|active|current|remaining|outstanding|today'?s)\s+(tasks?|todos?|agents?)\b",
    r"\bstatus\s+(of|on|for)\b", r"^status\??$", r"\bwhat'?s\s+the\s+status\b",
    r"\bwhat'?s\s+(going\s+on|happening|left)\b", r"\bwhat\s+are\s+(my\s+|the\s+)?agents\s+doing\b",
    r"\bhow\s+are\s+(my\s+|the\s+)?agents\b",
    # agent / Claude activity: "what did claude do today", "what has claude been doing"
    r"\bwhat\s+(did|has|have|is|are|was|were)\s+(claude(\s+code)?|the\s+agents?|my\s+agents?|agents?|the\s+agent)\s+(been\s+)?"
    r"(do|doing|done|did|work(ing|ed)?\s+on|up\s+to|change[ds]?|finish(ed)?|build|built|accomplish(ed)?)\b",
    r"\b(is|are)\s+(claude(\s+code)?|the\s+agents?|my\s+agents?|any\s+agents?)\s+(still\s+)?(working|running|busy|done|finished|stuck)\b",
    r"\b(agent|claude)\s+(activity|progress|history|summary)\b", r"\bany\s+agents?\b",
)

_USAGE_STRONG = _c(
    r"\bhow\s+much\s+(claude|gemini|of\s+my\s+(claude|quota|limit|usage|tokens))\b",
    r"\b(claude|gemini|model|token|api)\s+usage\b",
    r"\busage\s+(today|this\s+week|so\s+far|left|stats?|summary|limits?)\b",
    r"\bmy\s+usage\b",
    r"\b(how\s+many|how\s+much)\s+tokens?\b",
    r"\btokens?\s+(have\s+i|did\s+i|i'?ve|used|left|remaining|spent)\b",
    r"\b(close\s+to|near|hit|hitting|reach(ed)?)\s+(my\s+|the\s+)?(claude\s+)?(rate\s+)?(limit|quota|cap)\b",
    r"\b(claude|gemini)\s+(limit|limits|quota|rate\s+limit)\b",
    r"\b(limit|quota)s?\s+(left|remaining)\b",
    r"\bhow\s+much\s+(have\s+i|did\s+i)\s+(used?|spen[dt])\b",
)
_USAGE_WEAK = re.compile(r"^(usage|tokens|limits?|quota)\??$", re.IGNORECASE)

_COMMAND = _c(
    r"^(start|stop|kill|restart|launch|run|boot|spin\s+up)\s+(up\s+)?(the\s+|my\s+)?(dev\s+server|devserver|server|staging|app|dev)\b",
    r"^(stop|kill|cancel|pause|resume|restart|abort)\s+(the\s+|all\s+|that\s+|this\s+|my\s+)*(agents?|tasks?|runs?|servers?|jobs?)\b",
    r"^open\s+(up\s+)?(the\s+)?\S+",
)

_FILE_ORG = _c(
    r"\b(organi[sz]e|sort|declutter|tidy|clean\s*up|clean|arrange|dedupe|deduplicate)\b.*\b(files?|folders?|downloads|desktop|documents|screenshots|photos|directory|directories)\b",
    r"\b(downloads|desktop|documents)\s+(folder\s+)?(is\s+)?(a\s+)?mess\b",
)

_RESEARCH = _c(
    r"^research\b", r"\bdo\s+(some\s+)?research\b", r"\bfind\s+(me\s+)?(papers|sources|articles|studies)\b",
    r"\bliterature\s+review\b", r"\bdeep\s+dive\b",
)

_MATHY = _c(
    r"\b(derivative|integral|integrate|differentiate|limit\s+of|solve\s+for|equation|matrix|eigen\w*|"
    r"probability|theorem|proof|prove|factor(i[sz]e)?|simplify)\b",
    r"[\^=∫√]|\d\s*[+\-*/]\s*\d",
)

_RISKY = _c(
    r"\bdelet(e|ing|ion)\b", r"\brm\s+-rf?\b", r"\bdrop\s+(the\s+)?(table|database|db|schema)\b",
    r"\b(wipe|purge|nuke|truncate)\b",
    r"\b(push|deploy|ship|release|merge)\b.*\b(to\s+)?(prod|production|main|master|live)\b",
    r"\bforce[\s-]?push\b", r"\breset\s+--hard\b",
    r"\bcredentials?\b", r"\bsecrets?\b", r"\bpasswords?\b", r"\bapi[\s_-]?keys?\b", r"(^|\s)\.env\b",
    r"\b(access|auth|api|secret|private|bearer)\s+(tokens?|keys?)\b", r"\bssh\s+keys?\b",
    r"\b(prod|production)\s+(db|database|data)\b",
)


def is_risky(message: str) -> bool:
    return _any(_RISKY, _norm(message))


# ---------- decision helpers ----------

def make_decision(
    intent: str,
    *,
    project: ProjectConfig | None,
    message: str,
    confidence: float,
    reason: str,
    decided_by: str = "rules",
    task_title: str | None = None,
) -> RouterDecision:
    """Fill the derived fields (agent/risk/tools/skills) consistently for any decider."""
    pid = project.id if project else None
    if intent == "coding_task":
        d = RouterDecision(
            project=pid, intent="coding_task", requires_coding_agent=True, agent="claude_code",
            risk=Risk.MEDIUM, tools=list(CODING_TOOLS), skills=list(project.skills) if project else [],
            task_title=task_title or clean_title(message, project),
        )
    elif intent in ("system_query", "usage_query", "command"):
        d = RouterDecision(project=pid, intent=intent, agent="system")
    elif intent in ("general_question", "image_question"):
        d = RouterDecision(project=pid, intent=intent, agent="external",
                           skills=list(project.skills) if project else [])
    else:  # simple_question, file_organization, research
        d = RouterDecision(project=pid, intent=intent, agent="local",
                           skills=list(project.skills) if project else [])
        if intent == "file_organization":
            d.tools = ["filesystem"]
    d.confidence = round(float(confidence), 2)
    d.reason = reason
    d.decided_by = decided_by  # type: ignore[assignment]
    if is_risky(message):
        d.risk = Risk.HIGH
        d.reason = (d.reason + " · risky action (delete/prod/credentials) → high risk").strip(" ·")
    return d


def clean_title(message: str, project: ProjectConfig | None = None, max_len: int = 60) -> str:
    t = strip_polite(message)
    t = t.splitlines()[0] if t else t
    if project is not None:
        any_term = "|".join(_term_body(x) for x in _terms(project))
        # "start an agent on pantheon to fix X" -> "fix X"
        t = re.sub(
            rf"^(?:start|spin up|launch|kick off|fire up)\s+(?:an?\s+|a\s+new\s+)?(?:claude(?:\s+code)?|coding\s+agent|agent)"
            rf"(?:\s+(?:on|for|in)\s+(?:the\s+)?(?:{any_term}))?\s+(?:to\s+)?",
            "", t, flags=re.IGNORECASE)
        # drop a trailing "in Pantheon" / "for the evo simulator repo" (only at the end of a clause)
        t = re.sub(
            rf"\s+(in|for|on|of|inside|within|from)\s+(the\s+)?(?:{any_term})(?:\s+(?:{any_term}))*('s)?"
            rf"(\s+(repo|project|app|codebase|code))?(?=\s*(?:$|[,.;:!?]))",
            "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+", " ", t).strip(" .!?,;:")
    if len(t) > max_len:
        cut = t[:max_len].rsplit(" ", 1)[0]
        t = (cut or t[:max_len]).rstrip(" ,;:") + "…"
    return t[:1].upper() + t[1:] if t else "Coding task"


# ---------- the rules ----------

def apply_rules(message: str, projects: list[ProjectConfig], *, has_image: bool = False) -> RouterDecision:
    raw = _norm(message)
    text = strip_polite(raw)
    low = text.lower()
    project = best_project(raw, projects)

    def dec(intent: str, conf: float, reason: str) -> RouterDecision:
        return make_decision(intent, project=project, message=raw, confidence=conf, reason=reason)

    # 1. slash commands
    if raw.startswith("/"):
        cmd = raw.split()[0]
        return dec("command", 1.0, f"slash command {cmd}")

    imperative_coding = bool(_CODING_IMPERATIVE.search(text))
    coding_signal = imperative_coding or _any(_CODING_ANYWHERE, text)

    # 2. images
    if has_image:
        if imperative_coding and project is not None:
            return dec("coding_task", 0.85, f"coding request with screenshot for {project.name}")
        return dec("image_question", 0.95, "image attached")

    # 3. state questions (skip when the message is an imperative coding request)
    if not imperative_coding:
        if _any(_USAGE_STRONG, low) or _USAGE_WEAK.match(low):
            return dec("usage_query", 0.9, "asks about Claude/model usage or limits")
        if _any(_SYSTEM, low):
            return dec("system_query", 0.9, "asks about running agents / tasks / project state")

    # 4. deterministic commands ("stop the agents", "start the dev server for pantheon")
    if _any(_COMMAND, low):
        if not low.startswith("open") or project is not None:
            return dec("command", 0.85, "start/stop/open command")

    # 5. file organization (no project, files/folders words)
    if project is None and _any(_FILE_ORG, low):
        return dec("file_organization", 0.85, "organize files/folders")

    # 6. coding
    if coding_signal and project is not None:
        conf = 0.9 if imperative_coding else 0.85
        return dec("coding_task", conf, f"coding request for {project.name}")
    if coding_signal and project is None:
        return dec("general_question", 0.5, "looks like coding but no project matched")

    # 7. research
    if _any(_RESEARCH, low):
        return dec("research", 0.75, "research request")

    # 8. questions
    if project is not None:
        return dec("simple_question", 0.7, f"question about {project.name}")
    if _any(_MATHY, low):
        return dec("general_question", 0.85, "math / homework question")
    if _QUESTION_START.search(low) or raw.endswith("?"):
        return dec("general_question", 0.7, "general question")
    return dec("general_question", 0.4, "unclear")
