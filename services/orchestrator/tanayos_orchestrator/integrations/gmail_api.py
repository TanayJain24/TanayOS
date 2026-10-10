"""Minimal READ-ONLY Gmail REST client (httpx).

Only HTTP GET is ever issued, only to users.messages.list/get, users.history.list and users.getProfile, with a token
for the gmail.readonly scope. There is deliberately no code path for send / modify / labels / trash / delete; `_get`
refuses any other path. Tests inject `TRANSPORT` (httpx.MockTransport) so no network is touched.
"""
from __future__ import annotations

import base64
import html
import re
from collections.abc import Awaitable, Callable
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from datetime import datetime, timezone
from typing import Any

import httpx

BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
ALLOWED_PREFIXES = ("/messages", "/history", "/profile")
FORBIDDEN_SEGMENTS = ("send", "modify", "batchModify", "trash", "untrash", "delete", "batchDelete", "import",
                      "insert", "drafts", "labels", "settings", "watch", "stop")
META_HEADERS = ["From", "Subject", "Date", "List-Unsubscribe", "List-Id", "Precedence", "Auto-Submitted",
                "Reply-To", "To", "Cc"]
BODY_MAX = 6000

TRANSPORT: httpx.AsyncBaseTransport | None = None  # tests set an httpx.MockTransport here
TIMEOUT = 20.0

TokenFn = Callable[[], Awaitable[str]]


class GmailError(RuntimeError):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class HistoryExpired(GmailError):
    """startHistoryId too old (Gmail answers 404) -> do a full list instead."""


def _check_path(path: str) -> None:
    if not path.startswith(ALLOWED_PREFIXES):
        raise GmailError(f"refusing Gmail path {path!r}: TanayOS is read-only")
    segs = set(re.split(r"[/:]", path))
    if segs & set(FORBIDDEN_SEGMENTS):
        raise GmailError(f"refusing Gmail path {path!r}: TanayOS is read-only")


class GmailClient:
    def __init__(self, email: str, token_fn: TokenFn, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.email = email
        self._token_fn = token_fn
        self._token: str | None = None
        self._transport = transport if transport is not None else TRANSPORT

    async def _get(self, path: str, params: Any = None) -> dict:
        _check_path(path)
        for attempt in (0, 1):
            if self._token is None or attempt == 1:
                self._token = await self._token_fn()
            async with httpx.AsyncClient(transport=self._transport, timeout=TIMEOUT) as c:
                r = await c.get(BASE + path, params=params, headers={"Authorization": f"Bearer {self._token}"})
            if r.status_code == 401 and attempt == 0:
                continue  # token expired mid-poll: fetch a fresh one once
            if r.status_code == 404 and path.startswith("/history"):
                raise HistoryExpired("history id expired", 404)
            if r.status_code >= 400:
                raise GmailError(f"Gmail {path.split('/')[1]} returned HTTP {r.status_code}", r.status_code)
            return r.json()
        raise GmailError("Gmail auth failed", 401)

    # ------------------------------------------------------------------ reads
    async def profile(self) -> dict:
        return await self._get("/profile")

    async def list_ids(self, q: str, *, max_results: int = 100) -> list[str]:
        ids: list[str] = []
        token = None
        while len(ids) < max_results:
            params = {"q": q, "maxResults": min(100, max_results - len(ids))}
            if token:
                params["pageToken"] = token
            data = await self._get("/messages", params)
            ids += [m["id"] for m in data.get("messages") or [] if m.get("id")]
            token = data.get("nextPageToken")
            if not token:
                break
        return ids

    async def history_added(self, start_history_id: str) -> tuple[list[str], str | None]:
        """Message ids added since `start_history_id` and the newest history id."""
        ids: list[str] = []
        token, newest = None, None
        for _ in range(10):
            params: dict[str, Any] = {"startHistoryId": start_history_id, "historyTypes": "messageAdded",
                                      "maxResults": 500}
            if token:
                params["pageToken"] = token
            data = await self._get("/history", params)
            newest = data.get("historyId") or newest
            for h in data.get("history") or []:
                for added in h.get("messagesAdded") or []:
                    mid = (added.get("message") or {}).get("id")
                    if mid and mid not in ids:
                        ids.append(mid)
            token = data.get("nextPageToken")
            if not token:
                break
        return ids, newest

    async def metadata(self, msg_id: str) -> dict:
        params = [("format", "metadata")] + [("metadataHeaders", h) for h in META_HEADERS]
        return await self._get(f"/messages/{msg_id}", params)

    async def body_text(self, msg_id: str) -> str:
        """Plain-text body for drafting (fetched on demand, never stored)."""
        data = await self._get(f"/messages/{msg_id}", {"format": "full"})
        return extract_text(data.get("payload") or {})[:BODY_MAX]

    async def sent_recipients(self, *, days: int = 180, max_messages: int = 60) -> set[str]:
        """Addresses this account has sent mail to (people you've replied to before)."""
        out: set[str] = set()
        for mid in await self.list_ids(f"in:sent newer_than:{days}d", max_results=max_messages):
            try:
                data = await self._get(f"/messages/{mid}", [("format", "metadata"), ("metadataHeaders", "To"),
                                                            ("metadataHeaders", "Cc")])
            except GmailError:
                continue
            hdrs = headers_of(data)
            for _, addr in getaddresses([hdrs.get("to", ""), hdrs.get("cc", "")]):
                if "@" in addr:
                    out.add(addr.lower())
        return out


# ---------------------------------------------------------------------- parsing
def headers_of(msg: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in (msg.get("payload") or {}).get("headers") or []:
        name = str(h.get("name") or "").lower()
        if name and name not in out:
            out[name] = str(h.get("value") or "")
    return out


def parse_metadata(msg: dict, account: str) -> dict[str, Any]:
    """Gmail message (format=metadata) -> the fields TanayOS keeps (+ transient header signals for heuristics)."""
    hdrs = headers_of(msg)
    name, addr = parseaddr(hdrs.get("from", ""))
    internal = int(msg.get("internalDate") or 0)
    date = None
    try:
        if hdrs.get("date"):
            date = parsedate_to_datetime(hdrs["date"]).astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, IndexError):
        date = None
    if date is None and internal:
        date = datetime.fromtimestamp(internal / 1000, timezone.utc).isoformat()
    if not internal and date:
        try:
            internal = int(datetime.fromisoformat(date).timestamp() * 1000)
        except ValueError:
            internal = 0
    return {
        "id": str(msg.get("id") or ""),
        "thread_id": str(msg.get("threadId") or ""),
        "account": account,
        "from_name": name or "",
        "from_email": (addr or "").lower(),
        "subject": hdrs.get("subject", ""),
        "date": date,
        "internal_ts": internal,
        "snippet": html.unescape(str(msg.get("snippet") or "")),
        "labels": [str(x) for x in msg.get("labelIds") or []],
        # transient (used by heuristics, not stored):
        "list_unsubscribe": bool(hdrs.get("list-unsubscribe") or hdrs.get("list-id")),
        "precedence": hdrs.get("precedence", "").lower(),
        "auto_submitted": hdrs.get("auto-submitted", "").lower(),
        "to": hdrs.get("to", ""),
        "cc": hdrs.get("cc", ""),
    }


def _b64(data: str) -> str:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    except (ValueError, TypeError):
        return ""


_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.S | re.I)


def extract_text(payload: dict) -> str:
    """Prefer text/plain parts; fall back to tag-stripped text/html."""
    plain: list[str] = []
    htmls: list[str] = []

    def walk(p: dict) -> None:
        mime = str(p.get("mimeType") or "")
        data = (p.get("body") or {}).get("data")
        if data and mime.startswith("text/plain"):
            plain.append(_b64(data))
        elif data and mime.startswith("text/html"):
            htmls.append(_b64(data))
        for sub in p.get("parts") or []:
            walk(sub)

    walk(payload)
    if plain:
        return "\n".join(plain)
    return html.unescape(_TAG_RE.sub(" ", "\n".join(htmls)))


def gmail_link(account: str, thread_id: str) -> str:
    return f"https://mail.google.com/mail/u/{account}/#inbox/{thread_id}"
