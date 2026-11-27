"""Phase 26 - the public API v1: scoped, expiring tokens + versioned routes.

Tokens live in <config>/api-v1-tokens.json as sha256 HASHES with scopes and
an expiry - the raw token is shown once at issue time and never stored.
Scopes: "health", "tools", "chat" (each maps onto the existing
access.authorize() chokepoint; a scope is necessary but never sufficient).
Routes (all token-gated, loopback):
    GET  /v1/health   (scope: health)
    GET  /v1/tools    (scope: tools)
    POST /v1/chat     (scope: chat)
The legacy (unversioned) routes keep working exactly as before.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config

SCOPES = ("health", "tools", "chat")
TOKEN_TTL_S_DEFAULT = 7 * 24 * 3600


def _store_path() -> Path:
    return config.config_dir() / "api-v1-tokens.json"


def _load_store() -> list[dict]:
    try:
        raw = json.loads(_store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [entry for entry in raw if isinstance(entry, dict)]


def _save_store(entries: list[dict]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries, indent=1), encoding="utf-8")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_token(scopes: list[str], days: int = 7, name: str = "") -> tuple[str | None, str]:
    """Issue a scoped, expiring token. Returns (raw_token, "") or
    (None, reason) - the raw token is shown ONCE and never stored."""
    scopes = [s.strip().lower() for s in scopes if s.strip()]
    if not scopes or any(s not in SCOPES for s in scopes):
        return None, f"scopes must be a non-empty subset of {', '.join(SCOPES)}"
    days = max(1, min(int(days), 365))
    token = "umbra_" + secrets.token_urlsafe(24)
    entries = [e for e in _load_store() if e.get("expires", 0) > time.time()]
    entries.append({
        "hash": _hash_token(token),
        "scopes": scopes,
        "name": (name or "issued")[:60],
        "expires": time.time() + days * 24 * 3600,
        "issued_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    _save_store(entries)
    return token, ""


def list_tokens() -> list[dict]:
    now = time.time()
    return [{"name": e.get("name", ""), "scopes": e.get("scopes", []),
             "expires_in_h": max(0, round((e.get("expires", 0) - now) / 3600, 1)),
             "expired": e.get("expires", 0) <= now}
            for e in _load_store()]


def revoke_token(name_or_prefix: str) -> str:
    entries = _load_store()
    target = name_or_prefix.strip()
    kept, removed = [], 0
    for entry in entries:
        matches = (entry.get("name", "") == target
                   or entry.get("hash", "").startswith(target))
        if matches:
            removed += 1
        else:
            kept.append(entry)
    _save_store(kept)
    return f"REVOKED: {removed} token(s) matching {target!r}"


def check_token(supplied: str, scope: str) -> tuple[bool, str]:
    """(ok, "") when a valid, unexpired token carries the scope. A hash
    comparison against the store; expired tokens fail closed."""
    if scope not in SCOPES:
        return False, f"unknown scope {scope!r}"
    if not supplied:
        return False, "missing token"
    digest = _hash_token(supplied)
    for entry in _load_store():
        if secrets.compare_digest(entry.get("hash", ""), digest):
            if entry.get("expires", 0) <= time.time():
                return False, "token expired"
            if scope not in entry.get("scopes", []):
                return False, f"token lacks the {scope!r} scope"
            return True, ""
    return False, "unknown token"
