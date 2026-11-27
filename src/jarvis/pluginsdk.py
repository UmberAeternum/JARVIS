"""Phase 26 - the plugin SDK: manifest-declared capabilities, walled runs.

A plugin is a FOLDER (or zip) with a manifest.json:

    {"name": "weather-notes", "version": "1.0.0",
     "permissions": {"tools": ["memory_save"], "domains": [],
                     "file_scopes": []},
     "entry": "main.py",
     "actions": [{"tool": "memory_save", "args": {...}}]}

Install is LOCAL-ONLY from a folder or zip, guarded (zip-slip refused,
per-file SHA-256 recorded), and requires a permission prompt that shows
exactly what the plugin may reach. No silent auto-update - installing the
same name again is an explicit re-install that re-prompts.

Reach rules (all in code):
- A plugin's TOOL actions are dispatched ONLY through its declared tool
  list; an undeclared tool is refused before authorize()/dispatch. Declared
  actions still pass the access.authorize() chokepoint (actor=plugin:<name>)
  and the registry's confirm gate - plugins never escape the global rules,
  and HIGH-CONSEQUENCE tools are refused outright for plugins.
- A plugin's ENTRY SCRIPT runs in the same walled sandbox as the data
  analyst (isolated -I interpreter, temp copies of the plugin's own files
  only, import allowlist, no network in v1, hard timeout, kill-switch
  killed). The declared "domains" are stored for the connectors era and
  are NOT live in v1 - stated plainly.
- UMBRA tokens never enter a plugin's temp directory: only the plugin's own
  files are copied.
- Uninstall removes the installed directory and its registry entry - no
  residue (control-tested).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

from . import config
from . import safety

NAME_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{1,39}")
SEMVER_RE = re.compile(r"\d+\.\d+(\.\d+)?")
MAX_PLUGIN_BYTES = 5_000_000
MAX_PLUGIN_FILES = 100

REQUIRED_MANIFEST = ("name", "version", "permissions", "entry")


def _plugins_dir() -> Path:
    directory = config.config_dir() / "plugins"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _hud(line: str) -> None:
    try:
        from . import hud as hud_module

        hud_module.observe_status(line)
    except Exception:
        pass


def _should_stop() -> bool:
    try:
        from . import hud as hud_module

        return hud_module.should_stop()
    except Exception:
        return False


def validate_manifest(manifest: dict) -> tuple[dict | None, str]:
    """(manifest, "") when the declaration is well-formed; (None, reason)."""
    if not isinstance(manifest, dict):
        return None, "manifest must be a JSON object"
    for field in REQUIRED_MANIFEST:
        if field not in manifest:
            return None, f"manifest missing {field!r}"
    name = str(manifest.get("name", ""))
    if not NAME_RE.fullmatch(name):
        return None, "plugin name must be 2-40 chars: lowercase letters, digits, dot, dash"
    if not SEMVER_RE.fullmatch(str(manifest.get("version", ""))):
        return None, "version must be semver-ish (1.0 or 1.0.0)"
    permissions = manifest.get("permissions") or {}
    if not isinstance(permissions, dict):
        return None, "permissions must be an object"
    for key in ("tools", "domains", "file_scopes"):
        values = permissions.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            return None, f"permissions.{key} must be a list of strings"
        if key == "tools":
            for tool in values:
                if not re.fullmatch(r"[a-z_0-9]{2,40}", tool):
                    return None, f"bad tool name in permissions.tools: {tool!r}"
    if not isinstance(manifest.get("entry", ""), str):
        return None, "entry must be a script filename"
    entry = manifest.get("entry", "")
    if entry and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,60}", entry):
        return None, "entry must be a plain filename"
    for action in manifest.get("actions", []):
        if not isinstance(action, dict) or "tool" not in action:
            return None, "every action needs a tool"
        if action["tool"] not in (permissions.get("tools") or []):
            return None, (f"action {action['tool']!r} is not in permissions.tools - "
                          f"a plugin can never propose an undeclared tool")
    return manifest, ""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def install(source: str, confirm_fn=None) -> str:
    """Install from a folder or zip with a permission prompt. Zip-slip and
    oversize archives are refused; hashes are recorded in the manifest copy."""
    src = Path(source).expanduser()
    if not src.exists():
        return f"ERROR: not a path: {source}"
    files: dict[str, bytes] = {}
    if src.is_dir():
        for path in sorted(src.rglob("*")):
            if path.is_file():
                rel = path.relative_to(src).as_posix()
                files[rel] = path.read_bytes()
    elif src.suffix.lower() == ".zip":
        with zipfile.ZipFile(src) as zf:
            for info in zf.infolist():
                rel = Path(info.filename).as_posix()
                if rel.startswith("/") or ".." in Path(rel).parts:
                    return f"REFUSED: zip-slip member rejected: {info.filename!r}"
                if info.is_dir():
                    continue
                files[rel] = zf.read(info)
    else:
        return "ERROR: install from a plugin folder or .zip"
    if len(files) > MAX_PLUGIN_FILES:
        return f"ERROR: too many files (cap {MAX_PLUGIN_FILES})"
    total = sum(len(data) for data in files.values())
    if total > MAX_PLUGIN_BYTES:
        return f"ERROR: plugin over the {MAX_PLUGIN_BYTES:,} byte cap"
    if "manifest.json" not in files:
        return "ERROR: manifest.json missing"
    try:
        manifest = json.loads(files["manifest.json"].decode("utf-8"))
    except ValueError as exc:
        return f"ERROR: manifest.json is not valid JSON: {exc}"
    manifest, reason = validate_manifest(manifest)
    if manifest is None:
        return f"REFUSED: {reason}"
    name = manifest["name"]
    permissions = manifest["permissions"]
    # the permission prompt: exact target and content
    description = (
        f'Install plugin "{name}" v{manifest["version"]}?\n'
        f"  tools it may call: {permissions.get('tools') or '(none)'}\n"
        f"  network domains declared: {permissions.get('domains') or '(none; no network in v1)'}\n"
        f"  file scopes declared: {permissions.get('file_scopes') or '(none)'}\n"
        f"  entry script: {manifest.get('entry') or '(none)'}\n"
        f"  {len(files)} file(s), {total:,} bytes")
    approved = bool(confirm_fn(description)) if confirm_fn is not None \
        else _interactive_confirm(description)
    if not approved:
        return "BLOCKED: the user declined this plugin install."
    target = _plugins_dir() / name
    if target.exists():
        shutil.rmtree(target)  # explicit re-install, prompt already given
    target.mkdir(parents=True)
    recorded = dict(manifest)
    recorded["file_hashes"] = {rel: _sha256(data) for rel, data in sorted(files.items())}
    for rel, data in files.items():
        destination = target / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    (target / "manifest.json").write_text(
        json.dumps(recorded, indent=1, sort_keys=True), encoding="utf-8")
    _hud(f"plugins: installed {name} v{manifest['version']}")
    return (f"INSTALLED: {name} v{manifest['version']} ({len(files)} file(s))\n"
            f"Reach: tools={permissions.get('tools') or '(none)'}; "
            f"entry runs walled (no network in v1). Uninstall: jarvis plugin remove {name}")


def list_installed() -> str:
    installed = []
    for manifest_path in sorted(_plugins_dir().glob("*/manifest.json")):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            installed.append(f"{manifest.get('name')} v{manifest.get('version')} - "
                             f"tools: {manifest.get('permissions', {}).get('tools') or '(none)'}")
        except (ValueError, OSError):
            installed.append(f"{manifest_path.parent.name}: CORRUPT manifest")
    if not installed:
        return "No plugins installed."
    return "Installed plugins:\n" + "\n".join(installed)


def uninstall(name: str, confirm_fn=None) -> str:
    name = (name or "").strip()
    if not NAME_RE.fullmatch(name):
        return "ERROR: bad plugin name"
    target = _plugins_dir() / name
    if not target.exists():
        return f"ERROR: plugin {name!r} is not installed"
    description = f"Uninstall plugin {name!r} and delete its files? (deletes data)"
    approved = bool(confirm_fn(description)) if confirm_fn is not None \
        else _interactive_confirm(description)
    if not approved:
        return "BLOCKED: the user declined this uninstall."
    shutil.rmtree(target)
    return f"REMOVED: {name} (directory deleted, no residue)"


def install_from_files(manifest: dict, files: dict[str, bytes],
                       confirm_fn=None, publisher_verified: bool = True) -> str:
    """Install from already-verified files (marketplace path). The permission
    prompt still shows - verification never skips it. publisher_verified
    labels the prompt and result honestly (unsigned override = False)."""
    name = str(manifest.get("name", ""))
    permissions = manifest.get("permissions") or {}
    label = "publisher-verified" if publisher_verified \
        else "UNSIGNED - unverified contents"
    description = (
        f'Install plugin "{name}" v{manifest.get("version")} ({label})?\n'
        f"  tools it may call: {permissions.get('tools') or '(none)'}\n"
        f"  network domains declared: {permissions.get('domains') or '(none; no network in v1)'}\n"
        f"  file scopes declared: {permissions.get('file_scopes') or '(none)'}\n"
        f"  {len(files)} file(s)")
    approved = bool(confirm_fn(description)) if confirm_fn is not None \
        else _interactive_confirm(description)
    if not approved:
        return "BLOCKED: the user declined this plugin install."
    target = _plugins_dir() / name
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    recorded = dict(manifest)
    recorded["file_hashes"] = {rel: _sha256(data)
                               for rel, data in sorted(files.items())}
    for rel, data in files.items():
        destination = target / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    (target / "manifest.json").write_text(
        json.dumps(recorded, indent=1, sort_keys=True), encoding="utf-8")
    _hud(f"plugins: installed {name} v{manifest.get('version')}")
    return (f"INSTALLED: {name} v{manifest.get('version')} ({len(files)} file(s), "
            f"{label})")


def run_entry(name: str, registry=None, timeout: int = 20) -> str:
    """Run a plugin's entry script in the walled sandbox (its own files only,
    no network, no UMBRA tokens, timeout, kill-switch aware)."""
    name = (name or "").strip()
    target = _plugins_dir() / name
    manifest_path = target / "manifest.json"
    if not manifest_path.is_file():
        return f"ERROR: plugin {name!r} is not installed"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError:
        return "ERROR: corrupt manifest"
    entry = manifest.get("entry", "")
    if not entry:
        return "ERROR: this plugin declares no entry script"
    entry_path = target / entry
    if not entry_path.is_file():
        return f"ERROR: entry script missing: {entry}"
    from .dataanalyst import run_analysis, ALLOWED_IMPORTS  # the same walls

    code = entry_path.read_text(encoding="utf-8", errors="replace")[:20_000]
    if _should_stop():
        return "KILL SWITCH engaged - plugin run halted."
    # stage ONLY the plugin's own files into a temp dir: no UMBRA tokens,
    # no config, no other plugins
    import subprocess
    import tempfile
    import time as time_module

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for path in sorted(target.rglob("*")):
            if path.is_file():
                rel = path.relative_to(target)
                destination = tmp / rel
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)
        from .dataanalyst import _SANDBOX_BOOT, SANDBOX_HARD_DENY

        boot = (_SANDBOX_BOOT
                .replace("%ALLOWED_SET%", repr(sorted(ALLOWED_IMPORTS)))
                .replace("%DENY_SET%", repr(sorted(SANDBOX_HARD_DENY))))
        script = tmp / "__entry__.py"
        script.write_text(boot + "\n" + code, encoding="utf-8", newline="\n")
        started = time_module.monotonic()
        proc = subprocess.Popen(  # noqa: S603 - fixed interpreter, -I isolated
            [sys.executable, "-I", str(script)],
            cwd=str(tmp), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors="replace")
        killed = ""
        while proc.poll() is None:
            if _should_stop():
                proc.kill()
                killed = "KILL SWITCH engaged - plugin process killed."
                break
            if time_module.monotonic() - started > timeout:
                proc.kill()
                killed = f"ERROR: plugin run timed out after {timeout} s."
                break
            time_module.sleep(0.05)
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
        combined = ((out or "") + ("\n[stderr]\n" + err if err.strip() else "")).strip()
        combined = safety.truncate_output(combined, 8000)
        prefix = killed or (f"PLUGIN {name} exited {proc.returncode}:" if proc.returncode
                            else f"PLUGIN {name} OK (exit 0):")
        return f"{prefix}\n{combined or '(no output)'}"


def run_action(name: str, action_index: int, registry) -> str:
    """Execute one of the plugin's DECLARED actions through the chokepoint.
    Undeclared tools are refused; HIGH-CONSEQUENCE tools are refused for
    plugins outright; everything else passes access.authorize() with the
    plugin as the actor and the registry's confirm gate."""
    target = _plugins_dir() / (name or "").strip()
    manifest_path = target / "manifest.json"
    if not manifest_path.is_file():
        return f"ERROR: plugin {name!r} is not installed"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError:
        return "ERROR: corrupt manifest"
    actions = manifest.get("actions") or []
    if not isinstance(action_index, int) or not 0 <= action_index < len(actions):
        return f"ERROR: action index out of range (0..{len(actions) - 1})"
    action = actions[action_index]
    tool = action["tool"]
    if tool not in (manifest.get("permissions", {}).get("tools") or []):
        return (f"REFUSED: {tool!r} is not declared by {name} - a plugin can "
                f"never propose an undeclared tool.")
    if tool in ("write_file", "run_command", "code_apply", "build_publish",
                "kb_wipe", "memory_forget", "kb_remove", "screen_click",
                "screen_type", "browser_click", "browser_type"):
        return (f"REFUSED: {tool} is a HIGH-CONSEQUENCE tool - plugins never "
                f"run those, by policy and by the confirm gate.")
    try:
        from . import access

        # plugin actions are assist-class by definition (HIGH-CONSEQUENCE is
        # refused above); the explicit scope mirrors the planner's per-step
        # tier proposal and still requires a genuine assist grant
        ok, reason = access.authorize(f"plugin.{name}.{tool}",
                                      scope="assist", actor=f"plugin:{name}")
    except Exception as exc:
        return f"REFUSED: authorization error: {exc}"
    if not ok:
        return f"REFUSED: not authorized ({reason})"
    result = registry.dispatch(tool, json.dumps(action.get("args", {})))
    return f"PLUGIN ACTION {name}[{action_index}] {tool}: {result[:200]}"


def _interactive_confirm(description: str) -> bool:
    try:
        from rich.prompt import Confirm

        return Confirm.ask(f"[yellow]{description}[/]", default=False)
    except Exception:
        return False


def register_plugin_tools(registry) -> None:
    """Two brain-facing tools: run a declared action, list installed plugins.
    Install/uninstall are human CLI actions (they prompt)."""

    def plugin_run(name: str, action_index: int = 0) -> str:
        _hud(f"plugins: run {name}[{action_index}]")
        return run_action(name, int(action_index), registry)

    def plugin_list() -> str:
        return list_installed()

    registry.register(
        "plugin_run",
        "Run one DECLARED action of an installed plugin. Undeclared tools and "
        "HIGH-CONSEQUENCE tools are refused; the access chokepoint decides.",
        {"type": "object",
         "properties": {"name": {"type": "string"}, "action_index": {"type": "integer"}},
         "required": ["name"]},
        plugin_run,
    )
    registry.register(
        "plugin_list",
        "List installed plugins with their declared reach.",
        {"type": "object", "properties": {}},
        plugin_list,
    )

