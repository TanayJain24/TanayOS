"""gmail integration — READ-ONLY inbox triage (see integrations/__init__.py for the plug-in contract).

- Polls every connected Google account that granted gmail.readonly (google_auth) every 5 minutes: messages.list
  q="newer_than:3d -category:promotions -category:social" on the first sync / when history expired, then incremental
  users.history.list from the stored historyId. Metadata + snippet only (format=metadata).
- Triage (integrations/gmail_triage.py): heuristics first (contacts you've emailed, Purdue/faculty, recruiters,
  newsletters/no-reply), then the LOCAL model (Ollama) → needs_reply / important / fyi / noise + reason + due date.
- Cache: data/gmail_cache.sqlite (integrations/gmail_store.py) — metadata + triage only, never bodies.
- Notifications: one batched macOS notification for new needs_reply/important items, at most one per 10 minutes
  unless an item is high importance; deduped across restarts (per-message `notified` flag in the cache). The first
  sync of an account records its backlog silently.
- Inbox topic: creates the custom topic "Inbox" (topic-inbox) on first use and posts a "To reply" digest there when
  new needs_reply items arrive (and on demand: POST /digest).
- Drafts: POST /messages/{id}/draft → the local model writes a short reply for the user to COPY (no sending).

SECURITY: Gmail is read-only (gmail_api refuses anything but GET on messages/history/profile). Email text is
untrusted: only the local model sees it (as delimited, neutralized data), chat replies/digests are deterministic
templates over neutralized metadata, nothing here triggers actions, and there is no `context()` hook — email text
never reaches Claude runs, Gemini, the router's action decisions, the calendar or Todoist.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from tanayos_core import notify as core_notify
from tanayos_core.models import ChatMessage, Event

from . import gmail_triage, google_auth
from .gmail_api import GmailClient, GmailError, HistoryExpired, gmail_link, parse_metadata
from .gmail_store import LABELS, NOTIFY_LEVELS, SNIPPET_MAX, GmailStore, store_for, utcnow
from .gmail_triage import md_safe, neutralize

log = logging.getLogger("tanayos.gmail")

router = APIRouter(prefix="/api/integrations/gmail", tags=["gmail"])

POLL_INTERVAL_S = 300
FIRST_POLL_DELAY_S = 20
NOTIFY_GAP_S = 600
LIST_QUERY = "newer_than:3d -category:promotions -category:social"
MAX_NEW_PER_POLL = 60
CONTACTS_REFRESH_S = 24 * 3600
STALE_POLL_S = 3 * POLL_INTERVAL_S
INBOX_TOPIC_ID = "topic-inbox"
INBOX_TITLE = "Inbox"
DEFAULT_WEB_URL = "http://127.0.0.1:4100"
_THREAD_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

SENDER: Any = None  # tests: callable(title, message, *, open_url, group)
_poll_lock = asyncio.Lock()


# ---------------------------------------------------------------------- helpers
def _store(orch: Any) -> GmailStore:
    return store_for(orch.settings.data_dir)


def _now_iso() -> str:
    return utcnow().isoformat()


def _parse_iso(s: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s)) if s else None
    except ValueError:
        return None


def connected_accounts() -> list[dict]:
    try:
        return list(google_auth.accounts() or [])
    except Exception as exc:  # google_auth not ready / no client configured
        log.debug("google accounts unavailable: %r", exc)
        return []


def gmail_accounts() -> list[str]:
    return [a["email"] for a in connected_accounts()
            if a.get("email") and google_auth.GMAIL_READONLY in (a.get("scopes") or [])]


def included_accounts(store: GmailStore) -> list[str]:
    return [e for e in gmail_accounts() if store.account_included(e)]


def _url(m: dict[str, Any]) -> str | None:
    tid = m.get("thread_id") or m.get("id") or ""
    return gmail_link(m["account"], tid) if _THREAD_RE.match(tid) else None


def public(m: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "account", "thread_id", "from_name", "from_email", "subject", "date", "snippet", "labels",
            "triage", "reason", "due", "needs_reply", "high", "suspicious", "triaged_by", "status")
    out = {k: m.get(k) for k in keys}
    out["gmail_url"] = _url(m)
    return out


def _sender(m: dict[str, Any], n: int = 40) -> str:
    return neutralize(m.get("from_name") or m.get("from_email") or "someone", n)


def _subject(m: dict[str, Any], n: int = 80) -> str:
    return neutralize(m.get("subject") or "(no subject)", n)


def _web_url(orch: Any) -> str:
    try:
        return (orch.settings.get("TANAYOS_WEB_URL") or DEFAULT_WEB_URL).rstrip("/")
    except Exception:
        return DEFAULT_WEB_URL


def _stored_fields(m: dict[str, Any]) -> dict[str, Any]:
    """Only what we keep: neutralized display fields, snippet <= 200 chars, no transient headers."""
    return {
        "id": m["id"], "account": m["account"], "thread_id": m.get("thread_id") or "",
        "from_name": neutralize(m.get("from_name") or "", 120), "from_email": neutralize(m.get("from_email") or "", 200),
        "subject": neutralize(m.get("subject") or "", 300), "date": m.get("date"), "internal_ts": m.get("internal_ts"),
        "snippet": neutralize(m.get("snippet") or "", SNIPPET_MAX), "labels": m.get("labels") or [],
    }


# ---------------------------------------------------------------------- polling
async def _refresh_contacts(store: GmailStore, client: GmailClient, email: str) -> None:
    st = store.account_state(email)
    last = _parse_iso(st.get("contacts_at"))
    if last and (utcnow() - last).total_seconds() < CONTACTS_REFRESH_S:
        return
    try:
        contacts = await client.sent_recipients()
    except GmailError as exc:
        log.info("gmail contacts refresh failed for %s: %s", email, exc)
        return
    contacts.discard(email.lower())
    store.set_contacts(email, contacts)
    store.update_account_state(email, contacts_at=_now_iso())


async def poll_account(orch: Any, store: GmailStore, email: str, *, model: Any = None,
                       client: GmailClient | None = None) -> dict[str, Any]:
    """Fetch new inbox messages for one account, triage and cache them. Returns {"new": n, "first": bool}."""
    client = client or GmailClient(email, lambda: google_auth.access_token(email, google_auth.GMAIL_READONLY))
    st = store.account_state(email)
    first = not st.get("synced")
    await _refresh_contacts(store, client, email)
    ids: list[str] | None = None
    history_id = st.get("history_id")
    if history_id and not first:
        try:
            ids, history_id = await client.history_added(str(history_id))
        except HistoryExpired:
            ids = None
    if ids is None:
        ids = await client.list_ids(LIST_QUERY, max_results=100)
        history_id = (await client.profile()).get("historyId") or history_id
    fresh = [i for i in ids if not store.has(i)][:MAX_NEW_PER_POLL]
    contacts = store.contacts(email)
    if model is None and fresh:
        model = gmail_triage.local_model(orch)
    cutoff = int((utcnow() - timedelta(days=3)).timestamp() * 1000)
    added = 0
    for mid in fresh:
        try:
            raw = await client.metadata(mid)
        except GmailError as exc:
            log.info("gmail metadata %s failed: %s", mid, exc)
            continue
        m = parse_metadata(raw, email)
        labels = set(m["labels"])
        if "INBOX" not in labels or labels & {"SPAM", "TRASH", "DRAFT"}:
            continue  # sent mail, drafts, archived-on-arrival, spam: not inbox triage material
        if m["internal_ts"] and m["internal_ts"] < cutoff:
            continue
        res = await gmail_triage.triage(model, m, contacts, {email.lower()})
        store.upsert({**_stored_fields(m), **res, "notified": first, "digested": False})
        added += 1
    store.update_account_state(email, history_id=str(history_id) if history_id else None, synced=True,
                               last_poll=_now_iso(), last_ok=_now_iso(), last_error=None, last_new=added)
    return {"new": added, "first": first}


async def poll_all(orch: Any, *, model: Any = None) -> dict[str, Any]:
    store = _store(orch)
    out: dict[str, Any] = {"accounts": {}, "notified": None, "digest": None}
    async with _poll_lock:
        for email in included_accounts(store):
            try:
                out["accounts"][email] = await poll_account(orch, store, email, model=model)
            except Exception as exc:
                msg = str(exc)[:200] if isinstance(exc, GmailError) else type(exc).__name__ + ": " + str(exc)[:160]
                log.warning("gmail poll for %s failed: %s", email, msg)
                store.update_account_state(email, last_poll=_now_iso(), last_error=msg)
                out["accounts"][email] = {"error": msg}
        store.prune()
    try:
        out["notified"] = maybe_notify(orch, store)
    except Exception:
        log.exception("gmail notification failed")
    try:
        out["digest"] = await post_digest(orch, store)
    except Exception:
        log.exception("gmail digest failed")
    return out


async def start(orch: Any) -> None:
    await asyncio.sleep(FIRST_POLL_DELAY_S)
    while True:
        try:
            if gmail_accounts():
                await poll_all(orch)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("gmail poll loop error")
        await asyncio.sleep(POLL_INTERVAL_S)


# ---------------------------------------------------------------------- notifications
def _notify_labels(level: str) -> list[str]:
    return [] if level == "off" else ["needs_reply"] if level == "needs_reply" else ["needs_reply", "important"]


def _deliver(title: str, message: str, *, open_url: str | None, group: str) -> bool:
    if SENDER is not None:
        return SENDER(title, message, open_url=open_url, group=group) is not False
    return core_notify.macos_notify(title, message, open_url=open_url, group=group)


def notification_text(items: list[dict[str, Any]]) -> str:
    if len(items) == 1:
        m = items[0]
        tail = "needs a reply" if m["triage"] == "needs_reply" else "important"
        return f"{_sender(m)}: {_subject(m)} — {tail}"
    parts = "; ".join(f"{_sender(m, 25)}: {_subject(m, 40)}" for m in items[:2])
    more = f" (+{len(items) - 2} more)" if len(items) > 2 else ""
    return f"{len(items)} emails need you — {parts}{more}"


def maybe_notify(orch: Any, store: GmailStore, *, now: datetime | None = None) -> str | None:
    """Send at most one batched notification. Returns the message sent (None when nothing was sent)."""
    now = now or utcnow()
    settings = store.settings()
    wanted = _notify_labels(settings["notify"])
    included = set(included_accounts(store))
    # everything that will never notify at this level is recorded as seen (no flood if the level changes later)
    quiet = [m["id"] for m in store.pending(labels=[x for x in LABELS if x not in wanted], field="notified")]
    pend = store.pending(labels=wanted, field="notified") if wanted else []
    quiet += [m["id"] for m in pend if m["account"] not in included]
    pend = [m for m in pend if m["account"] in included]
    store.mark(quiet, notified=True)
    if not pend:
        return None
    last = _parse_iso(store.get_meta("last_notified_at"))
    if last and (now - last).total_seconds() < NOTIFY_GAP_S and not any(m["high"] for m in pend):
        return None  # batch: wait for the window unless something is high importance
    pend.sort(key=lambda m: (not m["high"], m["triage"] != "needs_reply", -int(m.get("internal_ts") or 0)))
    message = notification_text(pend)
    url = _url(pend[0]) if len(pend) == 1 else f"{_web_url(orch)}/integrations"
    _deliver("TanayOS · Gmail", message, open_url=url, group="tanayos-gmail")
    store.mark([m["id"] for m in pend], notified=True)
    store.set_meta("last_notified_at", now.isoformat())
    log.info("gmail notified: %s", message)
    return message


# ---------------------------------------------------------------------- Inbox topic + digest
def ensure_inbox_topic(orch: Any) -> str:
    db = orch.db
    for r in db.custom_topics():
        if str(r["title"]).strip().lower() == INBOX_TITLE.lower():
            tid = r["id"]
            break
    else:
        tid = INBOX_TOPIC_ID
        if db.custom_topic(tid) is None:
            db.create_topic(tid, INBOX_TITLE)
    return db.ensure_topic_chat(tid, INBOX_TITLE)


def _line(m: dict[str, Any]) -> str:
    bits = [f"**{md_safe(_sender(m))}** — {md_safe(_subject(m))}"]
    if m.get("reason"):
        bits.append(f"_{md_safe(neutralize(m['reason'], 100))}_")
    if m.get("due"):
        bits.append(f"due {m['due']}")
    url = _url(m)
    if url:
        bits.append(f"[Open in Gmail]({url})")
    return "- " + " · ".join(bits)


def digest_text(items: list[dict[str, Any]], *, limit: int = 10) -> str:
    if not items:
        return "**To reply** — nothing waiting on you in Gmail."
    lines = [f"**To reply** ({len(items)})"] + [_line(m) for m in items[:limit]]
    if len(items) > limit:
        lines.append(f"- …and {len(items) - limit} more (Integrations → Gmail)")
    return "\n".join(lines)


def _open_items(store: GmailStore, labels: list[str]) -> list[dict[str, Any]]:
    inc = set(included_accounts(store))
    return [m for m in store.list(labels=labels, status="open") if m["account"] in inc]


async def post_digest(orch: Any, store: GmailStore | None = None, *, force: bool = False) -> dict[str, Any] | None:
    store = store or _store(orch)
    items = _open_items(store, ["needs_reply"])
    new = [m for m in items if not m["digested"]]
    if not force and (not new or not store.settings()["digest"]):
        return None
    conv = ensure_inbox_topic(orch)
    msg = ChatMessage(conversation_id=conv, role="assistant", content=digest_text(items), provider="gmail")
    orch.db.save_chat(msg)
    try:
        await orch.bus.publish(Event(type="chat.message", data=msg.model_dump(mode="json")))
    except Exception as exc:
        log.warning("could not publish gmail digest: %r", exc)
    store.mark([m["id"] for m in new], digested=True)
    return {"posted": True, "conversation_id": conv, "count": len(items), "message_id": msg.id}


# ---------------------------------------------------------------------- briefing / doctor
async def briefing(orch: Any) -> dict | None:
    if not gmail_accounts():
        return None
    store = _store(orch)
    items = _open_items(store, ["needs_reply"]) + [m for m in _open_items(store, ["important"]) if m["high"]]
    if not items:
        return {"title": "Emails waiting on you", "lines": ["Nothing waiting on a reply."], "items": [],
                "priority": 30, "untrusted": True}
    lines = []
    for m in items[:8]:
        due = f" (due {m['due']})" if m.get("due") else ""
        lines.append(f"{_sender(m)} — {_subject(m, 70)}{due}")
    # `untrusted`: lines contain email senders/subjects; never feed this section to a cloud model or agent.
    return {"title": "Emails waiting on you", "lines": lines, "items": [public(m) for m in items[:8]],
            "priority": 30, "untrusted": True}


def doctor(orch: Any) -> list[dict]:
    store = _store(orch)
    accts = connected_accounts()
    with_scope = [a["email"] for a in accts if google_auth.GMAIL_READONLY in (a.get("scopes") or [])]
    out = [{
        "name": "Gmail accounts (read-only)", "ok": bool(with_scope),
        "detail": ", ".join(with_scope) if with_scope else
        ("Google connected without the Gmail scope" if accts else "no Google account connected"),
        **({} if with_scope else {"fix": "Integrations → Google: connect an account and allow Gmail (read-only)."}),
    }]
    for email in with_scope:
        if not store.account_included(email):
            out.append({"name": f"Gmail poll ({email})", "ok": True, "detail": "excluded in Gmail settings"})
            continue
        st = store.account_state(email)
        last_ok = _parse_iso(st.get("last_ok"))
        fresh = last_ok is not None and (utcnow() - last_ok).total_seconds() < STALE_POLL_S
        ok = fresh and not st.get("last_error")
        detail = f"last successful poll {st.get('last_ok') or 'never'}"
        if st.get("last_error"):
            detail += f"; last error: {st['last_error']}"
        check = {"name": f"Gmail poll ({email})", "ok": ok, "detail": detail}
        if not ok:
            check["fix"] = "Reconnect the account in Integrations → Google, then Gmail → Sync now."
        out.append(check)
    return out


# ---------------------------------------------------------------------- chat
EMAIL_WORD = r"(e-?mails?|inbox|gmail|mail)"
_RE_DRAFT = re.compile(r"\bdraft\s+(?:a\s+|an\s+|me\s+a\s+)?(?:reply|response|answer)\s+(?:to|for)\s+(.+?)[\s?.!]*$", re.I)
_RE_FROM = re.compile(rf"\b{EMAIL_WORD}\s+from\s+(?P<who>.+?)[\s?.!]*$", re.I)
_RE_REPLY = re.compile(r"\b(what|which|who|anything|any\s+emails?)\b.{0,40}\b(reply|respond|get\s+back)\b|"
                       r"\b(need|have|got)\s+to\s+(reply|respond)\b|\bwaiting\s+on\s+(me|a\s+reply)\b|"
                       r"\bowe\s+(a\s+)?repl(y|ies)\b", re.I)
_RE_IMPORTANT = re.compile(rf"\b(any|anything|important|urgent|new|unread)\b.{{0,25}}\b{EMAIL_WORD}\b|"
                           rf"\b(check|show|summari[sz]e|triage)\b.{{0,15}}\b{EMAIL_WORD}\b|\bmy\s+inbox\b|"
                           rf"\binbox\s+digest\b", re.I)


def _reply(req: Any, decision: Any, content: str) -> ChatMessage:
    return ChatMessage(conversation_id=req.conversation_id, role="assistant", content=content, provider="gmail",
                       route=decision)


def _list_reply(items: list[dict[str, Any]], header: str, empty: str, limit: int = 8) -> str:
    if not items:
        return empty
    lines = [f"{header} ({len(items)}):"] + [_line(m) for m in items[:limit]]
    if len(items) > limit:
        lines.append(f"- …and {len(items) - limit} more")
    return "\n".join(lines)


def _match(store: GmailStore, who: str) -> dict[str, Any] | None:
    who = re.sub(r"^(the\s+)?(e-?mail|message)\s+(from\s+)?", "", who.strip(), flags=re.I).strip(" \"'")
    if not who:
        return None
    inc = set(included_accounts(store))
    cands = [m for m in store.list(sender=who, status="open") + store.list(query=who, status="open")
             if m["account"] in inc]
    if not cands:
        return None
    rank = {"needs_reply": 0, "important": 1, "fyi": 2, "noise": 3}
    return sorted(cands, key=lambda m: (rank.get(m["triage"], 9), -int(m.get("internal_ts") or 0)))[0]


async def make_draft(orch: Any, store: GmailStore, m: dict[str, Any], *, model: Any = None) -> str:
    body = None
    try:
        client = GmailClient(m["account"], lambda: google_auth.access_token(m["account"], google_auth.GMAIL_READONLY))
        body = await client.body_text(m["id"])  # on demand, never stored
    except Exception as exc:
        log.info("gmail body fetch for draft failed (%r); drafting from the snippet", exc)
    model = model or gmail_triage.local_model(orch)
    return await gmail_triage.draft_reply(model, m, body)


async def handle_chat(orch: Any, req: Any, decision: Any) -> ChatMessage | None:
    text = (getattr(req, "message", "") or "").strip()
    if not text or len(text) > 300 or text.startswith("/"):
        return None
    draft = _RE_DRAFT.search(text)
    frm = None if draft else _RE_FROM.search(text)
    reply = None if (draft or frm) else _RE_REPLY.search(text)
    important = None if (draft or frm or reply) else _RE_IMPORTANT.search(text)
    if not (draft or frm or reply or important):
        return None
    has_email_word = re.search(rf"\b{EMAIL_WORD}\b", text, re.I) is not None
    store = _store(orch)
    if draft:
        m = _match(store, draft.group(1))
        if m is None:
            if not has_email_word:
                return None  # "draft a reply to the PR review" etc. isn't ours
            return _reply(req, decision, f"I couldn't find an open email matching “{md_safe(neutralize(draft.group(1), 60))}”"
                                         " in the last few days.")
        if not gmail_accounts():
            return _reply(req, decision, "Gmail isn't connected.")
        try:
            text_out = await make_draft(orch, store, m)
        except Exception as exc:
            log.info("draft failed: %r", exc)
            return _reply(req, decision, "The local model isn't available right now, so I can't draft that reply.")
        return _reply(req, decision,
                      f"Draft reply to **{md_safe(_sender(m))}** — {md_safe(_subject(m))} "
                      f"(copy it into Gmail; TanayOS never sends email):\n\n```text\n{text_out}\n```")
    # "what do I need to reply to" without any email word: still ours if Gmail is connected
    if reply and not has_email_word and getattr(decision, "intent", None) == "coding_task":
        return None
    if not gmail_accounts():
        return _reply(req, decision, "Gmail isn't connected yet — connect a Google account with Gmail (read-only) in "
                                     "Integrations → Google.")
    if frm:
        who = frm.group("who").strip(" \"'")
        items = [m for m in store.list(sender=who, status="open")
                 if m["account"] in set(included_accounts(store)) and m["triage"] != "noise"]
        return _reply(req, decision, _list_reply(items, f"Recent emails from {md_safe(neutralize(who, 40))}",
                                                 f"No recent (3-day) emails from {md_safe(neutralize(who, 40))}."))
    if reply:
        items = _open_items(store, ["needs_reply"])
        return _reply(req, decision, _list_reply(items, "Emails waiting on your reply",
                                                 "Nothing in Gmail is waiting on a reply from you."))
    items = _open_items(store, ["needs_reply"]) + _open_items(store, ["important"])
    return _reply(req, decision, _list_reply(items, "Important emails", "No important emails in the last 3 days."))


# ---------------------------------------------------------------------- HTTP API
def _orch(request: Request) -> Any:
    return request.app.state.orch


def _status(orch: Any) -> dict[str, Any]:
    store = _store(orch)
    accts = connected_accounts()
    rows = []
    for a in accts:
        email = a.get("email")
        if not email:
            continue
        st = store.account_state(email)
        rows.append({"email": email, "has_gmail_scope": google_auth.GMAIL_READONLY in (a.get("scopes") or []),
                     "included": store.account_included(email), "last_poll": st.get("last_poll"),
                     "last_ok": st.get("last_ok"), "last_error": st.get("last_error"), "last_new": st.get("last_new")})
    last = max((r["last_ok"] for r in rows if r["last_ok"]), default=None)
    return {"accounts": rows, "settings": store.settings(), "counts": store.counts(), "last_sync": last,
            "poll_interval_s": POLL_INTERVAL_S, "read_only": True}


@router.get("/status")
async def gmail_status(request: Request):
    """Connected accounts (with/without the gmail.readonly scope), inclusion, last poll, counts, settings."""
    return _status(_orch(request))


@router.get("/messages")
async def gmail_messages(request: Request, label: str | None = Query(None, description="comma list"),
                         status: str = "open", account: str | None = None, sender: str | None = None,
                         q: str | None = None, limit: int = Query(200, ge=1, le=500)):
    labels = [x for x in (label or "").split(",") if x]
    bad = [x for x in labels if x not in LABELS]
    if bad:
        raise HTTPException(422, f"unknown label(s): {', '.join(bad)}")
    if status not in ("open", "done", "ignored", "all"):
        raise HTTPException(422, "status must be open|done|ignored|all")
    items = _store(_orch(request)).list(labels=labels or None, status=status, account=account, sender=sender,
                                        query=q, limit=limit)
    return {"messages": [public(m) for m in items]}


def _get_or_404(store: GmailStore, msg_id: str) -> dict[str, Any]:
    m = store.get(msg_id)
    if m is None:
        raise HTTPException(404, f"message {msg_id!r} not in the triage cache")
    return m


@router.post("/messages/{msg_id}/done")
async def gmail_done(msg_id: str, request: Request):
    """Local only: hides the message from TanayOS lists (nothing changes in Gmail)."""
    store = _store(_orch(request))
    _get_or_404(store, msg_id)
    return public(store.set_status(msg_id, "done"))  # type: ignore[arg-type]


@router.post("/messages/{msg_id}/ignore")
async def gmail_ignore(msg_id: str, request: Request):
    store = _store(_orch(request))
    _get_or_404(store, msg_id)
    return public(store.set_status(msg_id, "ignored"))  # type: ignore[arg-type]


@router.post("/messages/{msg_id}/reopen")
async def gmail_reopen(msg_id: str, request: Request):
    store = _store(_orch(request))
    _get_or_404(store, msg_id)
    return public(store.set_status(msg_id, "open"))  # type: ignore[arg-type]


async def retriage(orch: Any, store: GmailStore, m: dict[str, Any], *, model: Any = None) -> dict[str, Any]:
    meta: dict[str, Any] = dict(m)
    try:  # refresh header signals (list/bulk headers aren't stored)
        client = GmailClient(m["account"], lambda: google_auth.access_token(m["account"], google_auth.GMAIL_READONLY))
        meta = parse_metadata(await client.metadata(m["id"]), m["account"])
    except Exception as exc:
        log.info("gmail re-fetch for re-triage failed (%r); using cached metadata", exc)
    model = model or gmail_triage.local_model(orch)
    res = await gmail_triage.triage(model, meta, store.contacts(m["account"]), {m["account"].lower()})
    merged = dict(m)
    for k in ("from_name", "from_email", "subject", "snippet", "labels"):
        if meta.get(k):
            merged[k] = meta[k]
    store.upsert({**_stored_fields(merged), **res})
    return store.get(m["id"])  # type: ignore[return-value]


@router.post("/messages/{msg_id}/retriage")
async def gmail_retriage(msg_id: str, request: Request):
    orch = _orch(request)
    store = _store(orch)
    m = _get_or_404(store, msg_id)
    return public(await retriage(orch, store, m))


@router.post("/messages/{msg_id}/draft")
async def gmail_draft(msg_id: str, request: Request):
    """Local model writes a short reply for the user to copy. Nothing is sent or saved to Gmail; the body fetched
    for drafting is not stored."""
    orch = _orch(request)
    store = _store(orch)
    m = _get_or_404(store, msg_id)
    try:
        draft = await make_draft(orch, store, m)
    except Exception as exc:
        log.info("gmail draft failed: %r", exc)
        raise HTTPException(503, "the local model isn't available to draft a reply") from exc
    return {"id": msg_id, "draft": draft, "to": m.get("from_email"), "subject": "Re: " + (m.get("subject") or ""),
            "gmail_url": _url(m), "sent": False}


class SettingsBody(BaseModel):
    accounts: dict[str, bool] | None = None
    notify: str | None = None
    digest: bool | None = None


@router.get("/settings")
async def gmail_settings(request: Request):
    return _store(_orch(request)).settings()


@router.put("/settings")
async def gmail_settings_put(body: SettingsBody, request: Request):
    if body.notify is not None and body.notify not in NOTIFY_LEVELS:
        raise HTTPException(422, f"notify must be one of {', '.join(NOTIFY_LEVELS)}")
    return _store(_orch(request)).update_settings(accounts=body.accounts, notify=body.notify, digest=body.digest)


@router.post("/sync")
async def gmail_sync(request: Request):
    """Poll now (same as the 5-minute loop)."""
    orch = _orch(request)
    res = await poll_all(orch)
    return {**_status(orch), "result": res}


@router.post("/digest")
async def gmail_digest(request: Request):
    """Post the "To reply" digest in the Inbox topic now (creates the topic on first use)."""
    orch = _orch(request)
    return await post_digest(orch, force=True)


__all__ = ["router", "start", "briefing", "doctor", "handle_chat", "poll_all", "poll_account", "maybe_notify",
           "post_digest", "ensure_inbox_topic"]
