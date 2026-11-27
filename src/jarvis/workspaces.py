"""Phase 31 - workspaces and roles: isolation on the profiles seed.

A workspace is a named profile directory (<base>/profiles/<name>/) - memory,
kb, automations, plugins, tokens and every config_dir()-resolved store
isolate automatically because all modules resolve the directory at call
time. On top of profiles:

- ROLES: each workspace has roles.json mapping member names to owner/editor/
  viewer. `require_role()` gates every mutating command (viewer is
  read-only; editor can create/edit; only owner can delete the workspace or
  manage roles). API routes call the same helper.
- AUDIT: the existing hash-chained access ledger is per-config-dir, so each
  workspace's audit trail is independent and `verify` works per workspace.
- DELETE: owner-confirmed; removes the whole tree (residue-tested).
- SHARING: an encrypted export bundle (Fernet over the profile export,
  PBKDF2 key from a passphrase). No cloud sync in this phase - stated.

Roles are stored INSIDE the workspace directory; the default workspace
(plain config dir) has a single implicit owner (the local user).
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import stat
from pathlib import Path

from . import config
from . import profiles

ROLES = ("viewer", "editor", "owner")  # ascending privilege
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{1,31}")
ROLES_FILE = "roles.json"


def _hud(line: str) -> None:
    try:
        from . import hud as hud_module

        hud_module.observe_status(line)
    except Exception:
        pass


def workspace_dir(name: str) -> Path:
    return profiles.profile_dir(name)


def _roles_path(name: str) -> Path:
    return workspace_dir(name) / ROLES_FILE


def _load_roles(name: str) -> dict[str, str]:
    try:
        raw = json.loads(_roles_path(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in raw.items() if v in ROLES}


def _save_roles(name: str, roles: dict[str, str]) -> None:
    path = _roles_path(name)
    path.write_text(json.dumps(roles, indent=1), encoding="utf-8")
    try:
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass  # POSIX-only hardening; Windows ACLs apply


def create_workspace(name: str, owner: str = "local-user") -> str:
    """Create a workspace directory with the creator as owner."""
    name = (name or "").strip()
    try:
        name = profiles.validate_name(name)
    except ValueError as exc:
        return f"ERROR: {exc}"
    if name == profiles.DEFAULT:
        return "ERROR: the default workspace is the existing config directory"
    if profiles.profile_exists(name):
        return f"ERROR: workspace {name!r} already exists"
    profiles.create_profile(name)
    _save_roles(name, {owner: "owner"})
    _hud(f"workspaces: created {name}")
    return (f"WORKSPACE CREATED: {name} (owner: {owner}). Everything resolved "
            f"through it - memory, kb, automations, plugins, tokens, grants, "
            f"audit ledger - is isolated. Enter with `jarvis workspace use {name}`.")


def list_workspaces() -> str:
    rows = []
    for entry in profiles.list_profiles():
        roles = _load_roles(entry["name"])
        rows.append(f"{entry['name']}" + (" (default)" if entry["name"] == profiles.DEFAULT else "")
                    + f" - members: {', '.join(sorted(roles)) or '(none recorded)'}")
    return "Workspaces:\n" + "\n".join(rows)


def use_workspace(name: str) -> str:
    name = (name or "").strip()
    try:
        profiles.validate_name(name)
    except ValueError as exc:
        return f"ERROR: {exc}"
    if name != profiles.DEFAULT and not profiles.profile_exists(name):
        return f"ERROR: workspace {name!r} does not exist"
    profiles.use_profile(name)
    return f"ACTIVE WORKSPACE: {name}"


def active_workspace() -> str:
    return config.active_profile()


def require_role(name: str, member: str, needed: str) -> tuple[bool, str]:
    """The role gate: viewer < editor < owner. Unknown members are denied on
    shared workspaces; the default workspace's local user is implicit owner."""
    if needed not in ROLES:
        return False, f"unknown role {needed!r}"
    needed_rank = ROLES.index(needed)
    if name == profiles.DEFAULT:
        return True, "default workspace: local user"
    roles = _load_roles(name)
    role = roles.get(member, "")
    if not role:
        return False, f"{member!r} is not a member of workspace {name!r}"
    if ROLES.index(role) < needed_rank:
        return False, f"role {role} lacks {needed} reach"
    return True, ""


def grant_role(name: str, member: str, role: str, actor: str,
               confirm_fn=None) -> str:
    """Owner-only: grant or change a member's role in a shared workspace."""
    if name == profiles.DEFAULT:
        return "ERROR: the default workspace has no role management"
    ok, reason = require_role(name, actor, "owner")
    if not ok:
        return f"REFUSED: {reason}"
    if role not in ROLES:
        return f"ERROR: role must be one of {', '.join(ROLES)}"
    member = (member or "").strip()
    if not member:
        return "ERROR: member name is required"
    roles = _load_roles(name)
    description = f"Grant {role} on workspace {name} to {member}? (current: {roles.get(member, '(none)')})"
    approved = bool(confirm_fn(description)) if confirm_fn is not None \
        else _interactive_confirm(description)
    if not approved:
        return "BLOCKED: the user declined this role change."
    roles[member] = role
    _save_roles(name, roles)
    from . import access
    from .config import using_profile

    with using_profile(name):  # the entry belongs in the WORKSPACE's ledger
        access.log_append("workspace_role", f"{name}: {member} -> {role}", actor=actor)
    return f"ROLE SET: {member} is {role} on {name}"


def delete_workspace(name: str, actor: str, confirm: bool = False) -> str:
    """Owner-confirmed removal of the whole workspace tree."""
    if name == profiles.DEFAULT:
        return "ERROR: the default workspace cannot be deleted"
    ok, reason = require_role(name, actor, "owner")
    if not ok:
        return f"REFUSED: {reason}"
    if not profiles.profile_exists(name):
        return f"ERROR: workspace {name!r} does not exist"
    if not confirm:
        return ("BLOCKED: deleting a workspace removes EVERYTHING in it "
                "(memory, kb, automations, plugins, grants, audit) - confirm first.")
    if config.active_profile() == name:
        profiles.use_profile(profiles.DEFAULT)
    profiles.delete_profile(name)  # explicit, auditable removal
    return f"WORKSPACE DELETED: {name} (tree removed, no residue)"


def export_bundle(name: str, out_path: Path, passphrase: str) -> str:
    """Encrypted share bundle: the workspace's config + data zipped and
    Fernet-encrypted with a passphrase-derived key. No cloud sync."""
    if name != profiles.DEFAULT and not profiles.profile_exists(name):
        return f"ERROR: workspace {name!r} does not exist"
    from . import usage as usage_module

    from .config import using_profile

    with using_profile(name):
        result = usage_module.create_backup(out_path, include_secrets=False,
                                            passphrase=passphrase)
    return f"SHARE BUNDLE ({name}): {result} - no cloud sync; hand the file over yourself."


def import_bundle(name: str, archive_path: Path, passphrase: str,
                  confirm: bool = False) -> str:
    """Restore a share bundle INTO a workspace (creates it if needed)."""
    if not NAME_RE.fullmatch(name or ""):
        return "ERROR: bad workspace name"
    created = ""
    if name != profiles.DEFAULT and not profiles.profile_exists(name):
        profiles.create_profile(name)
        _save_roles(name, {"local-user": "owner"})
        created = f" (workspace {name} created)"
    from .config import using_profile

    with using_profile(name):
        from . import usage as usage_module

        result = usage_module.restore_backup(archive_path, passphrase=passphrase,
                                             confirm=confirm)
    return f"IMPORT into {name}{created}: {result}"


def _interactive_confirm(description: str) -> bool:
    try:
        from rich.prompt import Confirm

        return Confirm.ask(f"[yellow]{description}[/]", default=False)
    except Exception:
        return False


def register_workspace_tools(registry) -> None:
    """Two brain-facing tools: list/show workspaces. Create/delete/grant are
    human CLI actions (they prompt or need the owner role)."""

    def workspace_list() -> str:
        return list_workspaces() + f"\nactive: {active_workspace()}"

    registry.register(
        "workspace_list",
        "List workspaces, their members+roles, and the active one.",
        {"type": "object", "properties": {}},
        workspace_list,
    )
