"""Phase 34 - the signed plugin marketplace: a LOCAL registry format with
Ed25519-signed manifests.

Registry format (a plugin zip + a sidecar signed manifest):
    manifest.json   {name, version, permissions, entry, actions,
                     files: {relpath: sha256}}
    signature       base64 Ed25519 over the canonical manifest JSON
                    (sort_keys + tight separators - the updates.py format)

Verification at install:
- the signature must verify against the embedded publisher public key
  (licensing.PUBLIC_KEY_B64 - the same key that signs releases), OR the
  user explicitly opts in per plugin (--trust) after seeing the permissions
- every file's sha256 must match the manifest
- the plugin must not appear on the REVOCATION LIST (local file checked at
  install and cached at runtime; keyed by manifest sha256 or plugin name)
- downgrade protection: reinstalling an OLDER version than installed is
  refused unless forced

Publisher key material never ships; the product verifies only. The
marketplace itself is a FOLDER the user points at - no remote store.
"""

from __future__ import annotations

import base64
import json
import zipfile
from pathlib import Path

from . import config
from . import pluginsdk
from . import safety


def canonical_manifest_bytes(manifest: dict) -> bytes:
    """The exact bytes the Ed25519 signature covers (updates.py format)."""
    return json.dumps(manifest, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def verify_signature(manifest: dict, signature_b64: str) -> bool:
    """True only when the signature verifies against the publisher key."""
    try:
        import base64 as b64

        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from . import licensing

        public = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(licensing.PUBLIC_KEY_B64))
        public.verify(b64.b64decode(signature_b64),
                      canonical_manifest_bytes(manifest))
        return True
    except Exception:
        return False


def _revocation_path() -> Path:
    return config.config_dir() / "revoked-plugins.txt"


def _revoked_set() -> set[str]:
    try:
        lines = _revocation_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {line.strip() for line in lines if line.strip()}


def revoke_plugin(name_or_hash: str) -> str:
    """Add a plugin name or manifest hash to the local revocation list."""
    entry = (name_or_hash or "").strip()
    if not entry:
        return "ERROR: give a plugin name or manifest hash"
    revoked = _revoked_set()
    if entry in revoked:
        return f"Already revoked: {entry}"
    _revocation_path().parent.mkdir(parents=True, exist_ok=True)
    with _revocation_path().open("a", encoding="utf-8") as fh:
        fh.write(entry + "\n")
    return f"REVOKED: {entry} (installs and runtime checks will refuse it)"


def is_revoked(name: str, manifest_hash: str = "") -> bool:
    revoked = _revoked_set()
    return name in revoked or (manifest_hash and manifest_hash in revoked)


def load_registry_bundle(bundle_path: Path, signature_b64: str,
                         trust_unsigned: bool = False,
                         confirm_fn=None) -> str:
    """Load a plugin zip from the registry: verify signature + hashes +
    revocation + downgrade, then hand it to pluginsdk.install. The
    permission prompt still shows - verification never skips the prompt."""
    from . import pluginsdk

    bundle_path = Path(bundle_path)
    if not bundle_path.is_file():
        return f"ERROR: no such bundle: {bundle_path}"
    try:
        with zipfile.ZipFile(bundle_path) as zf:
            names = zf.namelist()
            if "manifest.json" not in names:
                return "ERROR: bundle has no manifest.json"
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            file_hashes: dict[str, str] = manifest.get("file_hashes") or {}
            # hash every shipped file against the manifest
            for rel in names:
                if rel == "manifest.json" or rel.endswith("/"):
                    continue
                digest = _sha256_of(zf.read(rel))
                expected = file_hashes.get(rel)
                if expected is None:
                    return (f"REFUSED: {rel!r} is not covered by the signed "
                            f"manifest - every file must be hashed.")
                if digest != expected:
                    return (f"REFUSED: {rel!r} hash mismatch - the bundle is "
                            f"tampered or the manifest is stale.")
            extra = set(file_hashes) - {n for n in names if not n.endswith("/")}
            if extra:
                return f"REFUSED: manifest hashes files that are missing: {sorted(extra)[:3]}"
    except zipfile.BadZipFile:
        return "ERROR: not a valid zip bundle"
    except (ValueError, KeyError) as exc:
        return f"ERROR: malformed bundle: {exc}"

    manifest_hash = _sha256_of(canonical_manifest_bytes(manifest))
    if is_revoked(str(manifest.get("name", "")), manifest_hash):
        return (f"REFUSED: plugin {manifest.get('name')!r} is on the revocation "
                f"list - install refused at any trust level.")
    signed = verify_signature(manifest, signature_b64)
    if not signed and not trust_unsigned:
        return (f"REFUSED: the publisher signature does not verify. Install is "
                f"refused - override per plugin only if you truly mean it "
                f"(registry load with trust_unsigned=true).")
    if not signed:
        # explicit per-plugin opt-in: prompt shows that this is UNSIGNED
        description = (f"Install UNSIGNED plugin {manifest.get('name')!r} without "
                       f"publisher verification? The contents are unverified.")
        approved = bool(confirm_fn(description)) if confirm_fn is not None \
            else _interactive_confirm(description)
        if not approved:
            return "BLOCKED: the user declined the unsigned override."

    # downgrade protection: refuse an older version than installed
    installed = _installed_version(str(manifest.get("name", "")))
    if installed and _version_tuple(installed) > _version_tuple(str(manifest.get("version", "0"))):
        return (f"REFUSED: downgrade - installed version {installed} is newer "
                f"than bundle version {manifest.get('version')}.")

    return pluginsdk.install_from_files(manifest, files_from_zip(bundle_path),
                                        confirm_fn=confirm_fn,
                                        publisher_verified=signed)


def files_from_zip(bundle_path: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(bundle_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            files[Path(info.filename).as_posix()] = zf.read(info)
    return files


def _sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _installed_version(name: str) -> str | None:
    manifest_path = pluginsdk._plugins_dir() / name / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8")).get("version")
    except (ValueError, OSError):
        return None


def _version_tuple(version: str) -> tuple[int, ...]:
    parts = []
    for piece in str(version).split("."):
        digits = ""
        for ch in piece:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits or 0))
    return tuple(parts) or (0,)


import hashlib  # noqa: E402


def _interactive_confirm(description: str) -> bool:
    try:
        from rich.prompt import Confirm

        return Confirm.ask(f"[yellow]{description}[/]", default=False)
    except Exception:
        return False
