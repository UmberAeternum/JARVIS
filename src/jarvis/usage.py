"""Phase 26 - usage/cost dashboard data + backup/restore of all UMBRA data.

Usage: aggregates route-log.jsonl (written by the privacy router) into
per-model, per-day, per-reason counts and spent estimates. The route log is
metadata-only by design (no prompt content), so the dashboard shows shape,
never text.

Backup: zips the ENTIRE config directory (config, memory, conversations,
health, kb, automations, plugins, manifests, tokens) with secrets BLANKED by
default - brain api_key entries and license keys are excluded unless
--include-secrets is passed explicitly. Encrypted backups use Fernet
(already a dependency via cryptography) with a PBKDF2-derived key from a
passphrase. Restore unpacks into the active profile; secrets stay excluded
unless the archive had them.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections import Counter
from pathlib import Path

from . import config

SECRET_KEYS = {"api_key", "license"}


def _route_log_path() -> Path:
    return config.config_dir() / "route-log.jsonl"


def usage_summary(days: int = 7) -> dict:
    """Aggregate the route log: per model, per day, per reason, spend."""
    by_model: Counter[str] = Counter()
    by_day: Counter[str] = Counter()
    by_reason: Counter[str] = Counter()
    spent = 0.0
    local_calls = cloud_calls = 0
    path = _route_log_path()
    if path.is_file():
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines[-20_000:]:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            model = str(entry.get("model", "unknown"))
            locality = str(entry.get("locality", "cloud"))
            if locality == "local":
                local_calls += 1
            else:
                cloud_calls += 1
            by_model[model] += 1
            by_reason[str(entry.get("reason", "unspecified"))] += 1
            day = str(entry.get("ts", ""))[:10] or "unknown"
            by_day[day] += 1
            try:
                spent += float(entry.get("cost", 0) or 0)
            except (TypeError, ValueError):
                pass
    return {"by_model": dict(by_model), "by_day": dict(sorted(by_day.items())[-days:]),
            "by_reason": dict(by_reason), "local_calls": local_calls,
            "cloud_calls": cloud_calls, "spent_estimate": round(spent, 4)}


def usage_text(days: int = 7) -> str:
    data = usage_summary(days)
    lines = [f"USAGE (last {days} day(s) of route-log metadata):",
             f"  calls: {data['local_calls']} local, {data['cloud_calls']} cloud · "
             f"estimated spend {data['spent_estimate']:.4f}"]
    if data["by_model"]:
        lines.append("  by model: " + ", ".join(
            f"{model} x{n}" for model, n in sorted(data["by_model"].items(),
                                                   key=lambda kv: -kv[1])[:8]))
    if data["by_reason"]:
        lines.append("  by reason: " + ", ".join(
            f"{reason} x{n}" for reason, n in sorted(data["by_reason"].items(),
                                                     key=lambda kv: -kv[1])[:8]))
    if data["by_day"]:
        lines.append("  by day: " + ", ".join(
            f"{day} x{n}" for day, n in data["by_day"].items()))
    if data["local_calls"] + data["cloud_calls"] == 0:
        lines.append("  (no routed calls recorded yet)")
    return "\n".join(lines)


# ------------------------------------------------------------------- backup


def _config_files() -> list[Path]:
    root = config.config_dir()
    files = [p for p in sorted(root.rglob("*"))
             if p.is_file() and "__pycache__" not in p.parts
             and p.suffix not in (".pyc",)]
    return files[:2000]


def _scrub(payload: str) -> str:
    """Blank secret-shaped values in config-like JSON text."""
    try:
        doc = json.loads(payload)
    except ValueError:
        return payload
    if isinstance(doc, dict):
        for key, value in list(doc.items()):
            if key.lower() in SECRET_KEYS and isinstance(value, str) and value:
                doc[key] = "(excluded from backup)"
            elif isinstance(value, dict):
                doc[key] = json.loads(_scrub(json.dumps(value)))
                if isinstance(doc[key], dict) and "api_key" in doc[key]:
                    doc[key]["api_key"] = "(excluded from backup)"
                if isinstance(doc[key], dict) and doc[key].get("primary", {}) is not None:
                    primary = doc[key].get("primary")
                    if isinstance(primary, dict) and primary.get("api_key"):
                        primary["api_key"] = ""
                    fallback = doc[key].get("fallback")
                    if isinstance(fallback, dict) and fallback and fallback.get("api_key"):
                        fallback["api_key"] = ""
    return json.dumps(doc)


def create_backup(out_path: Path, include_secrets: bool = False,
                  passphrase: str = "") -> str:
    """Zip the config directory. Secrets excluded by default; passphrase
    encrypts the zip payload with Fernet (PBKDF2 key)."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    files = _config_files()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            data = path.read_bytes()
            rel = path.relative_to(config.config_dir()).as_posix()
            if not include_secrets and (path.name == "config.json"):
                data = _scrub(data.decode("utf-8", "replace")).encode("utf-8")
            if not include_secrets and path.name in ("license.key", "connectors.json",
                                                     "api-token", "hud-token"):
                data = b""
            zf.writestr(rel, data)
        zf.writestr("UMBRA-BACKUP-META", json.dumps(
            {"schema": 1, "include_secrets": include_secrets, "encrypted": bool(passphrase)}))
    payload = buffer.getvalue()
    if passphrase:
        from cryptography.fernet import Fernet
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
        from cryptography.hazmat.primitives import hashes
        import base64
        import os as os_module

        salt = os_module.urandom(16)
        kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt,
                         iterations=480_000)
        key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))
        token = Fernet(key).encrypt(payload)
        # the salt is base64url so the ':' separator can never collide with
        # its bytes (raw random salt bytes broke decryption ~6% of the time)
        salt_b64 = base64.urlsafe_b64encode(salt)
        payload = b"UMBRA-ENC1:" + salt_b64 + b":" + token
    out_path.write_bytes(payload)
    return (f"BACKUP: {out_path} ({len(files)} file(s), {len(payload):,} bytes, "
            f"{'encrypted, ' if passphrase else ''}secrets "
            f"{'included' if include_secrets else 'excluded'})")


def restore_backup(archive_path: Path, passphrase: str = "",
                   confirm: bool = False) -> str:
    """Restore a backup into the active profile. Confirm-gated (it
    overwrites current data)."""
    if not confirm:
        return "BLOCKED: restoring overwrites the active profile's data - confirm first."
    archive_path = Path(archive_path)
    if not archive_path.is_file():
        return f"ERROR: no such archive: {archive_path}"
    payload = archive_path.read_bytes()
    if payload.startswith(b"UMBRA-ENC1:"):
        if not passphrase:
            return "ERROR: this backup is encrypted - pass the passphrase."
        from cryptography.fernet import Fernet
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
        from cryptography.hazmat.primitives import hashes
        import base64

        try:
            _magic, salt_b64, token = payload.split(b":", 2)
            salt = base64.urlsafe_b64decode(salt_b64)
            kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt,
                             iterations=480_000)
            key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))
            payload = Fernet(key).decrypt(token)
        except Exception:
            return "ERROR: wrong passphrase or corrupted archive - nothing restored."
    restored = 0
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            try:
                meta = json.loads(zf.read("UMBRA-BACKUP-META").decode("utf-8"))
            except KeyError:
                return "ERROR: not a UMBRA backup archive (no metadata) - nothing restored."
            for name in zf.namelist():
                if name == "UMBRA-BACKUP-META":
                    continue
                rel = Path(name).as_posix()
                if rel.startswith("/") or ".." in Path(rel).parts:
                    return f"REFUSED: zip-slip member rejected: {name!r}"
                destination = config.config_dir() / rel
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(zf.read(name))
                restored += 1
    except zipfile.BadZipFile:
        return "ERROR: not a valid backup archive - nothing restored."
    return (f"RESTORED: {restored} file(s) into {config.config_dir()} "
            f"(schema {meta.get('schema')}, secrets "
            f"{'included' if meta.get('include_secrets') else 'were excluded'})")
