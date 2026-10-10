"""Classes: the "Classes" group topic and one subtopic per course (docs/CONTRACTS.md "Classes").

Data model
- DB `topics` rows: the group `classes` (kind "group", no chat) and one row per class: id `class-<code>` (e.g.
  `class-cs373`), kind "class", parent "classes", title "CS 373 · Data Mining". Each class has exactly one chat,
  `chat-class-<code>` (one chat per topic).
- Per-class settings live in files under `<data_dir>/classes/<code>/`:
    class.json      {code, name, aliases, folder, created_at}
    directions.md   how to help (e.g. "explain step by step, don't give final answers for graded work")
    CLAUDE.md       extra instructions for Claude runs in the class folder
    context.md      syllabus notes, professor, grading
  `folder` defaults to `<classes root>/<CODE>` (PurdueSem5/CS373) when that folder exists.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GROUP_ID = "classes"
GROUP_TITLE = "Classes"
CLASS_PREFIX = "class-"
CLASS_KIND = "class"
SEED_META = "classes_seed_v1"
META_FILE = "class.json"
FILES = {"directions": "directions.md", "claude_md": "CLAUDE.md", "context": "context.md"}
FILE_LIMIT = 100_000  # chars per settings file

# Purdue catalog names for codes we can detect without asking (editable in Class settings).
CATALOG = {
    "cs373": "Data Mining & Machine Learning",
    "cs471": "Introduction to Artificial Intelligence",
    "cs439": "Introduction to Data Science",
    "cs251": "Data Structures and Algorithms",
    "cs252": "Systems Programming",
    "cs250": "Computer Architecture",
    "cs354": "Operating Systems",
    "cs381": "Introduction to the Analysis of Algorithms",
    "cs348": "Information Systems",
    "cs307": "Software Engineering I",
    "cs180": "Problem Solving and Object-Oriented Programming",
    "cs182": "Foundations of Computer Science",
    "cs240": "Programming in C",
    "ma261": "Multivariate Calculus",
    "ma265": "Linear Algebra",
    "stat350": "Introduction to Statistics",
    "stat416": "Probability",
}

DEFAULT_DIRECTIONS = """\
<!-- How should TanayOS help with this class? Edit freely. These are added to every answer in this class's chat. -->
- Explain step by step and show the reasoning, using this class's notation and methods.
- Keep answers at the level of the course; say which lecture/topic a method comes from when you can.
"""
DEFAULT_CONTEXT = """\
<!-- Syllabus notes: professor, TAs, grading, policies, topics covered so far. -->
"""
DEFAULT_CLAUDE_MD = """\
<!-- Extra instructions for Claude Code runs in this class's folder (e.g. "write a script for hw2").
     A CLAUDE.md inside the folder itself is read by Claude automatically; put anything else here. -->
"""
_DEFAULTS = {"directions": DEFAULT_DIRECTIONS, "context": DEFAULT_CONTEXT, "claude_md": DEFAULT_CLAUDE_MD}

_CODE_RE = re.compile(r"^\s*([A-Za-z]{2,5})[\s\-_]*(\d{3})(\d{2})?\s*$")
_FILE_CODE_RE = re.compile(r"\b([A-Z]{2,5})\s?(\d{3})(?:00)?\b")
# folder names that look like a course code: CS373, CS 471, MA-265, STAT350
_FOLDER_RE = re.compile(r"^([A-Za-z]{2,5})[\s\-_]?(\d{3})(?:00)?$")


# ------------------------------------------------------------------ codes

def normalize_code(raw: str | None) -> str | None:
    """"CS 373" / "cs37300" / "class-cs373" -> "cs373"; anything else -> None."""
    if not raw:
        return None
    raw = raw.strip()
    if raw.lower().startswith(CLASS_PREFIX):
        raw = raw[len(CLASS_PREFIX):]
    m = _CODE_RE.match(raw)
    if not m:
        return None
    return f"{m.group(1).lower()}{m.group(2)}"


def display_code(code: str) -> str:
    m = re.match(r"^([a-z]+)(\d+)$", code)
    return f"{m.group(1).upper()} {m.group(2)}" if m else code.upper()


def class_id(code: str) -> str:
    return CLASS_PREFIX + code


def code_of(class_or_id: str) -> str | None:
    return normalize_code(class_or_id)


def make_title(code: str, name: str | None) -> str:
    name = (name or "").strip()
    return f"{display_code(code)} · {name}" if name else display_code(code)


def code_variants(code: str) -> list[str]:
    """Ways people write the code: cs373, cs 373, cs-373, cs37300."""
    m = re.match(r"^([a-z]+)(\d+)$", code)
    if not m:
        return [code]
    d, n = m.groups()
    return [f"{d}{n}", f"{d} {n}", f"{d}-{n}", f"{d}{n}00", f"{d} {n}00"]


# ------------------------------------------------------------------ locations

def classes_root(orch) -> Path:
    """Where class folders live: $TANAYOS_CLASSES_ROOT, else the folder that holds the TanayOS repo (PurdueSem5)."""
    env = os.environ.get("TANAYOS_CLASSES_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    return Path(orch.settings.repo_root).resolve().parent


def data_root(orch) -> Path:
    return Path(orch.settings.data_dir) / "classes"


def class_dir(orch, code: str) -> Path:
    return data_root(orch) / code


def default_folder(orch, code: str) -> Path | None:
    root = classes_root(orch)
    m = re.match(r"^([a-z]+)(\d+)$", code)
    if not m or not root.is_dir():
        return None
    want = {f"{m.group(1)}{m.group(2)}", f"{m.group(1)} {m.group(2)}", f"{m.group(1)}-{m.group(2)}",
            f"{m.group(1)}_{m.group(2)}", f"{m.group(1)}{m.group(2)}00"}
    try:
        for d in sorted(root.iterdir()):
            if d.is_dir() and d.name.lower() in want:
                return d
    except OSError:
        return None
    return None


# ------------------------------------------------------------------ model

@dataclass
class ClassInfo:
    id: str
    code: str
    title: str
    name: str = ""
    aliases: list[str] = field(default_factory=list)
    folder: str | None = None
    folder_exists: bool = False
    folder_has_claude_md: bool = False
    conversation_id: str = ""
    parent: str = GROUP_ID
    created_at: str | None = None

    @property
    def display(self) -> str:
        return display_code(self.code)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["display_code"] = self.display
        d["kind"] = CLASS_KIND
        return d


def _read_meta(orch, code: str) -> dict[str, Any]:
    p = class_dir(orch, code) / META_FILE
    try:
        data = json.loads(p.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_meta(orch, code: str, meta: dict[str, Any]) -> None:
    d = class_dir(orch, code)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (META_FILE + ".tmp")
    tmp.write_text(json.dumps(meta, indent=2, sort_keys=True))
    tmp.replace(d / META_FILE)


def _info(orch, row) -> ClassInfo:
    code = normalize_code(row["id"]) or row["id"][len(CLASS_PREFIX):]
    meta = _read_meta(orch, code)
    folder = meta.get("folder")
    if folder is None and not meta.get("folder_cleared"):
        f = default_folder(orch, code)
        folder = str(f) if f else None
    fpath = Path(folder).expanduser() if folder else None
    exists = bool(fpath and fpath.is_dir())
    return ClassInfo(
        id=row["id"], code=code, title=row["title"], name=str(meta.get("name") or ""),
        aliases=[str(a) for a in meta.get("aliases") or [] if str(a).strip()],
        folder=folder, folder_exists=exists, folder_has_claude_md=bool(exists and (fpath / "CLAUDE.md").is_file()),
        conversation_id=f"chat-{row['id']}", parent=row["parent"] or GROUP_ID, created_at=row["created_at"],
    )


def list_classes(orch) -> list[ClassInfo]:
    try:
        rows = orch.db.child_topics(GROUP_ID)
    except Exception:  # an older DB layer without subtopics
        return []
    return [_info(orch, r) for r in rows if (r["kind"] or "") == CLASS_KIND]


def get_class(orch, ref: str | None) -> ClassInfo | None:
    """By id ("class-cs373") or code ("cs373", "CS 373")."""
    code = normalize_code(ref)
    if not code:
        return None
    row = orch.db.topic_row(class_id(code))
    if row is None or (row["kind"] or "") != CLASS_KIND:
        return None
    return _info(orch, row)


def is_class_topic(orch, topic: str | None) -> bool:
    return bool(topic and topic.startswith(CLASS_PREFIX) and get_class(orch, topic) is not None)


# ------------------------------------------------------------------ files

def read_file(orch, code: str, key: str) -> str:
    try:
        return (class_dir(orch, code) / FILES[key]).read_text()
    except OSError:
        return ""


def write_file(orch, code: str, key: str, text: str) -> None:
    d = class_dir(orch, code)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (FILES[key] + ".tmp")
    tmp.write_text(text[:FILE_LIMIT])
    tmp.replace(d / FILES[key])


def strip_comments(text: str) -> str:
    """Settings text without the editor's `<!-- hints -->`."""
    return re.sub(r"<!--.*?-->", "", text or "", flags=re.S).strip()


def settings_of(orch, code: str) -> dict[str, str]:
    return {k: read_file(orch, code, k) for k in FILES}


# ------------------------------------------------------------------ CRUD

class ClassError(ValueError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_group(orch) -> None:
    orch.db.ensure_group_topic(GROUP_ID, GROUP_TITLE)


def _clean_aliases(aliases: list[str] | None, code: str) -> list[str]:
    out: list[str] = []
    variants = set(code_variants(code))
    for a in aliases or []:
        a = " ".join(str(a).lower().split())[:60]
        if len(a) >= 2 and a not in variants and a not in out:
            out.append(a)
    return out[:20]


def create_class(orch, code_raw: str, *, name: str | None = None, folder: str | None = None,
                 aliases: list[str] | None = None, directions: str | None = None, context: str | None = None,
                 claude_md: str | None = None) -> ClassInfo:
    code = normalize_code(code_raw)
    if not code:
        raise ClassError(422, f"{code_raw!r} doesn't look like a course code (e.g. CS 373)")
    cid = class_id(code)
    if orch.db.topic_row(cid) is not None:
        raise ClassError(409, f"{display_code(code)} already exists")
    ensure_group(orch)
    name = (name or "").strip()[:80] or CATALOG.get(code, "")
    meta: dict[str, Any] = {"code": code, "name": name, "aliases": _clean_aliases(aliases, code), "created_at": _now()}
    if folder is not None and folder.strip():
        meta["folder"] = str(Path(folder.strip()).expanduser())
    _write_meta(orch, code, meta)
    for key, given in (("directions", directions), ("context", context), ("claude_md", claude_md)):
        if given is not None or not (class_dir(orch, code) / FILES[key]).exists():
            write_file(orch, code, key, given if given is not None else _DEFAULTS[key])
    title = make_title(code, name)
    orch.db.create_topic(cid, title, None, parent=GROUP_ID, kind=CLASS_KIND)
    orch.db.ensure_topic_chat(cid, title)
    return get_class(orch, cid)  # type: ignore[return-value]


def update_class(orch, ref: str, *, name: str | None = None, folder: str | None = None,
                 aliases: list[str] | None = None, directions: str | None = None, context: str | None = None,
                 claude_md: str | None = None) -> ClassInfo:
    info = get_class(orch, ref)
    if info is None:
        raise ClassError(404, f"class {ref!r} not found")
    meta = _read_meta(orch, info.code) or {"code": info.code, "created_at": _now()}
    if name is not None:
        meta["name"] = name.strip()[:80]
    if aliases is not None:
        meta["aliases"] = _clean_aliases(aliases, info.code)
    if folder is not None:
        f = folder.strip()
        if f:
            meta["folder"] = str(Path(f).expanduser())
            meta.pop("folder_cleared", None)
        else:  # explicit "no folder"
            meta.pop("folder", None)
            meta["folder_cleared"] = True
    _write_meta(orch, info.code, meta)
    for key, given in (("directions", directions), ("context", context), ("claude_md", claude_md)):
        if given is not None:
            write_file(orch, info.code, key, given)
    if name is not None:
        orch.db.rename_topic(info.id, make_title(info.code, meta.get("name")))  # the class chat is renamed with it
    return get_class(orch, info.id)  # type: ignore[return-value]


def delete_class(orch, ref: str, *, keep_files: bool = False) -> dict[str, Any]:
    """Delete the class subtopic, its chat + messages (the UI confirms first) and its settings files."""
    info = get_class(orch, ref)
    if info is None:
        raise ClassError(404, f"class {ref!r} not found")
    n = orch.db.delete_topic(info.id)
    if not keep_files:
        shutil.rmtree(class_dir(orch, info.code), ignore_errors=True)
    return {"deleted": info.id, "deleted_conversation_id": info.conversation_id, "deleted_messages": n["messages"]}


# ------------------------------------------------------------------ detection + seed

def _alt_codes(folder: Path, code: str) -> list[str]:
    """Other course codes the folder's files mention (CS471 holding "CS 43900 Homework 4" -> cs439)."""
    seen: list[str] = []
    try:
        names = [p.name for p in folder.iterdir()]
        for p in folder.iterdir():
            if p.is_dir() and not p.name.startswith("."):
                names += [q.name for q in list(p.iterdir())[:50]]
    except OSError:
        return []
    for n in names:
        for m in _FILE_CODE_RE.finditer(n):
            c = f"{m.group(1).lower()}{m.group(2)}"
            if c != code and c not in seen and normalize_code(c):
                seen.append(c)
    return seen[:3]


def detect_folders(orch) -> list[dict[str, Any]]:
    """Folders under the classes root that look like course codes (CS373, CS471; not Finance or TanayOS)."""
    root = classes_root(orch)
    out = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return []
    for d in entries:
        if not d.is_dir() or d.name.startswith("."):
            continue
        m = _FOLDER_RE.match(d.name)
        if not m:
            continue
        code = f"{m.group(1).lower()}{m.group(2)}"
        out.append({"code": code, "display_code": display_code(code), "folder": str(d),
                    "name": CATALOG.get(code, ""), "alt_codes": _alt_codes(d, code),
                    "exists": orch.db.topic_row(class_id(code)) is not None})
    return out


def ensure_seeded(orch) -> list[str]:
    """Once (meta row `classes_seed_v1`): create the Classes group and a class for every course-code folder.
    Deleting a class later doesn't bring it back. Returns the ids created."""
    db = orch.db
    if db.one("SELECT 1 FROM meta WHERE key=?", (SEED_META,)) is not None:
        ensure_group(orch)
        return []
    ensure_group(orch)
    created = []
    for f in detect_folders(orch):
        if f["exists"]:
            continue
        aliases = []
        for alt in f["alt_codes"]:
            aliases += [alt, display_code(alt).lower()]
        try:
            info = create_class(orch, f["code"], folder=f["folder"], aliases=aliases)
            created.append(info.id)
        except ClassError:
            continue
    db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", (SEED_META, _now()))
    return created


# ------------------------------------------------------------------ routing refs

def class_refs(orch) -> list:
    """Lightweight refs for the router (tanayos_router.rules.ClassRef); [] when the router package is missing."""
    try:
        from tanayos_router.rules import ClassRef
    except ImportError:  # pragma: no cover
        return []
    refs = []
    for c in list_classes(orch):
        refs.append(ClassRef(id=c.id, code=c.code, name=c.name, aliases=tuple(c.aliases),
                             has_folder=c.folder_exists))
    return refs
