"""Google OAuth for TanayOS (owned by the Google/Calendar agent; the Gmail agent codes against this interface).

Accounts are connected through a local OAuth flow (Desktop-app client the user creates in Google Cloud; client
id/secret and per-account refresh tokens live in the macOS Keychain via secrets_store). Gmail is READ-ONLY.
"""
from __future__ import annotations

GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
CALENDAR = "https://www.googleapis.com/auth/calendar"  # read + write (writes always need the user's confirm)
OPENID = ["openid", "https://www.googleapis.com/auth/userinfo.email"]


def accounts() -> list[dict]:
    """Connected accounts: [{"email": str, "scopes": [str], "connected_at": iso}]."""
    raise NotImplementedError


async def access_token(email: str, scope: str) -> str:
    """A fresh access token for `email` that includes `scope` (refreshing as needed). Raises if not connected."""
    raise NotImplementedError
