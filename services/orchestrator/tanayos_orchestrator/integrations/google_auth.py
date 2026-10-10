"""Google OAuth for TanayOS (owned by the Google/Calendar agent; the Gmail agent codes against this interface).

Accounts are connected through a local OAuth flow (Desktop-app client the user creates in Google Cloud; client
id/secret and per-account refresh tokens live in the macOS Keychain via secrets_store). Gmail is READ-ONLY.

Flow ("installed app" loopback + PKCE):
  PUT  /api/integrations/google/client {client_id, client_secret}   -> Keychain "google:client" (JSON)
  GET  /api/integrations/google/connect?scopes=gmail,calendar        -> {url, state}; the UI opens url in a new tab
  GET  /api/integrations/google/callback?code&state                   -> exchanges the code, fetches the email,
       stores the refresh token in Keychain "google:<email>", records {email, scopes, connected_at} in
       data/google_accounts.json (never any secret), answers a small "Connected" HTML page.
  POST /api/integrations/google/accounts/{email}/disconnect           -> revoke at Google + forget locally.

Public interface (used by gmail.py and google.py):
  accounts() -> [{"email", "scopes", "connected_at", ...}]
  await access_token(email, scope) -> str     (refreshes as needed, cached in memory until ~1 min before expiry)
  accounts_with(scope) -> [email]
Errors: GoogleAuthError (not connected / scope not granted / refresh rejected -> reconnect).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import logging
import os
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .. import secrets_store

log = logging.getLogger("tanayos.google.auth")

GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
CALENDAR = "https://www.googleapis.com/auth/calendar"  # read + write (writes always need the user's confirm)
OPENID = ["openid", "https://www.googleapis.com/auth/userinfo.email"]

SCOPE_ALIASES = {"gmail": GMAIL_READONLY, "calendar": CALENDAR}
SCOPE_NAMES = {v: k for k, v in SCOPE_ALIASES.items()}

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

CLIENT_KEY = "google:client"
PENDING_TTL_S = 15 * 60
EXPIRY_MARGIN_S = 60


class GoogleAuthError(RuntimeError):
    """Not connected, scope not granted, or Google rejected the refresh token (the user must reconnect)."""


# ---------------------------------------------------------------- plumbing (tests swap the transport)

_transport: httpx.AsyncBaseTransport | None = None


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Tests: route every Google HTTP call (auth + APIs) through an httpx.MockTransport."""
    global _transport
    _transport = transport
    reset_cache()


def http_client(timeout: float = 20.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=_transport, timeout=httpx.Timeout(timeout, connect=5.0))


def _data_dir() -> Path:
    return Path(os.environ.get("TANAYOS_DATA_DIR") or Path(__file__).resolve().parents[4] / "data")


def _accounts_file() -> Path:
    return _data_dir() / "google_accounts.json"


def redirect_uri() -> str:
    explicit = os.environ.get("TANAYOS_GOOGLE_REDIRECT_URI")
    if explicit:
        return explicit
    port = os.environ.get("ORCHESTRATOR_PORT") or "4200"
    return f"http://127.0.0.1:{port}/api/integrations/google/callback"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---------------------------------------------------------------- client (id + secret)

def client_config() -> dict | None:
    raw = secrets_store.get_secret(CLIENT_KEY)
    if not raw:
        return None
    try:
        cfg = json.loads(raw)
    except ValueError:
        return None
    if not cfg.get("client_id") or not cfg.get("client_secret"):
        return None
    return cfg


def set_client(client_id: str, client_secret: str) -> None:
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id.endswith(".apps.googleusercontent.com"):
        raise ValueError("That doesn't look like a Google OAuth client ID (it ends in .apps.googleusercontent.com).")
    if len(client_secret) < 8:
        raise ValueError("Client secret looks too short.")
    secrets_store.set_secret(CLIENT_KEY, json.dumps({"client_id": client_id, "client_secret": client_secret}))


def clear_client() -> None:
    secrets_store.delete_secret(CLIENT_KEY)


def _client_or_raise() -> dict:
    cfg = client_config()
    if cfg is None:
        raise GoogleAuthError("Google OAuth client isn't configured — paste the client ID + secret in Integrations.")
    return cfg


# ---------------------------------------------------------------- accounts (data/google_accounts.json, no secrets)

def _read_accounts() -> dict[str, dict]:
    f = _accounts_file()
    try:
        raw = json.loads(f.read_text())
    except (OSError, ValueError):
        return {}
    items = raw.get("accounts") if isinstance(raw, dict) else None
    return {a["email"]: a for a in items or [] if isinstance(a, dict) and a.get("email")}


def _write_accounts(accts: dict[str, dict]) -> None:
    f = _accounts_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"accounts": list(accts.values())}, indent=1))
    os.replace(tmp, f)


def _update_account(email: str, **fields: Any) -> None:
    accts = _read_accounts()
    if email in accts:
        accts[email].update(fields)
        _write_accounts(accts)


def accounts() -> list[dict]:
    """Connected accounts: [{"email": str, "scopes": [str], "connected_at": iso, "needs_reconnect": bool, ...}]."""
    out = []
    for a in _read_accounts().values():
        a = dict(a)
        a.setdefault("scopes", [])
        a.setdefault("needs_reconnect", False)
        a["services"] = sorted(SCOPE_NAMES[s] for s in a["scopes"] if s in SCOPE_NAMES)
        out.append(a)
    return sorted(out, key=lambda a: a.get("connected_at") or "")


def accounts_with(scope: str) -> list[str]:
    scope = SCOPE_ALIASES.get(scope, scope)
    return [a["email"] for a in accounts() if scope in a["scopes"]]


def _refresh_key(email: str) -> str:
    return f"google:{email.lower()}"


# ---------------------------------------------------------------- PKCE + auth URL

_pending: dict[str, dict] = {}  # state -> {verifier, scopes, created}


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def resolve_scopes(spec: str | list[str] | None) -> list[str]:
    items = spec.split(",") if isinstance(spec, str) else (spec or ["gmail", "calendar"])
    out = []
    for raw in items:
        s = raw.strip()
        if not s:
            continue
        full = SCOPE_ALIASES.get(s.lower(), s)
        if full not in SCOPE_NAMES:
            raise ValueError(f"unknown scope {s!r} (use gmail, calendar)")
        if full not in out:
            out.append(full)
    if not out:
        raise ValueError("pick at least one of gmail, calendar")
    return out


def auth_url(scopes: str | list[str] | None = None, login_hint: str | None = None) -> dict:
    cfg = _client_or_raise()
    wanted = resolve_scopes(scopes)
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(24)
    now = time.time()
    for k in [k for k, v in _pending.items() if now - v["created"] > PENDING_TTL_S]:
        _pending.pop(k, None)
    _pending[state] = {"verifier": verifier, "scopes": wanted, "created": now}
    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": " ".join(OPENID + wanted),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if login_hint:
        params["login_hint"] = login_hint
    return {"url": f"{AUTH_URL}?{urlencode(params)}", "state": state, "redirect_uri": redirect_uri(),
            "scopes": wanted}


async def exchange(code: str, state: str) -> dict:
    """Finish the flow: code -> tokens -> email; store the refresh token; record the account."""
    pend = _pending.pop(state, None)
    if pend is None or time.time() - pend["created"] > PENDING_TTL_S:
        raise GoogleAuthError("This sign-in link expired or was already used — click Connect again.")
    cfg = _client_or_raise()
    async with http_client() as c:
        r = await c.post(TOKEN_URL, data={
            "code": code, "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
            "redirect_uri": redirect_uri(), "grant_type": "authorization_code", "code_verifier": pend["verifier"],
        })
        if r.status_code != 200:
            raise GoogleAuthError(f"Google rejected the code ({r.status_code}): {_err(r)}")
        tok = r.json()
        access = tok.get("access_token")
        if not access:
            raise GoogleAuthError("Google returned no access token.")
        u = await c.get(USERINFO_URL, headers={"Authorization": f"Bearer {access}"})
        if u.status_code != 200:
            raise GoogleAuthError(f"Couldn't read the account email ({u.status_code}).")
        email = (u.json().get("email") or "").lower()
    if not email:
        raise GoogleAuthError("Google didn't return an email address (the userinfo.email scope is required).")
    granted = [s for s in (tok.get("scope") or "").split() if s in SCOPE_NAMES]
    accts = _read_accounts()
    prev = accts.get(email, {})
    refresh = tok.get("refresh_token")
    if refresh:
        secrets_store.set_secret(_refresh_key(email), refresh)
    elif not secrets_store.get_secret(_refresh_key(email)):
        raise GoogleAuthError("Google didn't return a refresh token. Remove TanayOS at "
                              "myaccount.google.com/permissions and connect again.")
    scopes = sorted(set(granted) | (set(prev.get("scopes", [])) if not refresh else set()))
    accts[email] = {
        "email": email,
        "scopes": scopes,
        "connected_at": _now_iso(),
        "needs_reconnect": False,
        "last_refresh_at": _now_iso(),
        "last_error": None,
    }
    _write_accounts(accts)
    _cache[email] = {"token": access, "exp": time.time() + int(tok.get("expires_in") or 3600), "scopes": scopes}
    missing = [SCOPE_NAMES[s] for s in pend["scopes"] if s not in scopes]
    return {**accts[email], "missing": missing}


def _err(r: httpx.Response) -> str:
    try:
        body = r.json()
        return str(body.get("error_description") or body.get("error") or body)[:200]
    except ValueError:
        return r.text[:200]


# ---------------------------------------------------------------- access tokens

_cache: dict[str, dict] = {}  # email -> {token, exp, scopes}
_locks: dict[str, asyncio.Lock] = {}


def reset_cache() -> None:
    _cache.clear()
    _locks.clear()


async def access_token(email: str, scope: str) -> str:
    """A fresh access token for `email` that includes `scope` (refreshing as needed). Raises if not connected."""
    email = email.lower()
    scope = SCOPE_ALIASES.get(scope, scope)
    acct = _read_accounts().get(email)
    if acct is None:
        raise GoogleAuthError(f"{email} isn't connected to TanayOS.")
    if scope not in OPENID and scope not in acct.get("scopes", []):
        name = SCOPE_NAMES.get(scope, scope)
        raise GoogleAuthError(f"{email} wasn't connected with {name} access — reconnect it with {name} ticked.")
    hit = _cache.get(email)
    if hit and hit["exp"] - EXPIRY_MARGIN_S > time.time():
        return hit["token"]
    lock = _locks.setdefault(email, asyncio.Lock())
    async with lock:
        hit = _cache.get(email)
        if hit and hit["exp"] - EXPIRY_MARGIN_S > time.time():
            return hit["token"]
        return await _refresh(email)


async def _refresh(email: str) -> str:
    cfg = _client_or_raise()
    refresh = secrets_store.get_secret(_refresh_key(email))
    if not refresh:
        _update_account(email, needs_reconnect=True, last_error="refresh token missing from Keychain")
        raise GoogleAuthError(f"No refresh token for {email} in the Keychain — reconnect the account.")
    try:
        async with http_client(15.0) as c:
            r = await c.post(TOKEN_URL, data={
                "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
                "refresh_token": refresh, "grant_type": "refresh_token",
            })
    except httpx.HTTPError as exc:
        raise GoogleAuthError(f"Couldn't reach Google to refresh {email}: {exc!r}") from exc
    if r.status_code != 200:
        detail = _err(r)
        if r.status_code in (400, 401) and "invalid_grant" in (r.text or ""):
            _update_account(email, needs_reconnect=True, last_error="refresh token expired or revoked")
            raise GoogleAuthError(f"Google expired the sign-in for {email} (Testing-mode apps expire tokens after "
                                  "7 days) — reconnect it in Integrations.")
        _update_account(email, last_error=f"refresh failed ({r.status_code}): {detail}")
        raise GoogleAuthError(f"Refreshing {email} failed ({r.status_code}): {detail}")
    tok = r.json()
    token = tok["access_token"]
    _cache[email] = {"token": token, "exp": time.time() + int(tok.get("expires_in") or 3600)}
    _update_account(email, needs_reconnect=False, last_error=None, last_refresh_at=_now_iso())
    return token


async def disconnect(email: str) -> dict:
    """Revoke at Google (best effort) and forget the account + its Keychain token."""
    email = email.lower()
    accts = _read_accounts()
    refresh = secrets_store.get_secret(_refresh_key(email))
    if email not in accts and not refresh:
        raise KeyError(email)
    revoked = False
    if refresh:
        try:
            async with http_client(10.0) as c:
                r = await c.post(REVOKE_URL, data={"token": refresh})
            revoked = r.status_code == 200
        except httpx.HTTPError as exc:
            log.warning("revoke for %s failed: %r", email, exc)
    secrets_store.delete_secret(_refresh_key(email))
    accts.pop(email, None)
    _write_accounts(accts)
    _cache.pop(email, None)
    return {"disconnected": email, "revoked": revoked}


def status() -> dict:
    cfg = client_config()
    cid = cfg["client_id"] if cfg else None
    return {
        "client_configured": cfg is not None,
        "client_id_hint": (cid[:10] + "…" + cid[-28:]) if cid and len(cid) > 40 else cid,
        "redirect_uri": redirect_uri(),
        "accounts": accounts(),
    }


# ---------------------------------------------------------------- routes (included by google.py's router)

router = APIRouter()


class ClientBody(BaseModel):
    client_id: str
    client_secret: str


@router.get("/status")
async def get_status() -> dict:
    return status()


@router.put("/client")
async def put_client(body: ClientBody) -> dict:
    try:
        set_client(body.client_id, body.client_secret)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return status()


@router.delete("/client")
async def delete_client() -> dict:
    clear_client()
    return status()


@router.get("/accounts")
async def get_accounts() -> list[dict]:
    return accounts()


@router.get("/connect")
async def connect(scopes: str = Query("gmail,calendar"), login_hint: str | None = None) -> dict:
    try:
        return auth_url(scopes, login_hint)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except GoogleAuthError as exc:
        raise HTTPException(409, str(exc)) from exc


def _page(title: str, body: str, ok: bool) -> HTMLResponse:
    color = "#7ee2a8" if ok else "#ff8a8a"
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>TanayOS · {html.escape(title)}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#07080b;color:#e8eaf0;
font:15px/1.5 -apple-system,BlinkMacSystemFont,"Inter",sans-serif}}.c{{max-width:420px;padding:32px;border-radius:18px;
border:1px solid rgba(255,255,255,.08);background:rgba(255,255,255,.03);text-align:center}}
h1{{margin:0 0 8px;font-size:20px;font-weight:500;color:{color}}}p{{margin:0;color:rgba(255,255,255,.6)}}</style>
</head><body><div class="c"><h1>{html.escape(title)}</h1><p>{body}</p></div>
{"<script>setTimeout(()=>window.close(),2500)</script>" if ok else ""}</body></html>"""
    return HTMLResponse(doc, status_code=200 if ok else 400)


@router.get("/callback", response_class=HTMLResponse)
async def callback(code: str | None = None, state: str | None = None,
                   error: str | None = None) -> HTMLResponse:
    if error:
        return _page("Not connected", f"Google said: {html.escape(error)}. You can close this tab.", False)
    if not code or not state:
        return _page("Not connected", "Missing code/state — start again from TanayOS → Integrations.", False)
    try:
        acct = await exchange(code, state)
    except GoogleAuthError as exc:
        return _page("Not connected", html.escape(str(exc)), False)
    except httpx.HTTPError as exc:
        return _page("Not connected", f"Couldn't reach Google: {html.escape(repr(exc))}", False)
    services = " + ".join(SCOPE_NAMES[s].capitalize() for s in acct["scopes"] if s in SCOPE_NAMES) or "basic profile"
    extra = ""
    if acct.get("missing"):
        extra = f"<br><br>Not granted: {html.escape(', '.join(acct['missing']))} — reconnect and tick the box if you need it."
    return _page("Connected — you can close this tab",
                 f"{html.escape(acct['email'])} · {html.escape(services)}{extra}", True)


@router.post("/accounts/{email}/disconnect")
async def post_disconnect(email: str) -> dict:
    try:
        return await disconnect(email)
    except KeyError as exc:
        raise HTTPException(404, f"{email} isn't connected") from exc


@router.delete("/accounts/{email}")
async def delete_account(email: str) -> dict:
    return await post_disconnect(email)
