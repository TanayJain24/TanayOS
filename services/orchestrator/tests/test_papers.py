"""Papers integration: link normalization, Gemini result parsing, the summarize job (fake fetch + fake Gemini),
manual mark-read, files on disk, chat commands and REST."""
import json
import time

import pytest

from tanayos_orchestrator.integrations import papers
from tanayos_orchestrator.integrations.papers_store import PapersStore

API = "/api/integrations/papers"
PDF = b"%PDF-1.7\nfake paper bytes\n%%EOF"

GOOD = {
    "title": "Attention Is All You Need",
    "authors": ["Ashish Vaswani", "Noam Shazeer"],
    "year": 2017,
    "venue": "NeurIPS",
    "tldr": "Transformers replace recurrence with attention and set a new translation SOTA.",
    "summary_md": "## Problem\nRNNs are slow.\n## Approach\nSelf-attention.\n## Key results\n28.4 BLEU (Table 2).",
    "tags": ["NLP", "transformers", "nlp"],
}


@pytest.fixture()
def fake(monkeypatch):
    calls = {"fetch": [], "gemini": 0, "fail": None}

    async def fetch_pdf(url):
        calls["fetch"].append(url)
        if calls["fail"]:
            raise papers.PaperError(calls["fail"])
        return PDF

    async def call_gemini(orch, pdf, prompt=papers.PROMPT):
        calls["gemini"] += 1
        calls.setdefault("prompts", []).append(prompt)
        assert pdf == PDF
        return papers.parse_result(json.dumps(GOOD)), "gemini-test"

    monkeypatch.setattr(papers, "fetch_pdf", fetch_pdf)
    monkeypatch.setattr(papers, "call_gemini", call_gemini)
    return calls


def wait(c, pid, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        p = c.get(f"{API}/{pid}").json()
        if p["status"] != "summarizing":
            return p
        time.sleep(0.05)
    raise AssertionError("summary never finished")


def say(c, text, conv="default"):
    r = c.post("/api/chat", json={"message": text, "conversation_id": conv})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- pure helpers

@pytest.mark.parametrize("url,pdf,key", [
    ("https://arxiv.org/abs/1706.03762", "https://arxiv.org/pdf/1706.03762", "arxiv:1706.03762"),
    ("https://arxiv.org/abs/1706.03762v7", "https://arxiv.org/pdf/1706.03762v7", "arxiv:1706.03762"),
    ("https://arxiv.org/pdf/1706.03762v5.pdf", "https://arxiv.org/pdf/1706.03762v5", "arxiv:1706.03762"),
    ("https://www.arxiv.org/html/2401.12345", "https://arxiv.org/pdf/2401.12345", "arxiv:2401.12345"),
    ("https://openreview.net/forum?id=abc123", "https://openreview.net/pdf?id=abc123", "openreview:abc123"),
    ("https://example.edu/p.pdf#page=2", "https://example.edu/p.pdf", "url:https://example.edu/p.pdf"),
])
def test_normalize(url, pdf, key):
    assert papers.normalize(url)[1:] == (pdf, key)


@pytest.mark.parametrize("bad", ["", "not a url", "ftp://x/y.pdf", "file:///etc/passwd"])
def test_normalize_rejects(bad):
    with pytest.raises(papers.PaperError):
        papers.normalize(bad)


def test_parse_result_cleans_and_rejects():
    d = papers.parse_result("```json\n" + json.dumps({**GOOD, "year": "2017"}) + "\n```")
    assert d["year"] == 2017 and d["tags"] == ["nlp", "transformers"]
    with pytest.raises(papers.PaperError):
        papers.parse_result("not json")
    with pytest.raises(papers.PaperError):
        papers.parse_result(json.dumps({**GOOD, "tldr": ""}))


def test_store_read_requires_summary(tmp_path):
    st = PapersStore(tmp_path / "papers.sqlite")
    p = st.create(url="u", pdf_url="u", key="url:u")
    with pytest.raises(ValueError):
        st.set_read(p["id"], True)
    st.update(p["id"], status="summarized")
    assert st.set_read(p["id"], True)["read_at"]
    back = st.set_read(p["id"], False)
    assert back["status"] == "summarized" and back["read_at"] is None
    assert st.fail_interrupted() == 0
    st.update(p["id"], status="summarizing")
    assert st.fail_interrupted() == 1 and st.get(p["id"])["status"] == "failed"


# ---------------------------------------------------------------- REST + files

def test_add_summarize_read_flow(client, env, fake):
    r = client.post(API, json={"url": "https://arxiv.org/abs/1706.03762"})
    assert r.status_code == 200, r.text
    assert r.json()["existing"] is False
    pid = r.json()["paper"]["id"]
    p = wait(client, pid)
    assert p["status"] == "summarized" and p["title"] == GOOD["title"] and p["has_pdf"]
    assert fake["fetch"] == ["https://arxiv.org/pdf/1706.03762"]

    root = env["data"] / "papers"
    pdf = root / p["pdf_path"]
    assert pdf.read_bytes() == PDF and pdf.parent.name.startswith("attention-is-all-you-need-")
    assert "## Key results" in (pdf.parent / "summary.md").read_text()
    assert "[ ] **[Attention Is All You Need]" in (root / "INDEX.md").read_text()

    got = client.get(f"{API}/{pid}/pdf")
    assert got.status_code == 200 and got.content == PDF

    # never marked read automatically
    assert client.get(f"{API}/{pid}").json()["read_at"] is None
    r = client.patch(f"{API}/{pid}", json={"read": True, "note": "  attention replaces recurrence "})
    assert r.json()["status"] == "read" and r.json()["note"] == "attention replaces recurrence"
    assert "[x]" in (root / "INDEX.md").read_text()
    assert "My takeaway:** attention replaces recurrence" in (pdf.parent / "summary.md").read_text()

    # duplicate (another arXiv version) → existing, no second Gemini call
    r = client.post(API, json={"url": "https://arxiv.org/pdf/1706.03762v7"})
    assert r.json()["existing"] is True and fake["gemini"] == 1

    lst = client.get(API, params={"q": "transformers"}).json()
    assert [x["id"] for x in lst["papers"]] == [pid] and lst["counts"]["read"] == 1
    assert ["nlp", 1] in lst["tags"]
    assert client.get(API, params={"q": "diffusion"}).json()["papers"] == []

    assert client.delete(f"{API}/{pid}").json() == {"ok": True}
    assert not pdf.parent.exists()
    assert client.get(f"{API}/{pid}").status_code == 404


def test_failure_and_retry(client, fake):
    fake["fail"] = "That link returned a web page, not a PDF."
    pid = client.post(API, json={"url": "https://example.com/paper"}).json()["paper"]["id"]
    p = wait(client, pid)
    assert p["status"] == "failed" and "web page" in p["error"]
    assert client.patch(f"{API}/{pid}", json={"read": True}).status_code == 409
    fake["fail"] = None
    assert client.post(f"{API}/{pid}/retry").status_code == 200
    assert wait(client, pid)["status"] == "summarized"


def test_bad_url_is_400(client, fake):
    assert client.post(API, json={"url": "hello"}).status_code == 400


# ---------------------------------------------------------------- chat

def test_chat_paper_command_posts_summary_with_mark_read(client, fake):
    reply = say(client, "/paper https://arxiv.org/abs/1706.03762")
    assert "Reading the paper" in reply["content"]
    pid = client.get(API).json()["papers"][0]["id"]
    wait(client, pid)
    msgs = client.get("/api/chat/history", params={"conversation_id": reply["conversation_id"]}).json()
    done = [m for m in msgs if m.get("suggested_command") == f"/paper read {pid}"]
    assert done and GOOD["tldr"] in done[-1]["content"] and done[-1]["suggested_label"] == "Mark read"

    r = say(client, f"/paper read {pid}")
    assert "Marked" in r["content"] and r["suggested_command"] == f"/paper unread {pid}"
    assert client.get(f"{API}/{pid}").json()["status"] == "read"
    assert "Attention Is All You Need" in say(client, "/papers")["content"]
    r = say(client, "/paper https://arxiv.org/abs/1706.03762")
    assert "already read" in r["content"]


def test_chat_natural_language(client, fake):
    reply = say(client, "summarize this paper https://arxiv.org/abs/2401.12345")
    assert "Reading the paper" in reply["content"]


def test_chat_ignores_unrelated(client, fake):
    say(client, "read the README in demo and tell me what it does")
    assert client.get(API).json()["papers"] == []


# ---------------------------------------------------------------- re-summarize

def test_resummarize_keeps_read_and_reuses_pdf(client, env, fake):
    pid = client.post(API, json={"url": "https://arxiv.org/abs/1706.03762"}).json()["paper"]["id"]
    wait(client, pid)
    read_at = client.patch(f"{API}/{pid}", json={"read": True}).json()["read_at"]
    assert client.post(f"{API}/{pid}/resummarize").json()["status"] == "summarizing"
    p = wait(client, pid)
    assert p["status"] == "read" and p["read_at"] == read_at and fake["gemini"] == 2
    assert len(fake["fetch"]) == 1  # the saved PDF was reused
    assert len(list((env["data"] / "papers").rglob("paper.pdf"))) == 1

    # a failed re-summarize keeps the old summary and status
    async def boom(orch, pdf, *a):
        raise papers.PaperError("Gemini is unavailable right now")
    papers.call_gemini = boom  # restored by monkeypatch teardown of the fake fixture
    client.post(f"{API}/{pid}/resummarize")
    p = wait(client, pid)
    assert p["status"] == "read" and p["summary_md"] == GOOD["summary_md"] and "Re-summarize failed" in p["error"]


def test_resummarize_rejects_unsummarized(client, fake):
    fake["fail"] = "nope"
    pid = client.post(API, json={"url": "https://example.com/x.pdf"}).json()["paper"]["id"]
    wait(client, pid)
    assert client.post(f"{API}/{pid}/resummarize").status_code == 409


def test_interrupted_resummarize_keeps_summary(tmp_path):
    st = PapersStore(tmp_path / "papers.sqlite")
    p = st.create(url="u", pdf_url="u", key="url:u")
    st.update(p["id"], status="summarizing", summary_md="old", read_at="2026-11-01T00:00:00+00:00")
    st.fail_interrupted()
    assert st.get(p["id"])["status"] == "read" and st.get(p["id"])["summary_md"] == "old"


def test_busy_gemini_is_retried(client, fake, monkeypatch):
    monkeypatch.setattr(papers, "BUSY_RETRY_DELAYS_S", (0.0, 0.0))
    real, n = papers.call_gemini, {"i": 0}

    async def flaky(orch, pdf, *a):
        n["i"] += 1
        if n["i"] < 3:
            raise papers.BusyError("busy")
        return await real(orch, pdf, *a)

    monkeypatch.setattr(papers, "call_gemini", flaky)
    pid = client.post(API, json={"url": "https://arxiv.org/abs/2605.06623"}).json()["paper"]["id"]
    assert wait(client, pid)["status"] == "summarized" and n["i"] == 3


def test_busy_classification(monkeypatch):
    import asyncio

    class G:
        settings = None

        async def generate(self, *a, **k):
            from tanayos_router.gemini import GeminiError
            raise GeminiError("x", [{"model": "m", "status": "overloaded", "code": 503}, {"model": "n", "status": "timeout"}])

    class O:
        answerer = type("A", (), {"gemini": G()})()

    with pytest.raises(papers.BusyError):
        asyncio.run(papers.call_gemini(O(), PDF))


# ---------------------------------------------------------------- questions while reading

def test_ask_questions_with_history(client, env, fake, monkeypatch):
    seen = []

    class R:
        def __init__(self, text):
            self.text, self.model, self.input_tokens, self.output_tokens, self.latency_ms = text, "gemini-test", 1, 1, 1

    async def gen(orch, pdf, prompt, system, **kw):
        assert pdf == PDF and kw["kind"] == "paper_qa"
        seen.append(prompt)
        return R(f"answer {len(seen)}")

    monkeypatch.setattr(papers, "_generate", gen)
    pid = client.post(API, json={"url": "https://arxiv.org/abs/1706.03762"}).json()["paper"]["id"]
    wait(client, pid)

    a1 = client.post(f"{API}/{pid}/qa", json={"question": "What is self-attention?"})
    assert a1.status_code == 200 and a1.json()["answer"] == "answer 1"
    a2 = client.post(f"{API}/{pid}/qa", json={"question": "and multi-head?"}).json()
    assert "Q: What is self-attention?" in seen[1] and "A: answer 1" in seen[1]  # follow-ups get history
    assert GOOD["summary_md"][:20] in seen[0]

    items = client.get(f"{API}/{pid}/qa").json()["items"]
    assert [i["question"] for i in items] == ["What is self-attention?", "and multi-head?"]
    md = next((env["data"] / "papers").rglob("summary.md")).read_text()
    assert "## My questions" in md and "**Q:** and multi-head?" in md

    assert client.delete(f"{API}/{pid}/qa/{a2['id']}").json() == {"ok": True}
    assert len(client.get(f"{API}/{pid}/qa").json()["items"]) == 1
    assert client.post(f"{API}/{pid}/qa", json={"question": "   "}).status_code == 400

    async def busy(*a, **k):
        raise papers.BusyError("Gemini is overloaded")
    monkeypatch.setattr(papers, "_generate", busy)
    monkeypatch.setattr(papers, "ASK_BUSY_RETRY_S", 0.0)
    assert client.post(f"{API}/{pid}/qa", json={"question": "x?"}).status_code == 503

    client.delete(f"{API}/{pid}")
    assert client.get(f"{API}/{pid}/qa").status_code == 404


def test_ask_needs_pdf(client, fake):
    fake["fail"] = "nope"
    pid = client.post(API, json={"url": "https://example.com/y.pdf"}).json()["paper"]["id"]
    wait(client, pid)
    r = client.post(f"{API}/{pid}/qa", json={"question": "what?"})
    assert r.status_code == 400 and "no saved PDF" in r.json()["detail"]


# ---------------------------------------------------------------- uploads (sites that need a login)

def test_upload_fills_in_failed_paper(client, env, fake):
    fake["fail"] = "That site needs you to be logged in or blocks automatic downloads (HTTP 403)."
    url = "https://openreview.net/pdf?id=pXF0puBofz"
    pid = client.post(API, json={"url": url}).json()["paper"]["id"]
    assert wait(client, pid)["status"] == "failed"
    fake["fail"] = None
    n_fetch = len(fake["fetch"])

    r = client.post(f"{API}/upload", params={"url": url}, content=PDF, headers={"content-type": "application/pdf"})
    assert r.status_code == 200, r.text
    assert r.json()["paper"]["id"] == pid and r.json()["existing"] is True
    p = wait(client, pid)
    assert p["status"] == "summarized" and len(fake["fetch"]) == n_fetch  # used the upload, didn't download
    root = env["data"] / "papers"
    assert (root / p["pdf_path"]).read_bytes() == PDF and "_incoming" not in p["pdf_path"]
    assert not any((root / "_incoming").iterdir())


def test_upload_without_link_dedupes_by_hash(client, fake):
    r = client.post(f"{API}/upload", params={"filename": "my paper (1).pdf"}, content=PDF)
    pid = r.json()["paper"]["id"]
    assert r.json()["paper"]["url"] == "upload:my paper 1.pdf"
    assert wait(client, pid)["status"] == "summarized" and fake["fetch"] == []
    again = client.post(f"{API}/upload", content=PDF).json()
    assert again["existing"] is True and again["paper"]["id"] == pid


def test_upload_rejects_non_pdf(client, fake):
    r = client.post(f"{API}/upload", content=b"<html>login</html>")
    assert r.status_code == 400 and "isn't a PDF" in r.json()["detail"]


# ---------------------------------------------------------------- depth grows with what you've read

def test_level_math():
    assert [papers.level_for_count(n) for n in (0, 1, 2, 3, 5, 6, 9, 10, 50)] == [0, 1, 1, 2, 2, 3, 3, 4, 4]
    assert papers.depth_for({"nlp": 6, "rl": 1}, ["rl", "nlp"]) == 3
    assert papers.depth_for({"nlp": 6}, ["vision"]) == 0 and papers.depth_for({}, []) == 0


def test_build_prompt_levels():
    p0 = papers.build_prompt({})
    assert "BEGINNER" in p0 and "INTERMEDIATE" not in p0 and "Reuse the reader" not in p0
    auto = papers.build_prompt({"nlp": 3, "rl": 1})  # deepest reachable is level 2: guides 0–2 only
    assert "nlp: 3 read → level 2" in auto and "[If level 2]" in auto and "ADVANCED" not in auto
    assert "Reuse the reader's topic names" in auto
    fixed = papers.build_prompt({"nlp": 10}, 4)
    assert "EXPERT" in fixed and "BEGINNER" not in fixed


def test_parse_result_level():
    assert papers.parse_result(json.dumps({**GOOD, "level": 9}))["level"] == papers.MAX_LEVEL
    assert papers.parse_result(json.dumps({**GOOD, "level": "x"}))["level"] == 0
    assert papers.parse_result(json.dumps(GOOD))["level"] == 0


def test_store_read_counts_and_level_migration(tmp_path):
    import sqlite3
    db = tmp_path / "papers.sqlite"
    con = sqlite3.connect(db)  # a pre-levels database
    con.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, url TEXT NOT NULL, pdf_url TEXT NOT NULL, key TEXT NOT NULL "
                "UNIQUE, title TEXT NOT NULL DEFAULT '', authors TEXT NOT NULL DEFAULT '[]', year INTEGER, venue TEXT, "
                "tldr TEXT NOT NULL DEFAULT '', summary_md TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '[]', "
                "status TEXT NOT NULL, error TEXT, note TEXT NOT NULL DEFAULT '', pdf_path TEXT, model TEXT, "
                "added_at TEXT NOT NULL, summarized_at TEXT, read_at TEXT)")
    con.commit()
    con.close()
    st = PapersStore(db)
    ids = []
    for i, (tags, status) in enumerate([(["nlp", "rl"], "read"), (["nlp"], "read"), (["nlp"], "summarized")]):
        p = st.create(url=f"u{i}", pdf_url=f"u{i}", key=f"url:u{i}")
        st.update(p["id"], tags=tags, status=status, level=1)
        ids.append(p["id"])
    assert st.get(ids[0])["level"] == 1
    assert st.read_counts() == {"nlp": 2, "rl": 1}
    assert st.read_counts(exclude=ids[0]) == {"nlp": 1}


def test_summary_depth_follows_reading(client, fake, monkeypatch):
    out = {"level": 4}

    async def gem(orch, pdf, prompt=papers.PROMPT):
        fake["gemini"] += 1
        fake.setdefault("prompts", []).append(prompt)
        return papers.parse_result(json.dumps({**GOOD, "level": out["level"]})), "gemini-test"

    monkeypatch.setattr(papers, "call_gemini", gem)
    # nothing read yet: beginner prompt, and a claimed level 4 is clamped to what's earned (0)
    first = client.post(API, json={"url": "https://arxiv.org/abs/1706.03762"}).json()["paper"]["id"]
    p = wait(client, first)
    assert p["level"] == 0 and "BEGINNER" in fake["prompts"][-1] and "INTERMEDIATE" not in fake["prompts"][-1]
    client.patch(f"{API}/{first}", json={"read": True})

    # one paper read on these topics → the next can reach level 1, no further
    second = client.post(API, json={"url": "https://arxiv.org/abs/2401.00001"}).json()["paper"]["id"]
    p = wait(client, second)
    assert p["level"] == 1 and "nlp: 1 read → level 1" in fake["prompts"][-1]
    client.patch(f"{API}/{second}", json={"read": True})

    # re-summarize: its tags are known, so the depth is fixed in the prompt (its own read doesn't count)
    client.post(f"{API}/{first}/resummarize")
    wait(client, first)
    assert "Write at depth level 1 (Familiar)" in fake["prompts"][-1]

    lst = client.get(API).json()
    assert lst["depth"]["nlp"] == {"read": 2, "level": 1} and lst["levels"][0] == "Beginner"
