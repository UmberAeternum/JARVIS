"""Offline dependency advisory list for the phase-21 dependency risk check.

Curated, small, LOCAL - the scanner never touches the network. Each entry is
a known notable risk with the pin or practice that avoids it. This list is a
floor, not a reference: it catches the classics; it cannot know about
yesterday's CVE. Users extend it via <config>/dep-advisories.json
({"package": {"risk": "...", "reason": "..."}}) which is merged on top.
"""

from __future__ import annotations

import json
from pathlib import Path

ADVISORIES: dict[str, dict[str, str]] = {
    "pyyaml": {
        "risk": "high",
        "reason": "yaml.load() without SafeLoader has RCE history; pin >=5.4 and always use SafeLoader.",
    },
    "pillow": {
        "risk": "medium",
        "reason": "Decompression-bomb fixes landed repeatedly before 9.x; pin >=9.0.",
    },
    "paramiko": {
        "risk": "medium",
        "reason": "Auth-bypass CVEs fixed in 2.x line; pin >=2.10 and verify host keys.",
    },
    "django": {
        "risk": "medium",
        "reason": "Rapid CVE cadence; track the latest supported series and never pin an EOL major.",
    },
    "requests": {
        "risk": "low",
        "reason": "Pre-2.20 versions trusted malformed URLs (CVE-2018-18074); pin >=2.31.",
    },
    "urllib3": {
        "risk": "medium",
        "reason": "Cookie-leak and proxy CVEs before 2.x; pin >=2.0 when the stack allows.",
    },
    "cryptography": {
        "risk": "medium",
        "reason": "OpenSSL-bundling package with frequent CVEs; stay on the newest release line.",
    },
    "setuptools": {
        "risk": "medium",
        "reason": "Package-index download CVEs (2022-40897 era); pin >=65.5 in build environments.",
    },
    "ansible": {
        "risk": "high",
        "reason": "Vault/templing CVEs accumulate fast; pin the newest maintained series.",
    },
    "tensorflow": {
        "risk": "high",
        "reason": "Untrusted-model-load RCE history; only run trusted models, pin the newest line.",
    },
    "jupyter-server": {
        "risk": "high",
        "reason": "Auth-bypass CVEs (2023-323xx era); never expose a server binding publicly.",
    },
    "fastapi": {
        "risk": "low",
        "reason": "Keep current; older pins miss the starlette CVE fixes underneath.",
    },
}


def load_user_advisories(config_dir: Path) -> dict[str, dict[str, str]]:
    """Merge the user's local advisory extensions, tolerating a bad file."""
    path = config_dir / "dep-advisories.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    merged: dict[str, dict[str, str]] = {}
    for name, entry in raw.items():
        if isinstance(entry, dict) and "risk" in entry and "reason" in entry:
            merged[str(name).lower()] = {
                "risk": str(entry["risk"]),
                "reason": str(entry["reason"]),
            }
    return merged
