#!/usr/bin/env python3
"""Sanity-check the unpacked extension: manifest is valid JSON, every referenced file exists,
module imports resolve, and no remote code is referenced. Usage: python3 extension/dev/check.py"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    errors: list[str] = []
    m = json.loads((ROOT / "manifest.json").read_text())
    refs: set[str] = set()
    refs |= set(m.get("icons", {}).values())
    refs |= set(m.get("action", {}).get("default_icon", {}).values())
    refs.add(m["background"]["service_worker"])
    refs.add(m["side_panel"]["default_path"])
    for cs in m.get("content_scripts", []):
        refs |= set(cs.get("js", [])) | set(cs.get("css", []))
    # Files referenced from HTML and JS imports.
    for html in ROOT.glob("*.html"):
        for ref in re.findall(r'(?:src|href)="([^"#?]+)"', html.read_text()):
            if not ref.startswith(("http:", "https:")):
                refs.add(ref)
            else:
                errors.append(f"{html.name}: remote reference {ref}")
    for js in list(ROOT.glob("*.js")) + list(ROOT.glob("lib/*.js")):
        for ref in re.findall(r'(?:import\s*(?:[^"\']*from\s*)?|import\()\s*["\'](\.[^"\']+)["\']', js.read_text()):
            refs.add(str((js.parent / ref).resolve().relative_to(ROOT)))
    for ref in sorted(refs):
        if not (ROOT / ref).is_file():
            errors.append(f"missing file: {ref}")
    if m.get("manifest_version") != 3:
        errors.append("manifest_version must be 3")
    if set(m.get("permissions", [])) - {"sidePanel", "tabs", "storage", "activeTab", "scripting", "contextMenus"}:
        errors.append(f"unexpected permissions: {m['permissions']}")
    # Other sites are never granted up front: only optional (asked per site, for "Send paper to TanayOS").
    if set(m.get("host_permissions", [])) - {"http://127.0.0.1:4200/*", "http://localhost:4200/*"}:
        errors.append(f"unexpected host_permissions: {m['host_permissions']}")
    for js in ROOT.rglob("*.js"):
        src = js.read_text()
        if re.search(r"\beval\(|new Function\(", src):
            errors.append(f"{js.relative_to(ROOT)}: eval")
        # Remote fetch/import targets (mock.js holds sample URLs as display data only).
        if js.name != "mock.js" and re.search(r"https?://(?!127\.0\.0\.1|localhost)[a-z]", src):
            errors.append(f"{js.relative_to(ROOT)}: remote URL")
    for e in errors:
        print("ERROR", e)
    print(f"checked {len(refs)} referenced files: {'OK' if not errors else f'{len(errors)} problem(s)'}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
