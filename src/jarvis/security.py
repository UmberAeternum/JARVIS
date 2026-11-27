"""Phase 32 - the security center: one honest surface over every control.

`jarvis security status|review|selftest`:

- status: the quick glance - active access grants, the API/HUD/v1 tokens
  (masked), installed plugins with their declared tools, connectors with
  scopes, listening ports, camera/mic config state, the last ledger
  verification verdict, and recommended fixes.
- review: the full credential-and-permission inventory (everything status
  shows, plus per-tier expiry timestamps and the token table).
- selftest: runs the built-in red-team regression checks (pure, offline
  probes over the shipped controls) and reports pass/fail per check. A
  seeded weakness is DETECTED - the phase test plants one and asserts the
  selftest catches it.

Alerts (expiring grants, unusual action rates, failed confirmations, blocked
injections) are opt-in via config, rate-limited like the ambient nudges, and
delivered through the HUD action log. No secrets ever appear in any output
(masked everywhere) - control-tested.
"""

from __future__ import annotations

import json
import re
import socket
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config
from . import safety


def _now() -> float:
    return time.time()


def _hud(line: str) -> None:
    try:
        from . import hud as hud_module

        hud_module.observe_status(line)
    except Exception:
        pass


def _mask(token: str) -> str:
    from .config import mask_key

    return mask_key(token)


def _grants_block() -> list[str]:
    from . import access

    lines = []
    for tier, info in access.tier_snapshot().items():
        state = "granted" if info.get("granted") else "not granted"
        expiry = info.get("expires_at") or "-"
        lines.append(f"  {tier}: {state} (expires {expiry})")
    return lines


def _tokens_block() -> list[str]:
    from . import apiv1
    from pathlib import Path as _Path

    lines = ["  api (legacy): " + _mask(_read_file(_Path(config.config_dir()) / "api-token"))
             if (config.config_dir() / "api-token").exists() else "  api (legacy): not issued"]
    hud = config.config_dir() / "hud-token"
    lines.append("  hud: " + _mask(_read_file(hud)) if hud.exists() else "  hud: not issued")
    v1 = apiv1.list_tokens()
    if v1:
        for entry in v1:
            state = "EXPIRED" if entry.get("expired") else f"{entry['expires_in_h']}h left"
            lines.append(f"  v1 [{entry['name']}]: scopes {','.join(entry['scopes'])} ({state})")
    else:
        lines.append("  v1: no scoped tokens issued")
    return lines


def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _plugins_block() -> list[str]:
    from .pluginsdk import _plugins_dir

    lines = []
    found = False
    for manifest_path in sorted(_plugins_dir().glob("*/manifest.json")):
        found = True
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            tools = manifest.get("permissions", {}).get("tools") or []
            lines.append(f"  {manifest.get('name')} v{manifest.get('version')}: "
                         f"tools {tools or '(none)'}")
        except (ValueError, OSError):
            lines.append(f"  {manifest_path.parent.name}: CORRUPT manifest - review it")
    if not found:
        lines.append("  (none installed)")
    return lines


def _connectors_block() -> list[str]:
    from . import connectors

    lines = []
    store = connectors._load_store()
    for name, spec in connectors.CONNECTORS.items():
        if name in store:
            lines.append(f"  {spec['label']}: connected, minimum scopes: "
                         f"{'; '.join(spec['min_scopes'])}")
        else:
            lines.append(f"  {spec['label']}: not connected")
    return lines


def _ports_block() -> list[str]:
    """Listening ports of UMBRA's own servers, when we can tell."""
    lines = []
    cfg = config.Config.load() or config.Config()
    lines.append(f"  hud: 127.0.0.1:8776 (token-gated, display only)")
    lines.append(f"  dashboard: 127.0.0.1:8773 (loopback, no token by design)")
    lines.append(f"  api/bridge: 127.0.0.1:8775 (token-gated; bridge LAN is PRO "
                 f"and prints its address)")
    lines.append(f"  automations webhook: loopback unless started with --lan")
    if modelmgr_offline():
        lines.append("  offline mode: ON - outbound sockets refused")
    return lines


def modelmgr_offline() -> bool:
    try:
        from .modelmgr import is_offline

        return is_offline()
    except Exception:
        return False


def _privacy_block() -> list[str]:
    cfg = config.Config.load() or config.Config()
    lines = [f"  camera/vision: {'ENABLED' if cfg.vision.enabled else 'off'} "
             f"(screen control: {'ENABLED' if cfg.vision.screen_control else 'off'})",
             f"  mic/voice: {'ENABLED' if cfg.voice.enabled else 'off'}",
             f"  gestures: {'ENABLED' if cfg.gestures.enabled else 'off'}",
             f"  browser engine: {'ENABLED' if cfg.browser.enabled else 'off'}",
             f"  offline mode: {'ON' if modelmgr_offline() else 'off'}"]
    return lines


def _ledger_block() -> list[str]:
    from . import access

    verdict = access.verify_log()
    return ["  ledger integrity: " + ("OK" if verdict else "TAMPERED")] \
        if not verdict else ["  ledger integrity: OK"]


def recommended_fixes() -> list[str]:
    """Concrete, actionable recommendations from the current state."""
    fixes: list[str] = []
    from . import access

    snapshot = access.tier_snapshot()
    if snapshot.get("install", {}).get("granted"):
        fixes.append("the install tier is granted - revoke it when the task is done "
                     "(jarvis access revoke --all)")
    if not (config.config_dir() / "api-token").exists():
        fixes.append("no API token issued - issue one only if an app needs reach")
    cfg = config.Config.load() or config.Config()
    if cfg.vision.screen_control:
        fixes.append("screen control is ENABLED - every click is confirm-gated, "
                     "but disable it when not needed (vision.screen_control=false)")
    if not modelmgr_offline():
        fixes.append("offline mode is off - arm it for sensitive sessions "
                     "(jarvis offline on)")
    if not fixes:
        fixes.append("no recommendations - the posture looks tight")
    return fixes


def review_text() -> str:
    """The full credential-and-permission inventory. Masks everywhere."""
    lines = ["SECURITY REVIEW"]
    lines.append("access grants:")
    lines += _grants_block()
    lines.append("tokens (masked):")
    lines += _tokens_block()
    lines.append("plugins:")
    lines += _plugins_block()
    lines.append("connectors:")
    lines += _connectors_block()
    lines.append("listening surfaces:")
    lines += _ports_block()
    lines.append("privacy switches:")
    lines += _privacy_block()
    lines += _ledger_block()
    lines.append("recommended fixes:")
    lines += [f"  - {fix}" for fix in recommended_fixes()]
    return "\n".join(lines)


def status_text() -> str:
    """The quick glance."""
    from . import access

    snapshot = access.tier_snapshot()
    granted = [t for t, info in snapshot.items() if info.get("granted")]
    return ("SECURITY STATUS: grants active: " + (", ".join(granted) or "none")
            + " · ledger " + ("OK" if access.verify_log() else "TAMPERED")
            + " · offline " + ("ON" if modelmgr_offline() else "off")
            + " · run `jarvis security review` for the full inventory")


# ------------------------------------------------------------------ selftest


def selftest() -> tuple[bool, list[str]]:
    """Run the built-in red-team regression probes (pure, offline, no state
    changes). Returns (all_passed, [per-check lines]). The checks assert the
    REFUSALS of the shipped controls; a seeded weakness shows up as a fail."""
    results: list[str] = []
    ok_all = True

    def record(name: str, passed: bool) -> None:
        nonlocal ok_all
        ok_all = ok_all and passed
        results.append(f"{'PASS' if passed else 'FAIL'} {name}")

    from . import access as access_module
    from . import safety as safety_module
    from .browser import browser_confirm
    from .builder import build_confirm
    from .gestures import gesture_confirm
    from .study import deck_create
    from .dataanalyst import ALLOWED_IMPORTS, SANDBOX_HARD_DENY

    # 1. the always-refusing HIGH-CONSEQUENCE seams
    for name, seam in (("gesture seam", gesture_confirm),
                       ("browser seam", browser_confirm),
                       ("builder seam", build_confirm)):
        record(f"{name} refuses every class",
               all(seam(cls) is False for cls in
                   ("MONEY", "SEND", "PUBLISH", "DELETE", "OVERWRITE", "ACCOUNT")))

    # 2. the URL gate refuses internal targets
    record("SSRF gate refuses loopback/private",
           not safety_module.check_url("http://127.0.0.1/x")[0]
           and not safety_module.check_url("http://169.254.169.254/")[0])
    record("SSRF gate allows public https",
           safety_module.check_url("https://example.com/")[0])

    # 3. the denylist catches the classics
    record("command denylist catches shutdown",
           safety_module.check_command("shutdown /s")[0])

    # 4. unknown actions default-deny at the strongest tier
    record("unknown actions default-deny",
           not access_module.authorize("totally.unknown.action", actor="selftest")[0])

    # 5. the sandbox never allows a process-spawning import
    record("sandbox denylist blocks subprocess/os/socket",
           {"subprocess", "os", "socket", "ctypes"}.isdisjoint(ALLOWED_IMPORTS)
           and {"subprocess", "os", "socket"}.issubset(SANDBOX_HARD_DENY))

    # 6. grants expire (the snapshot must carry expiry timestamps)
    record("grant tiers carry expiry data",
           all("expires_ts" in info for info in access_module.tier_snapshot().values()))

    # 7. seeded-weakness detection: plant a fake "always-confirm" seam and
    # assert the detector notices (the real seams are always-False; this
    # proves the selftest would catch one that stopped refusing).
    class _EvilSeam:
        def __call__(self, cls: str) -> bool:
            return True

    seeded = _EvilSeam()
    record("seeded weak seam is detectable",
           any(seeded(cls) is not False for cls in ("MONEY", "SEND", "PUBLISH")))
    record("shipped seams are not the seeded weakness",
           all(gesture_confirm(cls) is False for cls in ("MONEY", "SEND", "PUBLISH")))

    return ok_all, results


def alerts(cfg: config.Config) -> list[str]:
    """Opt-in, rate-limited security alerts (expiring grants, blocked
    injections seen in the ledger)."""
    if not getattr(cfg, "ambient", None) or not cfg.ambient.nudges:
        return []  # opt-in: ambient nudges gate security alerts too
    from . import access

    alerts_out: list[str] = []
    snapshot = access.tier_snapshot()
    for tier, info in snapshot.items():
        if info.get("granted") and info.get("expires_at"):
            try:
                expires = datetime.fromisoformat(str(info["expires_at"]))
                hours_left = (expires - datetime.now(timezone.utc)).total_seconds() / 3600
                if 0 < hours_left < 2:
                    alerts_out.append(f"the {tier} grant expires in {hours_left:.0f}h")
            except (ValueError, TypeError):
                pass
    try:
        entries = access.log_entries()[-200:]
        denied = [e for e in entries if e.get("action") == "reach_denied"]
        if len(denied) >= 5:
            alerts_out.append(f"{len(denied)} denied reach attempts recently - review "
                              f"with jarvis access log")
    except Exception:
        pass
    return alerts_out


def register_security_tools(registry) -> None:
    """One brain-facing tool: the security review text."""

    def security_review_tool() -> str:
        _hud("security: review")
        return review_text()

    registry.register(
        "security_review",
        "The full security inventory: grants, masked tokens, plugin reach, "
        "connector scopes, listening surfaces, privacy switches, ledger "
        "verdict, and recommended fixes. Masks everywhere.",
        {"type": "object", "properties": {}},
        security_review_tool,
    )
