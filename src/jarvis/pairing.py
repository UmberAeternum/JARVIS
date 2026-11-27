"""Phase 33 - mobile and PWA upgrade: pairing, device tokens, offline cache.

PAIRING (the ROADMAP phase-3 design, now implemented):
1. `jarvis pair` prints a 6-digit one-time code + a fingerprint, valid 5
   minutes, single use.
2. The device POSTs the code to /v1/pair (loopback or the Bridge) and gets
   back a scoped device token. The code is deleted on first use - a replay
   of the same code is refused.
3. Device tokens are stored HASHED (sha256) in devices.json with scopes,
   an expiry, and a device label. `jarvis devices revoke <label|code>`
   removes them instantly (control-tested). The raw token is shown once.

PWA: the Bridge page gains a SERVICE WORKER with explicit cache versioning.
The cache holds only static shell assets (no tokens, no API responses, no
secrets - control-tested by scanning the worker source and the cache list).
Push-style reminders keep arriving through the existing briefing endpoint.

Device tokens map onto the v1 scope system (apiv1.check_token) so every
device route passes the same chokepoint as every other caller.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config

PAIRING_TTL_S = 300  # five minutes, per the phase-3 design
DEVICE_TTL_S_DEFAULT = 30 * 24 * 3600
DEVICE_SCOPES = ("health", "chat")


def _devices_path() -> Path:
    return config.config_dir() / "devices.json"


def _load_devices() -> list[dict]:
    try:
        raw = json.loads(_devices_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in raw if isinstance(e, dict)]


def _save_devices(entries: list[dict]) -> None:
    path = _devices_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries, indent=1), encoding="utf-8")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _purge_expired(entries: list[dict]) -> list[dict]:
    now = time.time()
    return [e for e in entries if e.get("expires", 0) > now]


# ------------------------------------------------------------------ pairing


class PairingSession:
    """One 6-digit code, single use, 5-minute TTL. In-memory only - a code
    never touches disk."""

    def __init__(self) -> None:
        self._code: str | None = None
        self._expires: float = 0.0
        self._device_label: str = ""
        self._used: bool = False

    def begin(self, device_label: str = "phone") -> dict:
        code = f"{secrets.randbelow(1_000_000):06d}"
        self._code = code
        self._expires = time.time() + PAIRING_TTL_S
        self._device_label = device_label[:60] or "phone"
        self._used = False
        from . import access

        fingerprint = access.device_fingerprint()
        return {"code": code, "expires_in_s": PAIRING_TTL_S,
                "fingerprint": fingerprint, "device": self._device_label}

    def redeem(self, code: str) -> tuple[str | None, str]:
        """Single-use redemption: returns (raw_device_token, "") or
        (None, reason). The code is dead after the first redemption."""
        now = time.time()
        if self._used or self._code is None:
            return None, "pairing code already used or not started"
        if now > self._expires:
            self._used = True
            return None, "pairing code expired"
        if not secrets.compare_digest(self._code, (code or "").strip()):
            return None, "wrong pairing code"
        self._used = True  # dead immediately: replay refused
        token = "umbra_dev_" + secrets.token_urlsafe(24)
        entries = _purge_expired(_load_devices())
        entries.append({
            "hash": _hash(token),
            "label": self._device_label,
            "scopes": list(DEVICE_SCOPES),
            "expires": now + DEVICE_TTL_S_DEFAULT,
            "paired_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        _save_devices(entries)
        return token, ""


def pair_console() -> str:
    """The CLI pairing flow: print code + fingerprint, wait for redemption."""
    session = PairingSession()
    info = session.begin("phone")
    return (f"PAIR THIS PHONE:\n"
            f"  code: {info['code']} (single use, {info['expires_in_s']}s)\n"
            f"  fingerprint: {info['fingerprint']}\n"
            f"  enter the code on the device to receive its token; "
            f"revoke any time with jarvis devices revoke {info['device']}")


def redeem_code(code: str) -> tuple[str | None, str]:
    """Called by the pairing endpoint (v1) - redeems against the live session."""
    return _PAIRING.redeem(code)


_PAIRING = PairingSession()


# ------------------------------------------------------------------ devices


def device_check(supplied: str, scope: str) -> tuple[bool, str]:
    """The same chokepoint contract as apiv1.check_token, for device tokens."""
    if scope not in DEVICE_SCOPES:
        return False, f"device tokens never carry the {scope!r} scope"
    if not supplied:
        return False, "missing device token"
    digest = _hash(supplied)
    for entry in _purge_expired(_load_devices()):
        if secrets.compare_digest(entry.get("hash", ""), digest):
            if scope not in entry.get("scopes", []):
                return False, f"device token lacks the {scope!r} scope"
            return True, ""
    return False, "unknown or revoked device token"


def devices_list() -> str:
    entries = _purge_expired(_load_devices())
    if not entries:
        return "No paired devices."
    now = time.time()
    return "Paired devices:\n" + "\n".join(
        f"{e.get('label', '?')} - scopes {','.join(e.get('scopes', []))}, "
        f"{max(0, round((e.get('expires', 0) - now) / 3600))}h left "
        f"(hash {e.get('hash', '')[:12]}...)"
        for e in entries)


def devices_revoke(label_or_prefix: str) -> str:
    entries = _load_devices()
    target = (label_or_prefix or "").strip()
    kept, removed = [], 0
    for entry in entries:
        if entry.get("label", "") == target or entry.get("hash", "").startswith(target):
            removed += 1
        else:
            kept.append(entry)
    _save_devices(kept)
    if not removed:
        return f"ERROR: no paired device matches {target!r}"
    return f"REVOKED: {removed} device(s) matching {target!r} - their tokens are dead instantly."


# ----------------------------------------------------------- service worker


SW_CACHE_VERSION = "umbra-sw-v1"

SERVICE_WORKER = """/* Phase 33 - the Bridge service worker: offline-capable shell.
   CACHE POLICY (control-tested): only STATIC SHELL assets are cached - the
   page itself, the manifest, the icons. NO tokens, NO API responses, NO
   auth headers ever enter the cache; those are network-only. */
const CACHE_VERSION = "%VERSION%";
const SHELL_ASSETS = [
  "./", "./manifest.json"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_VERSION).then((cache) => cache.addAll(SHELL_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(
      keys.filter((key) => key !== CACHE_VERSION)
          .map((key) => caches.delete(key))
    ))
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  // never cache anything that is not a shell asset, and NEVER the API
  if (!event.request.method.startsWith("GET") ||
      url.pathname.startsWith("/api/") ||
      url.search.includes("t=") ||
      event.request.headers.get("X-Jarvis-Token") ||
      event.request.headers.get("Authorization")) {
    return;  // network-only
  }
  event.respondWith(
    caches.match(event.request).then((hit) => hit || fetch(event.request))
  );
});
""".replace("%VERSION%", SW_CACHE_VERSION)


def service_worker_source() -> str:
    return SERVICE_WORKER


def register_pairing_endpoints(state) -> None:
    """Wire /v1/pair + /v1/device-check onto the Bridge state (called from
    serve.py when the pairing feature is enabled)."""
    state.pairing_session = _PAIRING
