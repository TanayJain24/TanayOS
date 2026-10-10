"""Secrets (OAuth refresh tokens, API tokens) in the macOS Keychain — never in the repo or data/ files.

Service name "TanayOS"; account = a key like "google:name@gmail.com" or "todoist". Falls back to a 0600 file in
the data dir only when the `security` CLI is unavailable (non-macOS dev/test)."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

SERVICE = "TanayOS"


def _fallback_file() -> Path:
    base = Path(os.environ.get("TANAYOS_DATA_DIR") or Path(__file__).resolve().parents[3] / "data")
    return base / "secrets.json"


def _use_keychain() -> bool:
    return os.environ.get("TANAYOS_SECRETS_FILE") != "1" and Path("/usr/bin/security").exists()


def get_secret(key: str) -> str | None:
    if _use_keychain():
        r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", key, "-w"],
                           capture_output=True, text=True)
        return r.stdout.rstrip("\n") if r.returncode == 0 else None
    f = _fallback_file()
    return json.loads(f.read_text()).get(key) if f.is_file() else None


def set_secret(key: str, value: str) -> None:
    if _use_keychain():
        subprocess.run(["/usr/bin/security", "add-generic-password", "-U", "-s", SERVICE, "-a", key, "-w", value],
                       check=True, capture_output=True)
        return
    f = _fallback_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(f.read_text()) if f.is_file() else {}
    data[key] = value
    f.write_text(json.dumps(data))
    os.chmod(f, 0o600)


def delete_secret(key: str) -> None:
    if _use_keychain():
        subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", SERVICE, "-a", key], capture_output=True)
        return
    f = _fallback_file()
    if f.is_file():
        data = json.loads(f.read_text())
        data.pop(key, None)
        f.write_text(json.dumps(data))
