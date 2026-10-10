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
    r"could u|would u|can ya|i need you to|i want you to|i'd like you to|go ahead and|let'?s|lets|quickly|now|just)\b[\s,]*)*",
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


# Aliases that are ordinary words ("dashboard", "sim", "lessons"). Inside a project chat they usually mean a part
# of *that* project, so they don't pull the message to another project; an id / name / distinctive alias does.
GENERIC_ALIASES = {
    "dashboard", "this app", "app", "the app", "site", "website", "page", "home", "sim", "simulator", "racing",
    "race", "lessons", "drills", "rewards", "generations", "debate", "game", "games", "model", "models", "server",
    "frontend", "backend", "api", "ui", "neat", "poet", "iceberg", "opencv", "reality capture",
}


def is_generic_alias(term: str) -> bool:
    return " ".join(term.lower().split()) in GENERIC_ALIASES


def mentioned_project(
    message: str, projects: list[ProjectConfig], current: ProjectConfig | None = None
) -> ProjectConfig | None:
    """The project the message clearly names. Without a current (chat) project this is `best_project`. Inside a
    project chat, generic-word aliases ("dashboard") of *other* projects don't count; the current project is
    returned when only it is mentioned."""
    matches = match_projects(message, projects)
    if not matches:
        return None
    if current is not None:
        strong = [m for m in matches if m.primary or not is_generic_alias(m.term)]
        if not strong:
            return current if any(m.project.id == current.id for m in matches) else None
        matches = strong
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

# UI / code-change vocabulary: "move the bottom bar to the left", "make the send button bigger".
_UI_NOUNS = (
    r"(?:bottom|top|side|nav|status|tool|menu|tab|title|search|scroll|progress|task)?\s?bars?|sidebars?|navbars?|toolbars?|"
    r"buttons?|layouts?|pages?|screens?|ui|ux|styles?|styling|colou?rs?|fonts?|themes?|components?|modals?|"
    r"dialogs?|panels?|panes?|menus?|tabs?|icons?|animations?|spacing|padding|margins?|mobile|responsive|"
    r"dark\s+mode|light\s+mode|header|footer|card|cards|widgets?|tooltips?|dropdowns?|inputs?|forms?|"
    r"chat\s+box|text\s?box|logo|background|borders?|css|tailwind|view|views|window"
)
_CODE_NOUNS = (
    r"functions?|methods?|class(?:es)?|modules?|endpoints?|api|routes?|router|tests?|scripts?|code|codebase|"
    r"bugs?|features?|database|schema|queries|query|hooks?|props?|state|backend|frontend|server|handler|config"
)
_CHANGE_VERBS = (
    r"mov(?:e|es|ed|ing)|put(?:s|ting)?|chang(?:e|es|ed|ing)|mak(?:e|es|ing)|add(?:s|ed|ing)?|"
    r"remov(?:e|es|ed|ing)|hid(?:e|es|ing)|show(?:s|ing)?|resiz(?:e|es|ed|ing)|align(?:s|ed|ing)?|"
    r"swap(?:s|ped|ping)?|restyl(?:e|es|ed|ing)|redesign(?:s|ed|ing)?|implement(?:s|ed|ing)?|"
    r"code\s+(?:it|that|this|up)|cod(?:e|ing)|build(?:s|ing)?|shift(?:s|ed|ing)?|relocat(?:e|ing)|"
    r"switch(?:es|ed|ing)?|replac(?:e|es|ed|ing)|rearrang(?:e|es|ed|ing)|tweak(?:s|ed|ing)?|"
    r"fix(?:es|ed|ing)?|updat(?:e|es|ed|ing)|refactor(?:s|ed|ing)?|renam(?:e|es|ed|ing)|"
    r"turn\s+(?:\w+\s+)?into|get\s+rid\s+of"
)
_UI_NOUN_RE = re.compile(rf"\b(?:{_UI_NOUNS})\b", re.IGNORECASE)
_CODE_NOUN_RE = re.compile(rf"\b(?:{_CODE_NOUNS})\b", re.IGNORECASE)
_CHANGE_VERB_RE = re.compile(rf"\b(?:{_CHANGE_VERBS})\b", re.IGNORECASE)
_SHOW_ME = re.compile(r"\bshow\s+(me|us)\b", re.IGNORECASE)

# file_organization needs real file/folder words (not "the bar with agents tasks models files and activity")
_FILE_NOUNS = re.compile(
    r"\b(files?|folders?|downloads|desktop|papers|pdfs?|documents|docs|screenshots|photos|directory|directories)\b",
    re.IGNORECASE,
)
_FILE_ORG_VERBS = re.compile(
    r"\b(organi[sz]e|sort|declutter|tidy|clean\s*up|arrange|dedupe|deduplicate|rename|group|archive|file\s+away)\b",
    re.IGNORECASE,
)


def is_change_request(message: str, *, code_nouns: bool = False) -> bool:
    """Change verb + UI noun (or code noun when `code_nouns`), and not a "how do I ..." question."""
    text = strip_polite(_norm(message))
    if _QUESTION_START.search(text) and not re.match(r"^(can|could|would|will)\b", text, re.IGNORECASE):
        return False
    verbs = [m for m in _CHANGE_VERB_RE.finditer(text)
             if not (m.group(0).lower().startswith("show") and _SHOW_ME.match(text, m.start()))]
    if not verbs:
        return False
    if _UI_NOUN_RE.search(text):
        return True
    return code_nouns and bool(_CODE_NOUN_RE.search(text))


def is_file_organization(message: str) -> bool:
    text = _norm(message)
    return bool(_FILE_NOUNS.search(text)) and (bool(_FILE_ORG_VERBS.search(text)) or _any(_FILE_ORG, text.lower()))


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

# "pantheon localhost isn't working, refresh it" / "start the site" / "restart the dev server":
# a dev-server action TanayOS does itself, not a coding task for Claude.
_SITE = r"(localhost|local\s*host|site|website|web\s*app|dev\s*server|devserver|server)"
_SITE_ACTION = _c(
    rf"\b{_SITE}\b.*\b(is\s*n'?t|isnt|not|won'?t|doesn'?t|stopped|down|dead|broken|expired|timed?\s*out)\b.*\b(work|working|load|loading|up|running|respond|responding|open|opening)?",
    rf"\b(refresh|reload|restart|start|boot|bring\s+up|spin\s+up|relaunch|kick)\b.*\b{_SITE}\b",
    rf"\b{_SITE}\b.*\b(refresh|reload|restart|start|bring\s+(it\s+)?up)\b",
    rf"\b(open|pull\s+up|bring\s+up|show\s+me|launch|go\s+to)\b(\s+up)?\b.*\b{_SITE}\b",
)
_CODE_WORDS = _c(r"\b(agent|page|screen|bug|error|crash|exception|feature|component|function|api|endpoint|layout|button|style|css|test|migration|schema)\b")


def is_site_action(text: str) -> bool:
    """Dev-server action (start/restart/'it's down') with no sign of an actual code change."""
    return _any(_SITE_ACTION, text) and not _any(_CODE_WORDS, text)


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
    t = re.sub(r"^(?:and|also|now|then|plus)\b[\s,]+", "", t, flags=re.IGNORECASE)  # "and make the buttons bigger"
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

def apply_rules(
    message: str, projects: list[ProjectConfig], *, has_image: bool = False,
    current_project: ProjectConfig | None = None,
) -> RouterDecision:
    """`current_project`: the project of the chat the message was typed in (sticky context). A message that doesn't
    clearly name another project is about it — except general questions, which get no project."""
    raw = _norm(message)
    text = strip_polite(raw)
    low = text.lower()
    named = mentioned_project(raw, projects, current_project)
    project = named or current_project
    sticky = named is None and current_project is not None
    in_chat = f" (current {current_project.name} chat)" if sticky and current_project is not None else ""

    def dec(intent: str, conf: float, reason: str, proj: ProjectConfig | None = None, *,
            no_project: bool = False) -> RouterDecision:
        p = None if no_project else (proj or project)
        return make_decision(intent, project=p, message=raw, confidence=conf, reason=reason + (in_chat if p else ""))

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

    # dev-server actions on a project ("pantheon localhost isn't working, refresh it") are handled by
    # TanayOS directly (ensure/restart the dev server), never by a Claude session.
    if project is not None and is_site_action(low):
        return dec("command", 0.9, f"start/refresh {project.name}'s local site")

    # UI / code change on a project ("on tanayos ... put the bottom bar on the left") is a coding task,
    # even when it doesn't start with a verb.
    ui_change = project is not None and is_change_request(text)

    # 3. state questions (skip when the message is an imperative coding request)
    if not imperative_coding and not ui_change:
        if _any(_USAGE_STRONG, low) or _USAGE_WEAK.match(low):
            return dec("usage_query", 0.9, "asks about Claude/model usage or limits")
        if _any(_SYSTEM, low):
            return dec("system_query", 0.9, "asks about running agents / tasks / project state")

    # 4. deterministic commands ("stop the agents", "start the dev server for pantheon")
    if _any(_COMMAND, low) and not (coding_signal and re.search(r"\b(fix|implement|add|change|debug|refactor|update)\b", low)):
        if not low.startswith("open") or project is not None:
            return dec("command", 0.85, "start/stop/open command")

    # 5. file organization (no project named, files/folders words)
    if named is None and _any(_FILE_ORG, low):
        return dec("file_organization", 0.85, "organize files/folders")

    # 6. coding
    if ui_change and project is not None:
        return dec("coding_task", 0.9 if imperative_coding else 0.85, f"UI/code change for {project.name}")
    if coding_signal and project is not None:
        conf = 0.9 if imperative_coding else 0.85
        if sticky:  # "the bug in my essay" inside a project chat: let the local model (with the chat hint) decide
            conf = 0.9 if imperative_coding else 0.75
        return dec("coding_task", conf, f"coding request for {project.name}")
    if coding_signal and project is None:
        return dec("general_question", 0.5, "looks like coding but no project matched")

    # 7. research
    if _any(_RESEARCH, low):
        return dec("research", 0.75, "research request")

    # 8. questions
    if named is not None:
        return dec("simple_question", 0.7, f"question about {named.name}")
    if _any(_MATHY, low):
        return dec("general_question", 0.85, "math / homework question", no_project=True)
    if sticky and current_project is not None:
        # about the project or a general question? The local model decides (it gets the current-chat hint).
        return dec("simple_question", 0.6, f"question in the {current_project.name} chat")
    if _QUESTION_START.search(low) or raw.endswith("?"):
        return dec("general_question", 0.7, "general question", no_project=True)
    return dec("general_question", 0.4, "unclear", no_project=True)


# ---------- after the LLM: belt and braces ----------

def enforce_change_requests(
    decision: RouterDecision, message: str, projects: list[ProjectConfig],
    current_project: ProjectConfig | None = None,
) -> RouterDecision:
    """Never answer a change request about a project with a local-model "plan": a project + change verb +
    UI/code noun is a coding task whatever the model said. file_organization needs file/folder words."""
    project = next((p for p in projects if p.id == decision.project), None)
    if project is None:
        project = mentioned_project(message, projects, current_project)
    if project is None and decision.intent in ("simple_question", "file_organization", "research"):
        project = current_project
    if decision.intent in ("simple_question", "file_organization", "research") and project is not None \
            and is_change_request(message, code_nouns=True):
        return make_decision(
            "coding_task", project=project, message=message, confidence=decision.confidence,
            reason=f"{decision.reason} → change request for {project.name}, upgraded to coding_task".strip(" →"),
            decided_by=decision.decided_by,
        )
    if decision.intent == "file_organization" and not is_file_organization(message):
        intent = "simple_question" if project is not None else "general_question"
        return make_decision(
            intent, project=project, message=message, confidence=min(decision.confidence, 0.6),
            reason=f"{decision.reason} (no files/folders mentioned → {intent})", decided_by=decision.decided_by,
        )
    return decision


# ---------- conversation follow-ups ("yes", "implement that", "no no that's for tanayos") ----------

@dataclass
class FollowUp:
    kind: str  # "affirm" (bare yes/ok) | "action" (do it / implement that / code it up) | "correction" | "same_for"
    project: ProjectConfig | None = None  # project named in the follow-up, if any


_AFFIRM = r"(?:yes+|yeah+|yea|yep|yup|ya|sure|ok(?:ay)?|k|alright|right|correct|exactly|perfect|great|cool|nice|please|pls|absolutely|definitely|do\s+it)"
_ACTION = (
    r"(?:go\s+ahead|go\s+for\s+it|do\s+it|do\s+that|do\s+this|just\s+do\s+it|let'?s\s+do\s+it|lets\s+go|let'?s\s+go|"
    r"(?:implement|build|code|make|ship|start|fix|apply|run|execute|launch|finish)\s+(?:it|that|this|them|those|the\s+plan|that\s+plan)"
    r"(?:\s+(?:up|now|then|please|pls))?|code\s+it\s+up|figure\s+it\s+out|make\s+it\s+happen|"
    r"sounds\s+good|that\s+works|send\s+it|proceed|start\s+(?:the\s+)?(?:agent|claude|coding))"
)
_NO_PLAN = r"(?:i\s+)?(?:don'?t|do\s+not|dont)\s+need\s+(?:a\s+|the\s+|any\s+)?plan|no\s+plan|skip\s+the\s+plan|without\s+a\s+plan"
_FILLER = r"(?:idk|i\s+don'?t\s+know|dunno|just|then|now|and|so|please|pls|plz|ok|okay|yes|yeah|man|bro|lol|already|first)"
_FU_ACTION_RE = re.compile(rf"(?:^|[\s,.;!])(?:{_ACTION})(?=$|[\s,.;!?])", re.IGNORECASE)
_FU_NO_PLAN_RE = re.compile(_NO_PLAN, re.IGNORECASE)
_FU_AFFIRM_ONLY = re.compile(rf"^(?:{_AFFIRM})(?:[\s,.!]+(?:{_AFFIRM}|{_FILLER}))*[\s.!]*$", re.IGNORECASE)
_FU_AFFIRM_START = re.compile(rf"^(?:{_AFFIRM})\b", re.IGNORECASE)
_FU_CORRECTION = re.compile(
    r"^(?:no+|nah|nope|wait|sorry|oops)\b[\s,.!]*(?:(?:no+|nah|wait)\b[\s,.!]*)*"
    r"(?:(?:that'?s|thats|that\s+was|it'?s|its|it\s+was|this\s+is|i\s+meant|i\s+mean|meant|wrong\s+project)\b[\s,]*)?"
    r"(?:(?:for|on|in|about|to)\s+)?(?:the\s+)?",
    re.IGNORECASE,
)
_FU_SAME_FOR = re.compile(r"^(?:and\s+|now\s+|also\s+)?(?:(?:do\s+)?(?:the\s+)?same\s+(?:thing\s+)?(?:for|on|in)|same\s+for)\b",
                          re.IGNORECASE)
_FU_MAX_WORDS = 25


def detect_followup(message: str, projects: list[ProjectConfig]) -> FollowUp | None:
    """Messages that mostly point back at the previous request. Deterministic; no LLM."""
    raw = _norm(message)
    if not raw or raw.startswith("/"):
        return None
    text = strip_polite(raw)
    words = text.split()
    if not words or len(words) > _FU_MAX_WORDS:
        return None
    named = best_project(raw, projects)

    if _FU_SAME_FOR.match(text) and named is not None:
        return FollowUp("same_for", named)
    m = _FU_CORRECTION.match(text)
    if m and m.end() > 0 and named is not None:
        rest = text[m.end():]
        # the project is named right after "no no that's for" ("no no thats for tanay os moving ...")
        first = match_projects(rest, projects)
        if first and first[0].start == 0:
            return FollowUp("correction", named)
    if _FU_AFFIRM_ONLY.match(text):
        return FollowUp("affirm", named)
    # "yes implement that, i dont need a plan first" / "idk figure it out and code it up"
    if _FU_ACTION_RE.search(" " + text) or _FU_NO_PLAN_RE.search(text):
        # but not a fresh, self-contained request ("the 3d race wasn't working last time, fix it")
        if _content_words(text, projects) > _FU_MAX_CONTENT:
            return None
        return FollowUp("action", named)
    return None


_FU_MAX_CONTENT = 4
_STOP = set("""a an the i im i'm me my u you your it its it's that thats that's this these those them they to of for on in
at with and or but so just really pretty very quite kinda first then now already also too is are was be been being do
does did dont don't not no it'll ill i'll we we're lets let's please pls plz idk know think guess man bro lol ok okay
yes yeah yep sure fine simple easy straightforward obvious enough as well like thing stuff same go ahead""".split())


def _content_words(text: str, projects: list[ProjectConfig]) -> int:
    t = text
    for m in reversed(match_projects(t, projects)):
        t = t[:m.start] + " " + t[m.end:]
    t = _FU_ACTION_RE.sub(" ", " " + t)
    t = _FU_NO_PLAN_RE.sub(" ", t)
    words = re.findall(r"[a-z0-9']+", t.lower())
    return sum(1 for w in words if w not in _STOP)


# ---------- classes (course subtopics: "class-cs373") ----------

CLASS_MARKER = "class:"  # RouterDecision.tools entry naming the class a decision is about ("class:class-cs373")


@dataclass(frozen=True)
class ClassRef:
    """A course the user takes (docs/CONTRACTS.md "Classes"). `id` = "class-<code>", `code` = "cs373"."""
    id: str
    code: str
    name: str = ""  # "Data Mining & Machine Learning"
    aliases: tuple[str, ...] = ()
    has_folder: bool = False

    @property
    def label(self) -> str:
        m = re.match(r"^([a-z]+)(\d+)$", self.code)
        return f"{m.group(1).upper()} {m.group(2)}" if m else self.code.upper()


@dataclass
class ClassMatch:
    ref: ClassRef
    term: str
    start: int
    end: int
    by_code: bool  # matched the course code / id (strong), not just the name or an alias


_NAME_STOP = {"introduction", "intro", "to", "the", "of", "and", "&", "i", "ii", "in", "for", "a"}


def _class_terms(c: ClassRef) -> list[tuple[str, bool]]:
    """(term, by_code) pairs. Codes in every common spelling; the course name (and its part before "&"/"and",
    e.g. "data mining") when it's specific enough; the user's aliases."""
    terms: dict[str, bool] = {}
    m = re.match(r"^([a-z]+)(\d+)$", c.code)
    if m:
        d, n = m.groups()
        for t in (f"{d}{n}", f"{d} {n}", f"{d}-{n}", f"{d}{n}00", f"{d} {n}00", c.id):
            terms[t] = True
    else:
        terms[c.code] = True
    name = " ".join(c.name.lower().split())
    if name:
        parts = [name] + [p.strip() for p in re.split(r"\s+(?:&|and)\s+", name) if p.strip()]
        for p in parts:
            p = re.sub(r"^(introduction|intro)\s+to\s+(the\s+)?", "", p).strip()
            words = [w for w in p.split() if w not in _NAME_STOP]
            if len(words) >= 2 or (len(words) == 1 and len(words[0]) >= 9):
                terms.setdefault(p, False)
    for a in c.aliases:
        a = " ".join(a.lower().split())
        if len(a) >= 2:
            terms.setdefault(a, bool(re.fullmatch(r"[a-z]{2,5}[\s-]?\d{3}(00)?", a)))
    return sorted(terms.items(), key=lambda kv: -len(kv[0]))


def match_class(message: str, classes: list[ClassRef] | tuple[ClassRef, ...] | None) -> ClassMatch | None:
    """The class the message names ("cs373", "CS 373", "data mining", an alias), code mentions first."""
    if not classes:
        return None
    text = _norm(message)
    best: ClassMatch | None = None
    for c in classes:
        for term, by_code in _class_terms(c):
            for m in _term_regex(term).finditer(text):
                cand = ClassMatch(c, term, m.start(), m.end(), by_code)
                if best is None or (cand.by_code, cand.end - cand.start, -cand.start) > \
                        (best.by_code, best.end - best.start, -best.start):
                    best = cand
    return best


def _strong_project(message: str, projects: list[ProjectConfig]) -> ProjectMatch | None:
    """A project named by id/name or a distinctive alias (not "dashboard", "model", …)."""
    strong = [m for m in match_projects(message, projects) if m.primary or not is_generic_alias(m.term)]
    return max(strong, key=lambda m: (m.primary, m.end - m.start, -m.start)) if strong else None


_CLASS_CODE_NOUNS = re.compile(
    r"\b(scripts?|programs?|code|coding|functions?|notebooks?|jupyter|ipynb|python|java|c\+\+|matlab|"
    r"implementation|starter\s+code|unit\s+tests?|test\s+cases?|makefile|repo|folder|files?|\w+\.(?:py|ipynb|java|"
    r"cpp|c|h|r|m|js|ts|sql|tex|csv)|plots?\s+(?:for|of|in)|compile|segfault|traceback|stack\s*trace)\b",
    re.IGNORECASE)
_CLASS_CODING_VERBS = re.compile(
    r"^(?:write|implement|code|debug|fix|run|finish|complete|refactor|create|generate|make|build|set\s*up|"
    r"organi[sz]e|clean\s*up|add|update|change|edit|modify|convert|port|test|plot|train|optimi[sz]e|delete|remove|rename|"
    r"move|start\s+claude|"
    r"start\s+(?:an?\s+)?agent|open\s+claude)\b",
    re.IGNORECASE)


def is_class_coding(message: str) -> bool:
    """A request to do work in the class folder ("write a script for hw2", "debug my kmeans.py") rather than a
    homework question ("how does k-means work", "solve problem 3")."""
    text = strip_polite(_norm(message))
    text = re.sub(r"^(?:for|in|on)\s+(?:my\s+)?[a-z]{2,5}\s?-?\d{3}(?:00)?\b[\s,:]*", "", text, flags=re.IGNORECASE)
    if _QUESTION_START.search(text) and not re.match(r"^(can|could|would|will)\b", text, re.IGNORECASE):
        return False
    verb = bool(_CLASS_CODING_VERBS.search(text))
    noun = bool(_CLASS_CODE_NOUNS.search(text))
    if verb and noun:
        return True
    return verb and bool(re.search(r"\b(bug|error|exception|crash(es|ing)?|failing)\b", text, re.IGNORECASE))


def class_of(decision: RouterDecision | None) -> str | None:
    """The class id a decision is about (set by `route_class`)."""
    if decision is None:
        return None
    for t in decision.tools or []:
        if t.startswith(CLASS_MARKER):
            return t[len(CLASS_MARKER):]
    return None


def route_class(
    message: str, projects: list[ProjectConfig], classes: list[ClassRef] | tuple[ClassRef, ...] | None, *,
    current_class: str | ClassRef | None = None, has_image: bool = False,
) -> RouterDecision | None:
    """Class routing (deterministic). Returns None when the message isn't about a class.
    - A message naming a course by code ("cs373", "CS 373") is about that class; by name/alias ("data mining") only
      when it doesn't also name a project.
    - Inside a class chat (`current_class`), messages that name no project stick to the class.
    - State/usage questions and slash commands keep their normal routing.
    - Intent: coding_task when it asks for work in the class folder (and the class has one), image_question with an
      image, else general_question (answered by Gemini with the class directions in context)."""
    if not classes or message.lstrip().startswith("/"):
        return None
    cur = None
    if current_class is not None:
        cid = current_class.id if isinstance(current_class, ClassRef) else str(current_class)
        cur = next((c for c in classes if c.id == cid), None)
    named = match_class(message, classes)
    proj = _strong_project(message, projects)
    if named is None and cur is None:
        return None
    if named is not None and proj is not None and not (named.by_code and not proj.primary):
        return None  # names a project by its id/name (or the class only by name): the project wins
    if named is None and proj is not None:
        return None  # inside a class chat, a message about a project goes to that project
    cls = named.ref if named is not None else cur
    assert cls is not None
    base = apply_rules(message, projects, has_image=has_image)
    if base.intent in ("system_query", "usage_query") and base.confidence >= 0.85:
        return None
    where = "mentions" if named is not None else "in the"
    tail = f"{where} {cls.label}" + ("" if named is not None else " chat")
    if has_image:
        intent, reason = "image_question", f"image question · {tail}"
    elif is_class_coding(message):
        if cls.has_folder:
            intent, reason = "coding_task", f"work in the {cls.label} folder · {tail}"
        else:
            intent, reason = "general_question", f"coding help (no {cls.label} folder set) · {tail}"
    else:
        intent, reason = "general_question", f"class question · {tail}"
    d = make_decision(intent, project=None, message=message, confidence=0.9, reason=reason, decided_by="rules",
                      task_title=clean_title(message) if intent == "coding_task" else None)
    d.tools = [*d.tools, CLASS_MARKER + cls.id]
    return d
