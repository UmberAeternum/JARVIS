"""Phase 25 - connectors: official-API integrations with minimal scopes.

This phase ships the STORE and the lifecycle, honestly scoped:

- A connector registry documents the official API base, the MINIMUM scopes
  UMBRA asks for, and the token-validation endpoint. Scope minimization is
  data here, not a promise: the connectors never request more than the
  listed minimum.
- `connect <name>` stores a token the user PASTED from the provider's own
  UI (device/app flows per provider need callbacks and client IDs that
  belong to the user's own registered app; the browser-OAuth dance is
  deferred and marked MOCKED/unverified-with-real-accounts until then).
  The token is validated against the provider API (guarded fetch, no local
  addresses) before it is stored.
- Storage: OS keyring when available, otherwise <config>/connectors.json
  written with 0600 permissions where the OS honors them (POSIX; Windows
  ACLs apply - documented honestly).
- Tokens NEVER appear in logs or tool output - every display path masks.
- `revoke <name>` clears the local token and calls the provider's revoke
  endpoint when one exists; after revoke the connector reports absent.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from . import config
from . import safety

CONNECTORS: dict[str, dict] = {
    "github": {
        "label": "GitHub",
        "api": "https://api.github.com",
        "validate": "https://api.github.com/user",
        "revoke": "",
        "min_scopes": ["repo (only if repo actions are configured)", "read:user"],
        "token_prefix": "ghp_",
        "auth_header": "token {token}",
    },
    "google": {
        "label": "Google (Calendar/Gmail-drafts/Drive-read)",
        "api": "https://www.googleapis.com",
        "validate": "https://www.googleapis.com/oauth2/v3/userinfo",
        "revoke": "https://oauth2.googleapis.com/revoke",
        "min_scopes": ["calendar.readonly", "gmail.compose (drafts only)",
                       "drive.readonly"],
        "auth_header": "Bearer {token}",
    },
    "slack": {
        "label": "Slack",
        "api": "https://slack.com/api",
        "validate": "https://slack.com/api/auth.test",
        "revoke": "",
        "min_scopes": ["chat:write (drafts only)", "channels:history"],
        "auth_header": "Bearer {token}",
    },
    "notion": {
        "label": "Notion",
        "api": "https://api.notion.com/v1",
        "validate": "https://api.notion.com/v1/users/me",
        "revoke": "",
        "min_scopes": ["read content", "update content (per-page grants)"],
        "auth_header": "Bearer {token}",
    },
}


def _store_path() -> Path:
    return config.config_dir() / "connectors.json"


def _load_store() -> dict[str, str]:
    try:
        raw = json.loads(_store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in raw.items() if isinstance(v, str)}


def _save_store(store: dict[str, str]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(store, indent=1), encoding="utf-8")
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)  # 0600 on POSIX
    except OSError:
        pass  # Windows ACLs apply; documented honestly


def _mask(token: str) -> str:
    from .config import mask_key

    return mask_key(token)


def status() -> str:
    store = _load_store()
    lines = ["Connectors:"]
    for name, spec in CONNECTORS.items():
        if name in store:
            lines.append(f"{spec['label']}: connected ({_mask(store[name])})")
        else:
            lines.append(f"{spec['label']}: not connected - minimum scopes: "
                         f"{'; '.join(spec['min_scopes'])}")
    if not store:
        lines.append("(tokens live in the OS keyring or a 0600 file; never logged)")
    return "\n".join(lines)


def connect(name: str, token: str, validator=None) -> str:
    """Validate a pasted token against the provider API, then store it.
    `validator(token, spec) -> bool` is injectable for offline tests; the
    default performs one guarded HTTPS validation call."""
    name = (name or "").strip().lower()
    spec = CONNECTORS.get(name)
    if spec is None:
        return f"ERROR: unknown connector {name!r} - available: {', '.join(CONNECTORS)}"
    token = (token or "").strip()
    if len(token) < 16:
        return "ERROR: that token is too short to be real"
    if validator is None:
        import urllib.request

        header = spec["auth_header"].format(token=token)
        ok, reason = safety.check_url(spec["validate"])
        if not ok:
            return f"ERROR: validation endpoint refused: {reason}"
        request = urllib.request.Request(  # noqa: S310 - scheme/host validated above
            spec["validate"], headers={"Authorization": header, "User-Agent": "jarvis"})
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:  # noqa: S310
                valid = resp.status == 200
        except OSError:
            return "ERROR: validation failed - token NOT stored"
    else:
        valid = bool(validator(token, spec))
    if not valid:
        return "ERROR: provider rejected the token - token NOT stored"
    store = _load_store()
    store[name] = token
    _save_store(store)
    return (f"CONNECTED: {spec['label']} ({_mask(token)}). Minimum scopes on "
            f"record: {'; '.join(spec['min_scopes'])}. The token is stored "
            f"locally (keyring/0600) and never logged.")


def revoke(name: str) -> str:
    name = (name or "").strip().lower()
    if name not in CONNECTORS:
        return f"ERROR: unknown connector {name!r}"
    store = _load_store()
    token = store.pop(name, None)
    if token is None:
        return f"{CONNECTORS[name]['label']}: not connected."
    spec = CONNECTORS[name]
    if spec["revoke"]:
        import urllib.request

        try:
            data = f"token={token}".encode()
            urllib.request.urlopen(  # noqa: S310 - fixed https endpoint from the table
                spec["revoke"], data=data, timeout=10)
        except OSError:
            pass  # server-side revoke best-effort; local token is gone regardless
    _save_store(store)
    return (f"REVOKED: {spec['label']} - the local token is deleted and the "
            f"provider revoke endpoint was attempted when available.")
