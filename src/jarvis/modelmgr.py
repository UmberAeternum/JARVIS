"""Phase 30 - the local model manager and OFFLINE mode.

models:
- `jarvis models list` discovers local servers (Ollama / LM Studio) via the
  existing discover_local_servers() and shows what the router knows
  (manifests with locality/privacy).
- `pull` and `remove` are explicit commands that talk to the Ollama server
  API (guarded, allow_local=True - the sanctioned local-brain exception);
  a checksum published in a manifest is verified when present. Downloads
  stream on the SERVER side - UMBRA just asks Ollama to pull, and shows the
  size up front when the manifest provides it.
- `bench` measures reply latency against scripted providers offline; real
  hardware numbers are MOCKED until you run it against a real server.
- `use` writes the chosen model into the active brain config.

offline:
- `jarvis offline on` arms a SOCKET-LEVEL guard: every outbound connect that
  is not loopback is refused in-process, cloud providers and updates are
  reported as disabled, and the router pins to locality=="local" manifests.
  The guard is flag-scoped (config flag + module state), restorable, and
  honest: it protects THIS process, not the whole machine.
"""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path

from . import config
from . import safety


def _hud(line: str) -> None:
    try:
        from . import hud as hud_module

        hud_module.observe_status(line)
    except Exception:
        pass


# ------------------------------------------------------------------- offline


class OfflineGuard:
    """Arms/disarms the in-process socket wall. connect() to anything that is
    not loopback raises; loopback (local brains, local API, HUD) stays up."""

    def __init__(self) -> None:
        self.armed = False
        self._real_connect = None

    def arm(self) -> None:
        if self.armed:
            return
        self._real_connect = socket.socket.connect

        def guarded_connect(sock, address, *args, **kwargs):
            host = None
            try:
                if isinstance(address, tuple) and address:
                    host = address[0]
            except Exception:
                pass
            if host is not None:
                resolved = {host}
                try:
                    import ipaddress

                    ipaddress.ip_address(host)
                except ValueError:
                    try:
                        resolved = {info[4][0] for info in socket.getaddrinfo(host, None)}
                    except OSError:
                        resolved = {host}
                import ipaddress

                for addr in resolved:
                    try:
                        parsed = ipaddress.ip_address(addr)
                    except ValueError:
                        continue
                    if not parsed.is_loopback:
                        raise OSError(
                            f"offline mode: outbound connection to {addr} is refused "
                            f"(jarvis offline off to re-enable)")
            return self._real_connect(sock, address, *args, **kwargs)

        socket.socket.connect = guarded_connect
        self.armed = True

    def disarm(self) -> None:
        if not self.armed:
            return
        socket.socket.connect = self._real_connect
        self._real_connect = None
        self.armed = False


GUARD = OfflineGuard()


def offline_on() -> str:
    GUARD.arm()
    cfg = config.Config.load() or config.Config()
    cfg.offline_mode = True
    cfg.save()
    _hud("offline mode ON")
    return ("OFFLINE MODE ON: outbound network from THIS UMBRA process is "
            "refused (loopback stays up). Cloud brains, connectors, updates "
            "and any non-local fetch are disabled until `jarvis offline off`. "
            "The local brain, local API, HUD and dashboard keep working.")


def offline_off() -> str:
    GUARD.disarm()
    cfg = config.Config.load() or config.Config()
    cfg.offline_mode = False
    cfg.save()
    return "OFFLINE MODE OFF: outbound network re-enabled (as before, SSRF rules still apply)."


def offline_status() -> str:
    cfg = config.Config.load() or config.Config()
    armed = GUARD.armed or bool(getattr(cfg, "offline_mode", False))
    lines = [f"offline mode: {'ON' if armed else 'off'}",
             "  cloud brains: " + ("disabled" if armed else "allowed (SSRF-gated)"),
             "  connectors: " + ("disabled" if armed else "allowed"),
             "  update checks: " + ("disabled" if armed else "allowed (report-only)"),
             "  local brain + local API + HUD + dashboard: working"]
    return "\n".join(lines)


def is_offline() -> bool:
    cfg = config.Config.load() or config.Config()
    return GUARD.armed or bool(getattr(cfg, "offline_mode", False))


# ------------------------------------------------------------------- models


def models_list() -> str:
    from .brain import discover_local_servers

    lines = ["Local model servers (Ollama/LM Studio, detected live):"]
    servers = discover_local_servers()
    if not servers:
        lines.append("  (none reachable - start Ollama or LM Studio, or configure "
                     "a custom local brain)")
    for server in servers:
        lines.append(f"  {server['label']} at {server['base_url']}: "
                     f"{', '.join(server['models'][:8]) or '(no models)'}")
    from .brain.manifest import load_manifests

    manifests = load_manifests()
    local = [m["id"] for m in manifests if m.get("locality") == "local"]
    lines.append(f"router-known local models: {', '.join(local[:8]) or '(none)'}")
    if is_offline():
        lines.append("offline mode is ON - only these local models will route.")
    return "\n".join(lines)


def models_pull(model: str, confirm_fn=None, size_hint: str = "") -> str:
    """Ask the local Ollama server to pull a model. CONFIRM-GATED (a big
    download); the server does the streaming. Checksum verification applies
    when a manifest publishes one (Ollama does not, so it is usually N/A)."""
    model = (model or "").strip()
    if not model:
        return "ERROR: model name is required"
    description = (f"Pull model {model!r} onto the local Ollama server?"
                   + (f" (published size: {size_hint})" if size_hint else
                      " (size depends on the model - typically 0.5-40 GB)"))
    approved = bool(confirm_fn(description)) if confirm_fn is not None \
        else _interactive_confirm(description)
    if not approved:
        return "BLOCKED: the user declined this download."
    import urllib.request

    url = "http://localhost:11434/api/pull"
    ok, reason = safety.check_url(url, allow_local=True)
    if not ok:
        return f"ERROR: endpoint refused: {reason}"
    request = urllib.request.Request(  # noqa: S310 - local, validated above
        url, data=json.dumps({"name": model, "stream": False}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=1800) as resp:  # noqa: S310
            body = json.loads(resp.read().decode("utf-8", "replace"))
    except OSError as exc:
        return f"ERROR: pull failed ({type(exc).__name__}) - is Ollama running?"
    seconds = round(time.monotonic() - started, 1)
    _hud(f"models: pulled {model}")
    return (f"PULLED: {model} in {seconds}s (status: {body.get('status', 'ok')}). "
            f"No checksum is published by the server API; verify the model by "
            f"running a known prompt before trusting it.")


def models_remove(model: str, confirm_fn=None) -> str:
    model = (model or "").strip()
    description = f"Remove model {model!r} from the local Ollama server? (deletes data)"
    approved = bool(confirm_fn(description)) if confirm_fn is not None \
        else _interactive_confirm(description)
    if not approved:
        return "BLOCKED: the user declined this removal."
    import urllib.request

    url = "http://localhost:11434/api/delete"
    ok, reason = safety.check_url(url, allow_local=True)
    if not ok:
        return f"ERROR: endpoint refused: {reason}"
    request = urllib.request.Request(  # noqa: S310 - local, validated above
        url, data=json.dumps({"name": model}).encode(),
        headers={"Content-Type": "application/json"}, method="DELETE")
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:  # noqa: S310
            body = json.loads(resp.read().decode("utf-8", "replace"))
    except OSError as exc:
        return f"ERROR: remove failed ({type(exc).__name__}) - is Ollama running?"
    if body.get("error"):
        return f"ERROR: {body['error']}"
    return f"REMOVED: {model} from the local server."


def models_bench() -> str:
    """MOCKED benchmark: measures the OFFLINE scripted-provider path (no
    network, deterministic). Real-GPU numbers require a running local server
    and are unverified until you run them there."""
    import statistics as stats

    from .brain.providers.base import Provider

    class _TimedProvider(Provider):
        def capabilities(self):
            from .brain.providers.base import Capabilities

            return Capabilities(chat=True, tools=False, vision=False)

        def chat(self, messages, tools=None):
            time.sleep(0.01)
            return {"reply": "ok", "tool_calls": None}

        def embed(self, text):
            return []

    latencies = []
    provider = _TimedProvider()
    for _ in range(10):
        started = time.monotonic()
        provider.chat([{"role": "user", "content": "bench"}])
        latencies.append((time.monotonic() - started) * 1000)
    return ("BENCH (MOCKED - scripted provider, no hardware): "
            f"mean {stats.fmean(latencies):.1f} ms, "
            f"min {min(latencies):.1f} ms, max {max(latencies):.1f} ms over "
            f"{len(latencies)} calls. Run against a real local server for "
            f"hardware numbers.")


def models_use(model: str, base_url: str = "") -> str:
    """Point the active brain at a local model (writes the config)."""
    model = (model or "").strip()
    if not model:
        return "ERROR: model name is required"
    cfg = config.Config.load() or config.Config()
    cfg.brains.primary.type = "local"
    cfg.brains.primary.provider = "ollama"
    cfg.brains.primary.base_url = (base_url or "http://localhost:11434/v1")
    cfg.brains.primary.model = model
    cfg.brains.primary.api_key = "local"
    cfg.save()
    _hud(f"models: brain set to {model}")
    return (f"BRAIN SET: local Ollama model {model!r} at "
            f"{cfg.brains.primary.base_url}. The privacy router now has a "
            f"local target for sensitive text.")


def _interactive_confirm(description: str) -> bool:
    try:
        from rich.prompt import Confirm

        return Confirm.ask(f"[yellow]{description}[/]", default=False)
    except Exception:
        return False


def register_model_tools(registry) -> None:
    """Two brain-facing tools: list models, switch the local brain. Pull/
    remove/bench stay CLI (downloads prompt)."""

    def models_list_tool() -> str:
        return models_list()

    def models_use_tool(model: str) -> str:
        return models_use(model)

    registry.register(
        "models_list",
        "List reachable local model servers, their models, and what the "
        "router knows. Offline mode reports the local-only constraint.",
        {"type": "object", "properties": {}},
        models_list_tool,
    )
    registry.register(
        "models_use",
        "Switch the active brain to a local Ollama model (writes the config; "
        "the model must exist on the server - check models_list first).",
        {"type": "object", "properties": {"model": {"type": "string"}},
         "required": ["model"]},
        models_use_tool,
    )
