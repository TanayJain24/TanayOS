"""papers integration — see integrations/__init__.py for the plug-in contract.

Research paper reader: give it a PDF link (chat `/paper <url>`, "summarize this paper <url>", or the Papers page) and
Gemini reads the whole PDF (text, figures, tables) and returns a 1–2 sentence TL;DR plus a detailed summary.
- Storage: rows in data/papers.sqlite (papers_store.py); files in data/papers/<YYYY>/<MM>/<slug>/{paper.pdf,summary.md},
  plus data/papers/INDEX.md (every paper, newest first) so the library is readable without TanayOS.
- "Read" is manual: a paper becomes read only when the user clicks Mark read (UI) or sends `/paper read <id>`.
- Depth: summaries start beginner-friendly and get more technical per topic as papers with that tag are marked read
  (level 0 Beginner … 4 Expert, LEVEL_THRESHOLDS). Re-summarize an old paper to rewrite it at your current depth.
- REST: /api/integrations/papers (list/search, add, get, pdf, mark read, note/tags, retry, delete).
"""
from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
import logging
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse, urlunparse

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from tanayos_core.models import ChatAttachment, ChatMessage, Event, UsageRecord

from .papers_store import MAX_NOTE, PapersStore, clean_tags, now_iso, slugify

log = logging.getLogger("tanayos.papers")

router = APIRouter(prefix="/api/integrations/papers", tags=["papers"])

MAX_PDF_BYTES = 19 * 1024 * 1024  # Gemini inline requests are capped at ~20 MB
FETCH_TIMEOUT_S = 60.0
GEMINI_TIMEOUT_S = 180.0  # a long paper can take a minute or two
USER_AGENT = "Mozilla/5.0 (Macintosh) TanayOS-paper-reader/1.0"

_stores: dict[str, PapersStore] = {}
_jobs: set[asyncio.Task] = set()


def store_for(orch) -> PapersStore:
    path = Path(orch.settings.data_dir) / "papers.sqlite"
    st = _stores.get(str(path))
    if st is None:
        st = _stores[str(path)] = PapersStore(path)
    return st


# ---------------------------------------------------------------- links

class PaperError(Exception):
    """A user-facing failure (bad link, not a PDF, too big, Gemini unavailable…)."""


class BusyError(PaperError):
    """Every Gemini model was overloaded (503) or timed out: worth waiting and trying again."""


# free-tier Gemini is often "experiencing high demand" for a few minutes: the background job waits and retries
BUSY_RETRY_DELAYS_S = (30.0, 90.0, 180.0)


ARXIV_RE = re.compile(r"^/(?:abs|pdf|html)/([a-z\-]+(?:\.[A-Z]{2})?/\d{7}|\d{4}\.\d{4,5})(v\d+)?(?:\.pdf)?/?$", re.I)


def normalize(url: str) -> tuple[str, str, str]:
    """(original url, direct PDF url, dedupe key). arXiv abs/html pages and OpenReview forum links become PDF links."""
    url = (url or "").strip().strip("<>")
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise PaperError("That doesn't look like a web link — send the paper's PDF URL (https://…).")
    host = p.netloc.lower().removeprefix("www.")
    if host in ("arxiv.org", "export.arxiv.org"):
        m = ARXIV_RE.match(p.path)
        if m:
            aid, ver = m.group(1), m.group(2) or ""
            return url, f"https://arxiv.org/pdf/{aid}{ver}", f"arxiv:{aid.lower()}"
    if host == "openreview.net":
        oid = (parse_qs(p.query).get("id") or [""])[0]
        if oid:
            return url, f"https://openreview.net/pdf?id={oid}", f"openreview:{oid}"
    clean = urlunparse(p._replace(fragment=""))
    return url, clean, f"url:{clean}"


URL_RE = re.compile(r"https?://[^\s<>()\"']+")


async def fetch_pdf(url: str) -> bytes:
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=FETCH_TIMEOUT_S,
                                     headers={"User-Agent": USER_AGENT, "Accept": "application/pdf,*/*"}) as c:
            async with c.stream("GET", url) as r:
                if r.status_code in (401, 403):
                    raise PaperError(f"That site needs you to be logged in or blocks automatic downloads (HTTP "
                                     f"{r.status_code}). Download the PDF in your browser, then use Upload PDF on the Papers page.")
                if r.status_code >= 400:
                    raise PaperError(f"Couldn't download the PDF (HTTP {r.status_code}).")
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_PDF_BYTES:
                        raise PaperError("That PDF is over 19 MB — too big to send to Gemini in one go.")
    except httpx.HTTPError as exc:
        raise PaperError(f"Couldn't download the PDF ({exc.__class__.__name__}).") from exc
    data = bytes(buf)
    if not data.lstrip()[:5].startswith(b"%PDF"):
        raise PaperError("That link returned a web page, not a PDF. Use the direct PDF link (often a “PDF” button).")
    return data


# ---------------------------------------------------------------- Gemini

# ---- depth: summaries get more technical as you read more papers on the same topics
# A topic's level comes from how many papers with that tag you've marked read; a paper is written at the highest level
# among its tags (Gemini still teaches any concept from a topic you haven't read about yet).
LEVEL_THRESHOLDS = (1, 3, 6, 10)  # papers read on a topic to reach level 1, 2, 3, 4
MAX_LEVEL = len(LEVEL_THRESHOLDS)
LEVEL_NAMES = ("Beginner", "Familiar", "Intermediate", "Advanced", "Expert")
FAMILIAR_TOPICS = 40  # at most this many of your most-read topics go into the prompt


def level_for_count(n: int) -> int:
    return sum(1 for t in LEVEL_THRESHOLDS if n >= t)


def depth_for(counts: dict[str, int], tags: list[str]) -> int:
    return max((level_for_count(counts.get(t, 0)) for t in tags), default=0)


SYSTEM = """You explain research papers to a college CS student. How much background they have depends on the topic:
the prompt says which topics they have already read papers on and how deep the summary must go. Match that depth —
don't over-explain what they know, and never skip teaching something they haven't seen.
Read the WHOLE attached PDF, including figures and tables. Be accurate: only state results that are in the paper,
and give the section/table/figure they come from in parentheses, e.g. (§4.2, Table 3). Never invent numbers.
Write math as plain text with Unicode (e.g. O(n²·d), softmax(QKᵀ/√d_k)·V) — never LaTeX or $…$, it isn't rendered.
Return JSON only, matching the schema."""

_GLOSSARY = """  ## Key terms
     A mini glossary: each term in **bold** followed by a one-sentence definition."""

LEVEL_GUIDES: tuple[str, ...] = (
    # 0 — Beginner: new to the topic
    """Depth: BEGINNER — the reader is smart but NOT an expert in this field and has read nothing on it yet.
Write like a good teacher talking to a friend: plain everyday words, short sentences, concrete examples and
analogies. Explain every piece of jargon the first time it appears and briefly teach prerequisite ideas first.
When you give a number, say what it means in plain terms (e.g. "2.9 points more accurate — roughly 3 more right
answers out of every 100").
summary_md: ~1000–1500 words of Markdown with exactly these sections:
  ## The big idea
     3–5 sentences, as if explaining to a friend over lunch. Include one everyday analogy.
  ## Background you need
     The 2–4 concepts someone must know to follow the paper, each explained simply in a short bullet.
  ## The problem
     What was broken or missing before, and why anyone should care. Use a concrete example.
  ## How it works
     Step by step (numbered list), in plain words. For each step say what it does AND why it helps.
  ## What they found
     The main results as bullets; for each, what the number means in plain terms. Cite sections/tables/figures.
  ## Limitations
     What it doesn't do well or what's still unknown, simply put.
  ## Why it matters
     The real-world takeaway and where this could be used.
""" + _GLOSSARY + """
  Use short paragraphs and bullet points. Prefer clarity over completeness.""",
    # 1 — Familiar: read a paper or two on it
    """Depth: FAMILIAR — the reader has read a paper or two on this topic, so they know its most basic vocabulary.
Still clear and friendly, but don't re-teach the topic's basics; explain anything specific to THIS paper. Analogies
only where they really help. Give the key numbers with a short note on what they mean and what they're compared to.
summary_md: ~1200–1700 words of Markdown with exactly these sections:
  ## The big idea
     3–4 sentences.
  ## Background you need
     Only the 1–3 ideas specific to this paper they probably haven't met yet (skip the topic's basics).
  ## The problem
     What was missing before, and which earlier approaches fall short and why.
  ## How it works
     Numbered steps; for each, what it does, why it helps, and the key design choice. Name the main components
     (models, losses, data) concretely.
  ## What they found
     Main results with the actual numbers and the baselines they beat (cite tables/figures).
  ## Limitations
  ## Why it matters
""" + _GLOSSARY + """ (only terms new in this paper)""",
    # 2 — Intermediate
    """Depth: INTERMEDIATE — the reader has read several papers on this topic. Use the field's standard terminology
without defining it (still define terms this paper introduces). No analogies. Be precise about the method.
summary_md: ~1500–2200 words of Markdown with exactly these sections:
  ## The idea
     The core contribution in 2–3 sentences, stated precisely.
  ## Context and prior work
     The closest prior approaches and exactly how this paper differs from them.
  ## Method
     Precise description: inputs/outputs, architecture or algorithm steps, the objective/loss and key equations
     (plain-text Unicode math), and the important design choices with the paper's justification for each.
  ## Experimental setup
     Datasets/benchmarks, models and sizes, baselines, metrics.
  ## Results
     The main numbers vs. baselines (cite tables/figures), including where it does NOT win.
  ## Ablations and analysis
     What each component contributes, per the paper's ablations.
  ## Limitations and open questions
  ## Takeaways
     What a practitioner in this area should remember.""",
    # 3 — Advanced
    """Depth: ADVANCED — the reader has read many papers on this topic, like a grad student working in the area.
Be technical and dense: no hand-holding, no analogies, no definitions of standard field concepts. Include the
details someone would need to really understand and critique the work.
summary_md: ~2000–2800 words of Markdown with exactly these sections:
  ## Contribution
     The precise claims of the paper, as a short list.
  ## Relation to prior work
     Specific prior methods (by name) and the exact technical delta from each.
  ## Method
     Full technical detail: formal problem setup and notation, architecture/algorithm (step-by-step or
     pseudocode-style), the objective/loss and all key equations (plain-text Unicode math), training/inference
     procedure, complexity/cost, and the assumptions it relies on.
  ## Implementation details
     Hyperparameters, model sizes, compute, data processing, prompts or other specifics the paper reports.
  ## Experiments and results
     Every main experiment: datasets, baselines, metrics, and the exact numbers (cite tables/figures), including
     variance/significance if reported and the cases where it loses.
  ## Ablations and analysis
  ## Critique
     Weaknesses in the method or evaluation, confounds, missing baselines, threats to validity.
  ## Open questions""",
    # 4 — Expert
    """Depth: EXPERT — the reader is deeply read in this topic. Write a complete, reviewer-level technical digest:
include ALL the technical details in the paper. Dense and exact; no analogies, no explanations of field-standard
concepts, no filler. Prefer completeness over brevity.
summary_md: ~2500–3500 words of Markdown with exactly these sections:
  ## Contribution
     The precise claims, each with the evidence the paper gives for it.
  ## Relation to prior work
     Specific prior methods (by name) and the exact technical delta from each; what is genuinely novel.
  ## Formal setup
     Notation, problem definition, and assumptions.
  ## Method
     Everything: architecture/algorithm in pseudocode-level detail, all key equations and objectives (plain-text
     Unicode math), training and inference procedures, complexity, and any theorems with their proof idea.
  ## Implementation and reproducibility
     All hyperparameters, model sizes, compute budget, data and preprocessing, prompts, and what's released
     (code/weights/data); note anything needed to reproduce that the paper leaves out.
  ## Experiments and results
     Every experiment and table: setup, baselines, metrics, exact numbers, variance/significance, and losses.
  ## Ablations and analysis
  ## Critique
     Methodological weaknesses, evaluation gaps, confounds, missing baselines, whether the claims are supported.
  ## Open questions and follow-ups""",
)


def familiarity_text(counts: dict[str, int]) -> str:
    known = sorted(((t, n) for t, n in counts.items() if n > 0), key=lambda kv: (-kv[1], kv[0]))[:FAMILIAR_TOPICS]
    if not known:
        return "The reader hasn't marked any papers read yet."
    return "\n".join(f"- {t}: {n} read → level {level_for_count(n)} ({LEVEL_NAMES[level_for_count(n)]})"
                     for t, n in known)


def build_prompt(counts: dict[str, int], level: int | None = None) -> str:
    """The summary prompt. `level` given (a re-summarize: the paper's tags are known) → that depth. None (a new paper)
    → Gemini picks tags, reusing the reader's topics, and writes at the highest level among them."""
    top = max((level_for_count(n) for n in counts.values()), default=0)  # the deepest the reader could get
    if level is None and top == 0:
        level = 0
    lines = ["Summarize the attached paper.", ""]
    if counts:
        lines += ["Topics the reader has already read papers on (tag: papers read → depth level):",
                  familiarity_text(counts), ""]
    if level is None:
        lines += ["First choose the paper's tags. Then write at the depth of the HIGHEST level among its tags (level 0 "
                  "if none of them are listed above), and set `level` to that number. If the paper also leans on a "
                  "topic the reader hasn't read about, still teach those specific concepts simply."]
        guide = "\n\n".join(f"[If level {i}]\n{LEVEL_GUIDES[i]}" for i in range(top + 1))
    else:
        lines += [f"Write at depth level {level} ({LEVEL_NAMES[level]}) and set `level` to {level}."
                  + (" If the paper leans on a topic the reader hasn't read about, still teach those specific concepts "
                     "simply." if level else "")]
        guide = LEVEL_GUIDES[level]
    lines += ["", "Fields:",
              '- title, authors (in order; at most 8, then "et al."), year, venue (conference/journal, or "arXiv" / "" '
              "if unknown)",
              "- tags: 3–6 lowercase topic tags (e.g. \"reinforcement learning\", \"llm agents\")."
              + (" Reuse the reader's topic names above whenever one fits (same spelling) so their reading history "
                 "stays grouped; add new ones only for topics not covered." if counts else ""),
              "- level: the depth level you wrote summary_md at (0–4).",
              "- tldr: 1–2 sentences (max ~45 words): what they did and the main result, at that depth. "
              'No "This paper…".',
              "- summary_md, following the depth guide:", "", guide]
    return "\n".join(lines)


PROMPT = build_prompt({}, 0)  # the beginner prompt, as used before levels existed

SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING"},
        "authors": {"type": "ARRAY", "items": {"type": "STRING"}},
        "year": {"type": "INTEGER", "nullable": True},
        "venue": {"type": "STRING"},
        "tldr": {"type": "STRING"},
        "summary_md": {"type": "STRING"},
        "tags": {"type": "ARRAY", "items": {"type": "STRING"}},
        "level": {"type": "INTEGER"},
    },
    "required": ["title", "authors", "tags", "level", "tldr", "summary_md"],
    "propertyOrdering": ["title", "authors", "year", "venue", "tags", "level", "tldr", "summary_md"],
}


# Free-tier daily limits are per model (Flash ≈ 20/day, Flash Lite ≈ 500/day — see AI Studio → Rate limits), so
# summaries (one per paper, quality matters) and questions (many, short) use separate model lists from .env.
SUMMARY_MODELS_ENV = "PAPERS_GEMINI_MODEL"
ASK_MODELS_ENV = "PAPERS_ASK_GEMINI_MODEL"


def _gemini_client(orch, models_env: str = SUMMARY_MODELS_ENV):
    g = getattr(getattr(orch, "answerer", None), "gemini", None)
    if g is None or not hasattr(g, "generate"):
        raise PaperError("Gemini isn't loaded — check GEMINI_API_KEY in .env and the Doctor page.")
    if hasattr(g, "available") and not g.available():
        reason = g.unavailable_reason() if hasattr(g, "unavailable_reason") else "unavailable"
        raise PaperError(f"Gemini is unavailable right now ({reason}).")
    settings = getattr(g, "settings", None)
    if settings is None or not dataclasses.is_dataclass(settings):
        return g
    # same keys/quota counter, but a longer per-model timeout (and optionally different models) for whole papers
    from tanayos_router.gemini import GeminiClient
    s2 = dataclasses.replace(settings, gemini_model_timeout_s=max(settings.gemini_model_timeout_s, GEMINI_TIMEOUT_S))
    models = os.environ.get(models_env) or os.environ.get(SUMMARY_MODELS_ENV) or None
    return GeminiClient(s2, g.state, models=models, transport=getattr(g, "_transport", None))


def parse_result(text: str) -> dict[str, Any]:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        d = json.loads(t)
    except ValueError as exc:
        raise PaperError("Gemini's answer wasn't valid JSON — click Retry.") from exc
    if not isinstance(d, dict) or not str(d.get("tldr") or "").strip() or not str(d.get("summary_md") or "").strip():
        raise PaperError("Gemini returned an incomplete summary — click Retry.")
    year = d.get("year")
    try:
        year = int(year) if year not in (None, "") else None
    except (TypeError, ValueError):
        year = None
    try:
        level = min(max(int(d.get("level") or 0), 0), MAX_LEVEL)
    except (TypeError, ValueError):
        level = 0
    return {
        "title": str(d.get("title") or "").strip()[:300] or "Untitled paper",
        "authors": [str(a).strip() for a in (d.get("authors") or []) if str(a).strip()][:9],
        "year": year,
        "venue": str(d.get("venue") or "").strip()[:120] or None,
        "tldr": str(d["tldr"]).strip(),
        "summary_md": str(d["summary_md"]).strip(),
        "tags": clean_tags(d.get("tags")),
        "level": level,
    }


async def _generate(orch, pdf: bytes, prompt: str, system: str, *, what: str, kind: str,
                    models_env: str = SUMMARY_MODELS_ENV, **kw):
    """One Gemini call with the whole PDF attached. BusyError when every model was overloaded / timed out."""
    g = _gemini_client(orch, models_env)
    att = ChatAttachment(mime="application/pdf", data_b64=base64.b64encode(pdf).decode())
    try:
        r = await g.generate(prompt, system, images=[att], **kw)
    except Exception as exc:
        fails = getattr(exc, "failures", None) or []
        if fails and all(f.get("status") in ("overloaded", "timeout", "unreachable") for f in fails):
            raise BusyError("Gemini is overloaded right now (every model said “high demand”) — try again in a few "
                            "minutes.") from exc
        raise PaperError(f"Gemini couldn't {what}: {exc}") from exc
    finally:
        if g is not getattr(getattr(orch, "answerer", None), "gemini", None) and hasattr(g, "aclose"):
            await g.aclose()
    try:
        await orch.usage_sink(UsageRecord(provider="gemini", model=r.model, kind=kind,
                                          input_tokens=r.input_tokens, output_tokens=r.output_tokens,
                                          latency_ms=r.latency_ms))
    except Exception as exc:
        log.info("could not record paper usage: %r", exc)
    return r


async def call_gemini(orch, pdf: bytes, prompt: str = PROMPT) -> tuple[dict[str, Any], str]:
    r = await _generate(orch, pdf, prompt, SYSTEM, what="summarize it", kind="summary", max_output_tokens=16384,
                        response_mime_type="application/json", response_schema=SCHEMA)
    return parse_result(r.text), r.model


# ---------------------------------------------------------------- questions while reading

MAX_QUESTION = 2000
QA_HISTORY = 6  # earlier Q&A turns sent with a new question, so follow-ups ("what about step 2?") work
ASK_BUSY_RETRY_S = 8.0  # someone is waiting on the answer: one quick retry, not minutes

ASK_SYSTEM = """You are a patient tutor helping a college CS student who is reading the attached research paper and
may or may not know its field — the prompt says how familiar they are. Answer their question about the paper:
- Match their level: for a beginner, plain everyday words, short sentences, explain any jargon, an example or
  analogy when it helps; for someone experienced in the topic, be precise and technical and skip the basics.
- Ground answers in the paper and cite where (§3.2, Table 1, Fig. 4, Eq. 5). If the paper doesn't say, say so
  plainly, then you may add general background clearly marked "(not from the paper)".
- Never invent results or numbers. Say what numbers mean in plain terms.
- Keep it as short as the question allows: usually 1–3 short paragraphs or a few bullets, longer only if asked.
- Markdown is fine. Write math as plain text with Unicode (e.g. O(n²), √d_k) — never LaTeX or $…$."""


def ask_prompt(paper: dict[str, Any], history: list[dict[str, Any]], question: str) -> str:
    lvl = paper.get("level") or 0
    parts = [f"Paper: {paper['title']}", f"Reader's familiarity with this topic: level {lvl} of {MAX_LEVEL} "
             f"({LEVEL_NAMES[min(lvl, MAX_LEVEL)]}) — answer at that depth."]
    if paper.get("summary_md"):
        parts += ["", "The student has already read this summary of it:", paper["summary_md"][:6000]]
    if history:
        parts += ["", "Earlier questions in this reading session (oldest first):"]
        for h in history[-QA_HISTORY:]:
            parts += [f"Q: {h['question']}", f"A: {h['answer'][:1500]}", ""]
    parts += ["", f"New question: {question}"]
    return "\n".join(parts)


async def ask(orch, pid: str, question: str) -> dict[str, Any]:
    st = store_for(orch)
    paper = st.get(pid)
    if paper is None:
        raise PaperError("That paper was deleted.")
    question = (question or "").strip()
    if not question:
        raise PaperError("Ask a question first.")
    if len(question) > MAX_QUESTION:
        raise PaperError(f"Questions are limited to {MAX_QUESTION} characters.")
    f = pdf_file(st, paper)
    if f is None:
        raise PaperError("This paper has no saved PDF yet — wait for the summary to finish (or Retry).")
    pdf = f.read_bytes()
    prompt = ask_prompt(paper, st.list_qa(pid), question)
    for delay in (ASK_BUSY_RETRY_S, None):
        try:
            r = await _generate(orch, pdf, prompt, ASK_SYSTEM, what="answer that", kind="paper_qa",
                                models_env=ASK_MODELS_ENV, max_output_tokens=8192)
            break
        except BusyError:
            if delay is None:
                raise
            await asyncio.sleep(delay)
    item = st.add_qa(pid, question, r.text.strip(), r.model)
    _refresh_summary_file(st, paper)
    return item


# ---------------------------------------------------------------- files on disk

def _folder(st: PapersStore, paper: dict[str, Any]) -> Path:
    added = datetime.fromisoformat(paper["added_at"])
    slug = slugify(paper["title"] or paper["id"])
    return st.pdf_dir / f"{added:%Y}" / f"{added:%m}" / f"{slug}-{paper['id'][-4:]}"


def summary_markdown(p: dict[str, Any], qa: list[dict[str, Any]] | None = None) -> str:
    meta = ", ".join(x for x in [", ".join(p["authors"]), p["venue"] or "", str(p["year"] or "")] if x)
    lines = [f"# {p['title']}", "", f"*{meta}*" if meta else "", "", f"Link: {p['url']}", ""]
    if p["tags"]:
        lines += ["Tags: " + ", ".join(p["tags"]), ""]
    if p.get("level") is not None:
        lines += [f"Depth: {LEVEL_NAMES[min(p['level'], MAX_LEVEL)]} (level {p['level']}/{MAX_LEVEL})", ""]
    lines += [f"**TL;DR** {p['tldr']}", ""]
    if p.get("note"):
        lines += [f"**My takeaway:** {p['note']}", ""]
    lines += [p["summary_md"], ""]
    if qa:
        lines += ["## My questions", ""]
        for q in qa:
            lines += [f"**Q:** {q['question']}", "", q["answer"], ""]
    return "\n".join(lines)


def write_index(st: PapersStore) -> None:
    papers = [p for p in st.list() if p["status"] in ("summarized", "read")]
    out = ["# Papers", "", "Generated by TanayOS — newest first. Open the Papers page for search and full summaries.", ""]
    month = None
    for p in papers:
        when = p["read_at"] or p["summarized_at"] or p["added_at"]
        m = datetime.fromisoformat(when).strftime("%B %Y")
        if m != month:
            out += ["", f"## {m}", ""]
            month = m
        mark = "x" if p["status"] == "read" else " "
        rel = Path(p["pdf_path"]).parent.as_posix() + "/summary.md" if p.get("pdf_path") else ""
        title = f"[{p['title']}]({rel})" if rel else p["title"]
        out.append(f"- [{mark}] **{title}** ({p['year'] or 'n.d.'}) — {p['tldr']}")
    try:
        st.pdf_dir.mkdir(parents=True, exist_ok=True)
        (st.pdf_dir / "INDEX.md").write_text("\n".join(out) + "\n")
    except OSError as exc:
        log.error("could not write papers INDEX.md: %r", exc)


def _save_files(st: PapersStore, paper: dict[str, Any], pdf: bytes) -> str:
    folder = _folder(st, paper)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "paper.pdf").write_bytes(pdf)
    (folder / "summary.md").write_text(summary_markdown(paper, st.list_qa(paper["id"])))
    return (folder / "paper.pdf").relative_to(st.pdf_dir).as_posix()


def _refresh_summary_file(st: PapersStore, paper: dict[str, Any]) -> None:
    if not paper.get("pdf_path"):
        return
    try:
        (st.pdf_dir / paper["pdf_path"]).parent.joinpath("summary.md").write_text(
            summary_markdown(paper, st.list_qa(paper["id"])))
    except OSError as exc:
        log.error("could not update summary.md: %r", exc)


def pdf_file(st: PapersStore, paper: dict[str, Any]) -> Path | None:
    if not paper.get("pdf_path"):
        return None
    f = (st.pdf_dir / paper["pdf_path"]).resolve()
    if not f.is_relative_to(st.pdf_dir.resolve()) or not f.is_file():
        return None
    return f


# ---------------------------------------------------------------- the job

async def summarize(orch, pid: str) -> dict[str, Any]:
    st = store_for(orch)
    paper = st.get(pid)
    if paper is None:
        raise PaperError("That paper was deleted.")
    had_summary = bool(paper["summary_md"])  # a re-summarize: on failure, keep the old summary
    done = "read" if paper["read_at"] else "summarized"
    old = pdf_file(st, paper)
    try:
        pdf = old.read_bytes() if old is not None else await fetch_pdf(paper["pdf_url"])
        counts = st.read_counts(exclude=pid)  # this paper doesn't count toward its own depth
        level = depth_for(counts, paper["tags"]) if paper["tags"] else None  # re-summarize: topics already known
        prompt = build_prompt(counts, level)
        for delay in (*BUSY_RETRY_DELAYS_S, None):
            try:
                info, model = await call_gemini(orch, pdf, prompt)
                break
            except BusyError:
                if delay is None:
                    raise
                log.info("paper %s: Gemini busy, retrying in %.0fs", pid, delay)
                await asyncio.sleep(delay)
        # never deeper than the reader has earned on the tags it ended up with
        info["level"] = min(info["level"], max(depth_for(counts, info["tags"]), level or 0))
        paper = st.update(pid, **info, model=model, error=None) or paper
        rel = _save_files(st, paper, pdf)
        if old is not None and old.parent != (st.pdf_dir / rel).parent:
            shutil.rmtree(old.parent, ignore_errors=True)
        paper = st.update(pid, pdf_path=rel, status=done, summarized_at=now_iso()) or paper
    except Exception as exc:
        if not isinstance(exc, PaperError):
            log.exception("paper %s failed", pid)
        msg = str(exc) if isinstance(exc, PaperError) else f"Unexpected error: {exc!r}"
        if had_summary:
            paper = st.update(pid, status=done, error=f"Re-summarize failed: {msg}") or paper
        else:
            paper = st.update(pid, status="failed", error=msg) or paper
    write_index(st)
    await _publish(orch, paper)
    return paper


async def _publish(orch, paper: dict[str, Any]) -> None:
    try:
        await orch.bus.publish(Event(type="integration.updated", data={"integration": "papers", "id": paper["id"], "status": paper["status"]}))
    except Exception as exc:
        log.info("could not publish papers.updated: %r", exc)


def start_job(orch, pid: str, conversation_id: str | None = None) -> asyncio.Task:
    async def run():
        paper = await summarize(orch, pid)
        if conversation_id:
            await _post_result(orch, conversation_id, paper)

    t = asyncio.create_task(run(), name=f"paper:{pid}")
    _jobs.add(t)
    t.add_done_callback(_jobs.discard)
    return t


async def _post_result(orch, conversation_id: str, paper: dict[str, Any]) -> None:
    if paper["status"] == "failed":
        msg = _msg(conversation_id, f"I couldn't summarize that paper: {paper['error']}",
                   suggested_command=f"/paper retry {paper['id']}", suggested_label="Retry")
    else:
        msg = _msg(conversation_id, fmt_paper(paper), suggested_command=f"/paper read {paper['id']}",
                   suggested_label="Mark read")
    try:
        orch.db.save_chat(msg)
        await orch.bus.publish(Event(type="chat.message", data=msg.model_dump(mode="json")))
    except Exception as exc:
        log.error("could not post paper summary to chat: %r", exc)


# ---------------------------------------------------------------- chat

def _msg(conversation_id: str, content: str, **kw) -> ChatMessage:
    # no route on purpose: a "Mark read" button must not light up a project's "needs confirmation" attention
    return ChatMessage(conversation_id=conversation_id, role="assistant", content=content, provider="papers", **kw)


def fmt_paper(p: dict[str, Any]) -> str:
    who = p["authors"][0] + (" et al." if len(p["authors"]) > 1 else "") if p["authors"] else ""
    meta = " · ".join(x for x in [who, p["venue"] or "", str(p["year"] or "")] if x)
    return (f"**{p['title']}**" + (f"  \n{meta}" if meta else "") + f"\n\n{p['tldr']}\n\n"
            f"[Full summary](/papers?id={p['id']}) · saved to your library — click **Mark read** once you've read it.")


CMD_RE = re.compile(r"^\s*/papers?\b\s*(.*)$", re.S | re.I)
NL_RE = re.compile(r"^\s*(?:(?:can you|could you|pls|please)\s+)?(?:summari[sz]e|tl;?dr|read)\b"
                   r"(?:\s+(?:this|the|that|a|my))?(?:\s+(?:research\s+)?(?:paper|pdf|article))?\s*:?\s*"
                   r"(https?://\S+)\s*[.!?]?\s*$", re.I)


def _id_arg(st: PapersStore, arg: str) -> dict[str, Any] | None:
    a = arg.strip().split()[0] if arg.strip() else ""
    return st.get(a) if a else None


def _list_text(papers: list[dict[str, Any]], limit: int = 10) -> str:
    if not papers:
        return "No papers yet. Send `/paper <pdf link>` and I'll summarize it."
    lines = ["**Your papers** (newest first)", ""]
    for p in papers[:limit]:
        mark = "✓" if p["status"] == "read" else ("…" if p["status"] == "summarizing" else
                                                   ("✗" if p["status"] == "failed" else "○"))
        title = p["title"] or p["url"]
        lines.append(f"- {mark} [{title}](/papers?id={p['id']})" + (f" — {p['tldr']}" if p["tldr"] else ""))
    if len(papers) > limit:
        lines.append(f"\n…and {len(papers) - limit} more on the [Papers page](/papers).")
    return "\n".join(lines)


def check_pdf(data: bytes) -> None:
    if len(data) > MAX_PDF_BYTES:
        raise PaperError("That PDF is over 19 MB — too big to send to Gemini in one go.")
    if not data.lstrip()[:5].startswith(b"%PDF"):
        raise PaperError("That file isn't a PDF.")


async def add_upload(orch, pdf: bytes, *, url: str = "", filename: str = "") -> tuple[dict[str, Any], bool]:
    """A PDF the user downloaded themselves (sites that need a login, e.g. OpenReview papers under review).
    With `url`, it fills in that paper (e.g. one that failed with HTTP 403); otherwise it's keyed by file hash."""
    import hashlib
    check_pdf(pdf)
    st = store_for(orch)
    if url.strip():
        orig, pdf_url, key = normalize(url)
    else:
        name = re.sub(r"[^\w.\- ]+", "", filename or "")[:80] or "paper.pdf"
        orig = pdf_url = f"upload:{name}"
        key = "sha256:" + hashlib.sha256(pdf).hexdigest()
    existing = st.by_key(key)
    if existing is not None and existing["status"] != "failed":
        return existing, True
    paper = existing or st.create(url=orig, pdf_url=pdf_url, key=key)
    # stage the file in its own folder; summarize() reuses it and moves it next to summary.md
    staged = st.pdf_dir / "_incoming" / paper["id"] / "paper.pdf"
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_bytes(pdf)
    paper = st.update(paper["id"], pdf_path=staged.relative_to(st.pdf_dir).as_posix(), status="summarizing",
                      error=None) or paper
    start_job(orch, paper["id"])
    return paper, existing is not None


async def add_paper(orch, url: str, conversation_id: str | None = None) -> tuple[dict[str, Any], bool]:
    """(paper, existing). Starts the background summary for new papers (and for failed ones, as a retry)."""
    st = store_for(orch)
    orig, pdf_url, key = normalize(url)
    existing = st.by_key(key)
    if existing is not None:
        if existing["status"] == "failed":
            existing = st.update(existing["id"], status="summarizing", error=None) or existing
            start_job(orch, existing["id"], conversation_id)
        return existing, True
    paper = st.create(url=orig, pdf_url=pdf_url, key=key)
    start_job(orch, paper["id"], conversation_id)
    return paper, False


async def handle_chat(orch, req, decision) -> ChatMessage | None:
    text = getattr(req, "message", "") or ""
    conv = req.conversation_id
    m = CMD_RE.match(text)
    if m is None:
        nl = NL_RE.match(text)
        if nl is None:
            return None
        arg = nl.group(1)
        sub = "add"
    else:
        arg = m.group(1).strip()
        first = arg.split(None, 1)[0].lower() if arg else ""
        if not arg or first in ("list", "all"):
            sub = "list"
        elif first in ("read", "unread", "retry"):
            sub, arg = first, arg[len(first):].strip()
        elif first == "queue":
            sub = "queue"
        else:
            sub = "add"
            urls = URL_RE.findall(arg)
            arg = urls[0] if urls else arg
    st = store_for(orch)

    if sub == "list":
        return _msg(conv, _list_text(st.list()))
    if sub == "queue":
        return _msg(conv, _list_text(st.list(status="summarized")).replace("**Your papers**", "**Summarized, not read yet**"))
    if sub in ("read", "unread"):
        p = _id_arg(st, arg)
        if p is None:
            return _msg(conv, f"Usage: `/paper {sub} <paper id>` — ids are on the [Papers page](/papers).")
        try:
            p = st.set_read(p["id"], sub == "read")
        except ValueError:
            return _msg(conv, "That paper isn't summarized yet, so it can't be marked read.")
        write_index(st)
        _refresh_summary_file(st, p)  # type: ignore[arg-type]
        await _publish(orch, p)  # type: ignore[arg-type]
        if sub == "read":
            return _msg(conv, f"Marked **{p['title']}** as read.",  # type: ignore[index]
                        suggested_command=f"/paper unread {p['id']}", suggested_label="Undo")  # type: ignore[index]
        return _msg(conv, f"Moved **{p['title']}** back to unread.")  # type: ignore[index]
    if sub == "retry":
        p = _id_arg(st, arg)
        if p is None:
            return _msg(conv, "Usage: `/paper retry <paper id>`.")
        if p["status"] != "failed":
            return _msg(conv, f"**{p['title'] or 'That paper'}** isn't in a failed state.")
        st.update(p["id"], status="summarizing", error=None)
        start_job(orch, p["id"], conv)
        return _msg(conv, "Retrying — I'll post the summary here when it's ready.")

    try:
        paper, existing = await add_paper(orch, arg, conv)
    except PaperError as exc:
        return _msg(conv, str(exc))
    if existing and paper["status"] in ("summarized", "read"):
        when = "You've already read this one." if paper["status"] == "read" else "It's already in your library."
        kw = {} if paper["status"] == "read" else {"suggested_command": f"/paper read {paper['id']}",
                                                   "suggested_label": "Mark read"}
        return _msg(conv, f"{when}\n\n{fmt_paper(paper)}", **kw)
    return _msg(conv, "Reading the paper with Gemini — I'll post the summary here in about a minute. "
                      "It'll also show up on the [Papers page](/papers).")


# ---------------------------------------------------------------- lifecycle / doctor

async def start(orch) -> None:
    st = store_for(orch)
    n = st.fail_interrupted()
    if n:
        log.info("marked %d interrupted paper summaries as failed", n)


def doctor(orch) -> list[dict]:
    g = getattr(getattr(orch, "answerer", None), "gemini", None)
    ok = bool(g is not None and getattr(g, "configured", False))
    return [{"name": "Paper summaries (Gemini)", "ok": ok,
             "detail": "Gemini key configured" if ok else "no Gemini key — paper summaries won't work",
             **({} if ok else {"fix": "Add GEMINI_API_KEY_1 to .env and restart TanayOS."})}]


# ---------------------------------------------------------------- REST

def _orch(request: Request):
    return request.app.state.orch


class AddBody(BaseModel):
    url: str


class PatchBody(BaseModel):
    note: str | None = None
    tags: list[str] | None = None
    read: bool | None = None


def _public(p: dict[str, Any]) -> dict[str, Any]:
    return {**p, "has_pdf": bool(p.get("pdf_path"))}


def _get_or_404(st: PapersStore, pid: str) -> dict[str, Any]:
    p = st.get(pid)
    if p is None:
        raise HTTPException(404, "paper not found")
    return p


@router.get("")
async def list_papers(request: Request, q: str | None = None, tag: str | None = None, status: str | None = None):
    st = store_for(_orch(request))
    papers = st.list(status=status, q=q, tag=tag)
    tags: dict[str, int] = {}
    for p in st.list():
        for t in p["tags"]:
            tags[t] = tags.get(t, 0) + 1
    counts = {s: 0 for s in ("summarizing", "summarized", "read", "failed")}
    for p in st.list():
        counts[p["status"]] = counts.get(p["status"], 0) + 1
    read = st.read_counts()
    depth = {t: {"read": n, "level": level_for_count(n)} for t, n in read.items()}
    return {"papers": [_public(p) for p in papers], "tags": sorted(tags.items(), key=lambda kv: (-kv[1], kv[0])),
            "counts": counts, "depth": depth, "levels": list(LEVEL_NAMES), "thresholds": list(LEVEL_THRESHOLDS)}


@router.post("")
async def add(request: Request, body: AddBody):
    try:
        paper, existing = await add_paper(_orch(request), body.url)
    except PaperError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"paper": _public(paper), "existing": existing}


@router.post("/upload")
async def upload(request: Request, url: str = "", filename: str = ""):
    """Raw PDF bytes as the request body (Content-Type: application/pdf)."""
    body = await request.body()
    try:
        paper, existing = await add_upload(_orch(request), body, url=url, filename=filename)
    except PaperError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"paper": _public(paper), "existing": existing}


@router.get("/{pid}")
async def get_paper(request: Request, pid: str):
    return _public(_get_or_404(store_for(_orch(request)), pid))


@router.get("/{pid}/pdf")
async def get_pdf(request: Request, pid: str):
    st = store_for(_orch(request))
    p = _get_or_404(st, pid)
    f = pdf_file(st, p)
    if f is None:
        raise HTTPException(404, "no saved PDF for this paper")
    return FileResponse(f, media_type="application/pdf", filename=f"{slugify(p['title'])}.pdf",
                        content_disposition_type="inline")


@router.patch("/{pid}")
async def patch(request: Request, pid: str, body: PatchBody):
    orch = _orch(request)
    st = store_for(orch)
    p = _get_or_404(st, pid)
    fields: dict[str, Any] = {}
    if body.note is not None:
        if len(body.note) > MAX_NOTE:
            raise HTTPException(400, f"note is limited to {MAX_NOTE} characters")
        fields["note"] = body.note.strip()
    if body.tags is not None:
        fields["tags"] = clean_tags(body.tags)
    if fields:
        p = st.update(pid, **fields) or p
    if body.read is not None:
        try:
            p = st.set_read(pid, body.read) or p
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    _refresh_summary_file(st, p)
    write_index(st)
    await _publish(orch, p)
    return _public(p)


@router.post("/{pid}/retry")
async def retry(request: Request, pid: str):
    orch = _orch(request)
    st = store_for(orch)
    p = _get_or_404(st, pid)
    if p["status"] != "failed":
        raise HTTPException(409, "only failed papers can be retried")
    p = st.update(pid, status="summarizing", error=None) or p
    start_job(orch, pid)
    return _public(p)


@router.post("/{pid}/resummarize")
async def resummarize(request: Request, pid: str):
    orch = _orch(request)
    st = store_for(orch)
    p = _get_or_404(st, pid)
    if p["status"] not in ("summarized", "read"):
        raise HTTPException(409, "only summarized papers can be re-summarized (use Retry for failed ones)")
    p = st.update(pid, status="summarizing", error=None) or p
    start_job(orch, pid)
    return _public(p)


class AskBody(BaseModel):
    question: str


@router.get("/{pid}/qa")
async def list_qa(request: Request, pid: str):
    st = store_for(_orch(request))
    _get_or_404(st, pid)
    return {"items": st.list_qa(pid)}


@router.post("/{pid}/qa")
async def post_qa(request: Request, pid: str, body: AskBody):
    orch = _orch(request)
    _get_or_404(store_for(orch), pid)
    try:
        item = await ask(orch, pid, body.question)
    except BusyError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PaperError as exc:
        raise HTTPException(400, str(exc)) from exc
    return item


@router.delete("/{pid}/qa/{qid}")
async def delete_qa(request: Request, pid: str, qid: str):
    st = store_for(_orch(request))
    p = _get_or_404(st, pid)
    if not st.delete_qa(pid, qid):
        raise HTTPException(404, "question not found")
    _refresh_summary_file(st, p)
    return {"ok": True}


@router.delete("/{pid}")
async def delete(request: Request, pid: str):
    orch = _orch(request)
    st = store_for(orch)
    p = _get_or_404(st, pid)
    if p["status"] == "summarizing":
        raise HTTPException(409, "wait for the summary to finish before deleting")
    f = pdf_file(st, p)
    if f is not None:
        shutil.rmtree(f.parent, ignore_errors=True)
    st.delete(pid)
    write_index(st)
    await _publish(orch, p)
    return {"ok": True}
