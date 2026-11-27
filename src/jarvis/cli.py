"""The jarvis command: first-run detection, then the chat loop.

Commands: /setup (re-run the wizard), /tools (list tools), /dryrun (toggle
simulation mode), /voice (toggle push-to-talk), /tts (toggle spoken replies),
/look [question] (one-shot screenshot + vision answer), /live (toggle live
screen sharing), /publish (guided GitHub publishing), /clear, /exit.
Subcommands: jarvis watch (ambient screen observation), jarvis wake
(hands-free voice mode).
Launch flags: --voice, --live, --dry-run.
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
from pathlib import Path

from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Confirm

import time as _time
from datetime import datetime

from . import __version__, brain, config, conversations, licensing, publish, tools
from .agent import Agent
from .wizard import run_wizard

PRODUCT_NAME = "UMBRA"
BANNER = (
    f"[bold cyan]{PRODUCT_NAME}[/] [dim]v{{version}} - {{tier}} tier - primary: {{provider}} ({{model}})"
    "{fallback_note}{voice_note}{vision_note}[/]"
)

try:  # optional imports for friendlier error mapping
    from openai import APIConnectionError, AuthenticationError
except ImportError:  # pragma: no cover
    APIConnectionError = AuthenticationError = ()


def _rebuild(cfg: config.Config, console: Console, registry: tools.ToolRegistry) -> tuple[Agent, dict]:
    status_box: dict = {"live": None}

    def on_status(status: str) -> None:
        console.print(f"  [dim]>> {status}[/]")

    def confirm_during_status(description: str) -> bool:
        # Pause the streaming view while asking the human a question.
        live = status_box.get("live")
        if live is not None:
            live.stop()
        try:
            return Confirm.ask(f"[yellow]{description}[/]", default=False)
        finally:
            if live is not None:
                live.start()

    from . import hud as hud_module

    chain = brain.make_brain_chain(cfg, on_status=on_status)
    agent = Agent(
        chain,
        registry,
        on_status=on_status,
        max_tool_iterations=cfg.max_tool_iterations,
        max_tokens_per_turn=cfg.max_tokens_per_turn,
        should_stop=hud_module.should_stop,
    )
    return agent, status_box


def _first_session_title() -> str:
    return "Session " + datetime.now().strftime("%Y-%m-%d %H:%M")


def _execute_turn(
    agent: Agent, status_box: dict, console: Console, user_text: str | list,
    session_id: int | None = None,
) -> str | None:
    """Run one conversational turn with live-streamed reply text.

    Returns the reply, or None when the turn was interrupted/failed (the
    error is already displayed). When session_id is set, every turn is
    logged to the local conversation store (the Second Mind).
    """
    streamed = {"text": ""}

    def on_delta(delta: str) -> None:
        streamed["text"] += delta
        if status_box.get("live") is not None:
            status_box["live"].update(Markdown(streamed["text"]))

    user_content = user_text if isinstance(user_text, str) else str(user_text)
    try:
        with Live(
            Markdown(""),
            console=console,
            refresh_per_second=10,
            vertical_overflow="visible",
        ) as live:
            status_box["live"] = live
            try:
                reply = agent.run_turn(user_text, on_text_delta=on_delta)
            finally:
                status_box["live"] = None
    except KeyboardInterrupt:
        console.print("[dim](interrupted)[/]")
        agent.messages.append({"role": "user", "content": "(interrupted by user)"})
    except AuthenticationError:
        console.print(
            "[red]The brain rejected the API key.[/] Run [bold]/setup[/] to configure a valid one."
        )
    except APIConnectionError:
        console.print(
            "[red]Cannot reach the brain.[/] For cloud: check your connection. "
            "For local: is Ollama running? ([bold]ollama serve[/])"
        )
    except Exception as exc:
        console.print(f"[red]Brain error:[/] {type(exc).__name__}: {exc}")
    else:
        if session_id is not None and isinstance(user_text, str):
            try:
                conversations.log_message(session_id, "user", user_text)
                conversations.log_message(session_id, "assistant", reply)
            except Exception:
                pass  # logging must never break the conversation
        return reply
    return None


def _chat_loop(
    cfg: config.Config, console: Console, dry_run: bool, voice_requested: bool,
    live_requested: bool,
) -> None:
    from . import vision
    from .voice import VoiceIO, stt_available  # lazy: the voice stack is optional

    registry = tools.default_registry(
        confirm=lambda description: Confirm.ask(f"[yellow]{description}[/]", default=False),
        workspace=Path.cwd(),
        dry_run=dry_run,
        allow_screen_control=cfg.vision.screen_control and licensing.is_pro(),
        allow_watchtower=licensing.is_pro(),
        allow_browser=cfg.browser.enabled,
    )
    agent, status_box = _rebuild(cfg, console, registry)

    voice: VoiceIO | None = None
    voice_active = False
    if voice_requested or cfg.voice.enabled:
        ok, reason = stt_available()
        if ok:
            voice = VoiceIO(
                stt_model=cfg.voice.stt_model,
                tts_enabled=cfg.voice.tts_enabled,
                mic_device=cfg.voice.mic_device,
                on_status=lambda status: console.print(f"  [dim]>> {status}[/]"),
            )
            voice_active = True
        else:
            console.print(f"[yellow]{reason}[/] - voice input disabled, text chat only")

    live_active = False
    if live_requested or cfg.vision.enabled:
        ok, reason = vision.available()
        if ok:
            live_active = True
            console.print(
                "[yellow]Live vision ON:[/] a screenshot of your screen travels with "
                "each turn. Privacy: frames are uploaded to your configured provider."
            )
        else:
            console.print(f"[yellow]{reason}[/] - live vision disabled")

    fallback_note = (
        f" - fallback: {cfg.brains.fallback.provider} ({cfg.brains.fallback.model})"
        if cfg.brains.fallback
        else ""
    )
    console.print(
        BANNER.format(
            version=__version__,
            tier=licensing.tier(),
            provider=cfg.brains.primary.provider,
            model=cfg.brains.primary.model,
            fallback_note=fallback_note,
            voice_note=" - voice ON" if voice_active else "",
            vision_note=" - LIVE VISION ON" if live_active else "",
        )
    )
    console.print(
        "[dim]Type a request, or /setup /tools /history /resume N /dryrun /voice /tts /look /live /publish /clear /exit[/]"
    )

    # Mark XV - the Second Mind: every turn of this session is logged locally
    session_id = conversations.start_session(_first_session_title())

    while True:
        prompt = "[bold cyan]you [Enter=speak | type]>[/] " if voice_active else "[bold cyan]you>[/] "
        try:
            user_text = console.input(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Session ended.[/]")
            return
        if not user_text and voice_active and voice is not None:
            try:
                user_text = voice.listen() or ""
            except KeyboardInterrupt:
                console.print("[dim](listening cancelled)[/]")
                continue
            if not user_text:
                console.print(f"[yellow]{voice.last_error or 'nothing heard'}[/]")
                continue
            console.print(f"  [dim]heard: {user_text}[/]")
        if not user_text:
            continue
        if user_text in ("/exit", "/quit"):
            console.print("[dim]Standing down, Sir.[/]")
            return
        if user_text == "/setup":
            cfg = run_wizard(console)
            agent, status_box = _rebuild(cfg, console, registry)
            continue
        if user_text == "/tools":
            for name in registry.descriptions():
                console.print(f"  - {name}")
            continue
        if user_text == "/history":
            sessions = conversations.list_sessions()
            if not sessions:
                console.print("[dim]No sessions recorded yet.[/]")
            for session in sessions:
                console.print(
                    f"  #{session['id']} [{session['started_at']}] "
                    f"{session['title']} ({session['turns']} turns)"
                )
            console.print("[dim]/resume <id> to load a session back into context.[/]")
            continue
        if user_text.startswith("/resume"):
            parts = user_text.split(" ", 1)
            target = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
            if target is None:
                console.print("[yellow]usage: /resume <session id>[/]")
                continue
            recorded = conversations.session_messages(target)
            if not recorded:
                console.print(f"[yellow]session #{target} has no messages.[/]")
                continue
            agent.reset()
            for entry in recorded:
                role = entry["role"]
                if role not in ("user", "assistant"):
                    continue
                agent.messages.append({"role": role, "content": entry["content"]})
            console.print(
                f"[green]Resumed session #{target} - {len(recorded)} messages back in context, Sir.[/]"
            )
            continue
        if user_text == "/dryrun":
            registry.set_dry_run(not registry.is_dry_run())
            state = "ON - tools simulate, nothing executes" if registry.is_dry_run() else "OFF"
            console.print(f"[yellow]Dry-run mode:[/] {state}")
            continue
        if user_text == "/voice":
            if voice is None:
                ok, reason = stt_available()
                if not ok:
                    console.print(f"[yellow]{reason}[/]")
                    continue
                voice = VoiceIO(
                    stt_model=cfg.voice.stt_model,
                    tts_enabled=cfg.voice.tts_enabled,
                    mic_device=cfg.voice.mic_device,
                    on_status=lambda status: console.print(f"  [dim]>> {status}[/]"),
                )
            voice_active = not voice_active
            if voice_active:
                console.print(
                    "[yellow]Voice ON:[/] press Enter on an empty line to speak "
                    "(or keep typing). /voice again to disable."
                )
            else:
                console.print("[yellow]Voice OFF[/] - text only.")
            continue
        if user_text == "/tts":
            cfg.voice.tts_enabled = not cfg.voice.tts_enabled
            if voice is not None:
                voice.tts_enabled = cfg.voice.tts_enabled
            state = "ON - replies are spoken" if cfg.voice.tts_enabled else "OFF"
            console.print(f"[yellow]Spoken replies:[/] {state}")
            continue
        if user_text == "/look" or user_text.startswith("/look "):
            ok, reason = vision.available()
            if not ok:
                console.print(f"[yellow]{reason}[/]")
                continue
            remainder = user_text[5:].strip()
            monitor = cfg.vision.monitor
            # optional monitor prefix: "/look 2 what's on the second screen"
            if remainder[:2].isdigit() or (remainder[:1].isdigit()):
                parts = remainder.split(" ", 1)
                if parts[0].isdigit() and len(parts) > 1 and parts[0] != "0":
                    monitor = int(parts[0]) - 1
                    remainder = parts[1]
            question = remainder or "Describe what is on my screen, concisely."
            try:
                image = vision.capture(
                    monitor=monitor, max_width=cfg.vision.max_width
                )
            except Exception as exc:
                console.print(f"[red]{exc}[/]")
                continue
            user_text = vision.build_vision_message(
                question + "\n[A screenshot of the user's screen is attached.]", image
            )
        elif user_text == "/live":
            ok, reason = vision.available()
            if not ok:
                console.print(f"[yellow]{reason}[/]")
                continue
            if licensing.tier() != "pro":
                console.print(
                    "[yellow]Live vision is a PRO feature.[/] "
                    "[bold]jarvis license activate <key>[/]"
                )
                continue
            live_active = not live_active
            cfg.vision.enabled = live_active
            if live_active:
                console.print(
                    "[yellow]Live vision ON:[/] JARVIS sees your screen with every "
                    "turn. Privacy: frames are uploaded to your configured provider. "
                    "/live again to disable."
                )
            else:
                console.print("[yellow]Live vision OFF.[/]")
            continue
        if user_text == "/publish":
            publish.run(console, Path.cwd())
            continue
        if user_text == "/clear":
            agent.reset()
            console.print("[dim]Conversation cleared.[/]")
            continue
        if live_active and isinstance(user_text, str):
            try:
                image = vision.capture(
                    monitor=cfg.vision.monitor, max_width=cfg.vision.max_width
                )
                user_text = vision.build_vision_message(
                    user_text + "\n[A fresh screenshot of the user's screen is attached.]", image
                )
            except Exception as exc:
                console.print(f"[dim](live capture failed: {exc} - sending text only)[/]")
        reply = _execute_turn(agent, status_box, console, user_text, session_id=session_id)
        if reply is None:
            continue
        console.print(Panel(Markdown(reply), title="J.A.R.V.I.S.", border_style="cyan"))
        if voice_active and voice is not None and cfg.voice.tts_enabled:
            try:
                from .voice_stream import speak_reply

                speak_reply(cfg, reply)
            except Exception as exc:
                console.print(f"[dim](speech failed: {exc})[/]")


def _wake_session(cfg: config.Config, console: Console, stream: bool = False) -> None:
    """Hands-free loop: say 'Jarvis', speak a command, get a spoken answer.

    stream=True (phase 12, `jarvis wake --stream`): the command capture runs
    over the streaming provider layer - live HUD captions from partials,
    kill-switch aware. Needs the Vosk backend (streaming partials).
    """
    from . import hud as hud_module
    from .voice import VoiceIO

    registry = tools.default_registry(
        confirm=lambda description: Confirm.ask(f"[yellow]{description}[/]", default=False),
        workspace=Path.cwd(),
        allow_screen_control=cfg.vision.screen_control,
        allow_browser=cfg.browser.enabled,
    )
    agent, status_box = _rebuild(cfg, console, registry)
    voice = VoiceIO(
        stt_model=cfg.voice.stt_model,
        tts_enabled=cfg.voice.tts_enabled,
        mic_device=cfg.voice.mic_device,
        on_status=lambda status: console.print(f"  [dim]>> {status}[/]"),
    )
    console.print(
        "[cyan]Hands-free mode.[/] Say [bold]'" + cfg.voice.wake_phrase + "'[/], "
        "then your command after the cue. Ctrl+C to stop."
    )
    console.print(
        "[dim]Privacy: wake-word detection and transcription run locally (Vosk); "
        "only the command text reaches your provider.[/]"
    )
    while True:
        try:
            if stream:
                command = _wake_stream_command(cfg, console, hud_module)
            else:
                command = voice.listen_wake(phrase=cfg.voice.wake_phrase)
        except KeyboardInterrupt:
            console.print("\n[dim]Standing down, Sir.[/]")
            return
        if not command:
            console.print(f"[yellow]{voice.last_error or 'nothing heard'}[/]")
            continue
        console.print(f"  [dim]heard: {command}[/]")
        reply = _execute_turn(agent, status_box, console, command)
        if reply is not None:
            console.print(Panel(Markdown(reply), title="J.A.R.V.I.S.", border_style="cyan"))
            try:
                from .voice_stream import speak_reply

                speak_reply(cfg, reply, barge_in=True)
            except Exception as exc:
                console.print(f"[dim](speech failed: {exc})[/]")


def _wake_stream_command(cfg: config.Config, console: Console, hud_module) -> str:
    """One wake-cycle over the streaming provider (phase 12). Hardware capture
    only - unit tests cover the pure loop (voice_stream.wake_stream_loop)."""
    import numpy as np
    import sounddevice as sd

    from . import voice_stream

    provider, reason = voice_stream.make_stt_stream(
        cfg, on_status=lambda status: console.print(f"  [dim]>> {status}[/]")
    )
    if provider is None:
        raise RuntimeError(reason)
    from .voice import SAMPLE_RATE

    def chunks():
        with sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="int16",
            blocksize=4000, device=cfg.voice.mic_device,
        ):
            while True:
                frames, _overflow = sd.read(4000)
                yield np.squeeze(frames).tobytes()

    command = voice_stream.wake_stream_loop(
        provider,
        chunks(),
        cfg.voice.wake_phrase,
        on_partial=lambda partial: hud_module.HUD.set_caption(partial),
        on_status=lambda status: console.print(f"  [dim]>> {status}[/]"),
        should_stop=hud_module.should_stop,
    )
    if not command:
        voice_last_error = getattr(provider, "last_error", "") or "nothing heard"
        console.print(f"[yellow]{voice_last_error}[/]")
    return command or None


def _license_command(console: Console, args: list[str]) -> int:
    """jarvis license activate <key> | jarvis license status"""
    sub = args[0] if args else ""
    if sub == "status":
        tier = licensing.tier()
        key = licensing.stored_key()
        payload, _reason = licensing.validate_license(key) if key else (None, None)
        licensed_to = payload.get("name") if payload else "(no valid license)"
        console.print(
            Panel(
                f"tier: [bold]{tier}[/]\nlicensed to: {licensed_to}",
                title="LICENSE",
                border_style="cyan",
            )
        )
        if tier != "pro":
            console.print("[dim]PRO features (screen control, bridge, portal, "
                          "watchtower, live vision) need a PRO license.[/]")
        return 0
    if sub == "activate":
        key = " ".join(args[1:]).strip()
        if not key:
            console.print("[red]usage: jarvis license activate <key>[/]")
            return 1
        ok, message = licensing.install_license(key)
        if ok:
            console.print(f"[green]{message}[/]")
            return 0
        console.print(f"[red]{message}[/]")
        return 1
    console.print("usage: jarvis license activate <key> | jarvis license status")
    return 1


def _startup_update_check(cfg: config.Config, console: Console) -> None:
    """Mark XVII: one quiet background update check. Prints only when a newer
    release exists; failures go to the local log (Mark XVIII) without noise."""
    from .updates import check_for_update

    result = check_for_update(__version__, cfg.updates.manifest_url)
    if result.get("update_available"):
        console.print(
            f"[dim]Update available: [bold]{result['latest']}[/] - {result.get('url', '')} "
            "([bold]jarvis update check[/] for details)[/]"
        )
    elif "failed" in str(result.get("reason", "")):
        try:
            from .diagnostics import log_line

            log_line("update", result["reason"])
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    """Entry point with the Mark XVIII opt-in crash-report hook. With
    diagnostics.crash_reports disabled, behavior is exactly as before."""
    try:
        return _dispatch(argv)
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:
        from .diagnostics import maybe_report_crash

        return maybe_report_crash(exc)


def _dispatch(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    console = Console()
    if "--version" in argv or "-V" in argv:
        console.print(f"JARVIS {__version__}")
        return 0
    if "--help" in argv or "-h" in argv:
        console.print(
            "Usage: jarvis [--voice] [--live] [--dry-run] [--version]\n"
            "       jarvis watch [--interval N] [--monitor N] [--max-iterations N]\n"
            "       jarvis wake\n"
            "       jarvis health\n"
            "       jarvis sentinel\n"
            "       jarvis face\n"
            "       jarvis portal\n"
            "  --voice     start with push-to-talk voice input (Mark II)\n"
            "  --live      start with live screen sharing (Mark III)\n"
            "  --dry-run   start in simulation mode (tools plan, never execute)\n"
            "  watch       ambient screen observation loop\n"
            "  wake        hands-free voice mode: say 'Jarvis' + command\n"
            "  health      the Oracle: HR/HRV screening report\n"
            "  sentinel    the Sentinel: reminders + morning briefing daemon\n"
            "  memory      list | search | forget | undo | export | wipe - second brain\n"
            "  face        the Avatar: local web face + chat (Mark VI)\n"
            "  portal      the Portal: WebXR room for headsets (Mark VII)\n"
            "  serve       the Bridge: full agent over the LAN (PRO) · serve --api: local API\n"
            "  overlay     always-on-top companion beside your other apps\n"
            "  plugin      scaffold <vscode|browser> --out <dir> - app-injection starters\n"
            "  inject      scan | install | bundle - put UMBRA on another device\n"
            "  doctor      check Python, config, brain, license, ledger - with fixes\n"
            "  brain       status | route --explain \"<prompt>\" | budget - the model router\n"
            "  plan        \"<goal>\" [--dry-run] - plan a goal into gated steps\n"
            "  eval        run [--live] [--category X] | compare - the eval baseline\n"
            "  personality show | set - honorific, verbosity, humor, proactivity\n"
            "  access      grant --full | grant --tiers observe,assist,act,install | status | verify | log | revoke --all (EDITH protocol)\n"
            "  voice       show | set <default|jarvis> - TTS voice profile\n"
            "  hud         show | theme <minimal|hud|scanline> | serve | token rotate - the Orb HUD\n"
            "  gestures    status | vendor | enable | disable | calibrate <mult> - hand control (opt-in)\n"
            "  browser     status | enable | disable - web pages + app control (opt-in)\n"
            "  code        explain|review|test|docs <path> | commitmsg | scan | ci | patches | apply - repo assistant\n"
            "  build       plan|scaffold|lint|export|publish|preview - site/app builder (original templates)\n"
            "  kb          add|search|ask|list|remove|wipe - knowledge base over your files\n"
            "  data        load|profile|chart|report|export|run - the data analyst\n"
            "  automations add|list|remove|run|serve - rule builder (HIGH-CONSEQUENCE skip+log)\n"
            "  connectors  status|connect|revoke - official-API integrations (minimum scopes)\n"
            "  biz         client|create|docs|export|send|task - invoices, quotes, clients, tasks\n"
            "  study       notes|flashcards|quiz|review|list|forget - flashcards with SM-2 scheduling\n"
            "  models      list|pull|remove|bench|use - local model manager (Ollama/LM Studio)\n"
            "  offline     on|off|status - the socket-level offline wall (loopback stays up)\n"
            "  workspace   list|use|create|grant|delete|share|import - workspaces and roles\n"
            "  security    status|review|selftest - the security center\n"
            "  pair        start - pair this phone (single-use code, revocable device tokens)\n"
            "  stop        the kill switch: halt all running actions (stop --clear to rearm)\n"
            "  intro       the 10-second boot sequence (--no-audio to skip speech)\n"
            "  api         token rotate | token show | token issue --scopes health,tools,chat [--days N] - local API credentials\n"
            "  plugin      list | install <folder|zip> | remove <name> | run <name> - the plugin SDK\n"
            "  usage       [--days N] - the usage/cost dashboard data\n"
            "  backup      create --out <file> [--passphrase p] | restore <file> - all UMBRA data\n"
            "  dashboard   the Mission Control: local web dashboard\n"
            "  setup       run the onboarding wizard (setup --yes for CI)\n"
            "  settings    show | set <key>=<value> | reset [--yes]\n"
            "  update      check - look for a newer signed release\n"
            "  diagnostics bundle [--include-conversations] - redacted support bundle\n"
            "  profile     list | create <name> | use <name> | delete <name>\n"
            "  export      [--profile name] [--out file] [--include-secrets]\n"
            "  import      <file.json> - restore an export into the active profile\n"
            "  license     activate <key> | status - PRO licensing"
        )
        return 0
    if argv and argv[0] == "watch":
        from .watch import run_watch

        return run_watch(argv[1:])
    if argv and argv[0] == "wake":
        cfg = config.Config.load()
        if cfg is None:
            cfg = run_wizard(console)
        _wake_session(cfg, console, stream="--stream" in argv[1:])
        return 0
    if argv and argv[0] == "health":
        from . import health

        console.print(Panel(health.risk_assessment(), title="THE ORACLE", border_style="cyan"))
        return 0
    if argv and argv[0] == "license":
        return _license_command(console, argv[1:])
    if argv and argv[0] == "sentinel":
        from .sentinel import run_sentinel

        rest = argv[1:]
        briefing = "08:00"
        evening = None
        if "--briefing" in rest:
            index = rest.index("--briefing")
            if index + 1 < len(rest):
                briefing = rest[index + 1]
        if "--evening" in rest:
            index = rest.index("--evening")
            if index + 1 < len(rest):
                evening = rest[index + 1]
        return run_sentinel(console, briefing_time=briefing, evening_time=evening)
    if argv and argv[0] == "face":
        from .avatar import run_avatar

        if config.Config.load() is None:
            console.print(
                "[yellow]No brain configured yet.[/] Run [bold]python -m jarvis[/] "
                "once and complete the wizard - the avatar speaks through that brain."
            )
            return 1
        return run_avatar(console)
    if argv and argv[0] == "portal":
        from .portal import run_portal

        if config.Config.load() is None:
            console.print(
                "[yellow]No brain configured yet.[/] Run [bold]python -m jarvis[/] "
                "once and complete the wizard - the portal speaks through that brain."
            )
            return 1
        if licensing.tier() != "pro":
            console.print(
                "[yellow]The Portal is a PRO feature.[/] Install a PRO license "
                "with [bold]jarvis license activate <key>[/]."
            )
            return 1
        return run_portal(console)
    if argv and argv[0] == "doctor":
        from .doctor import run_doctor

        return run_doctor(console)
    if argv and argv[0] == "brain":
        from .brain.manifest import load_manifests, manifests_dir
        from .brain.router import (RouterConfig, classify, is_sensitive, route,
                                   spent_today)

        sub = argv[1] if len(argv) > 1 else "status"
        cfg = config.Config.load() or config.Config()
        router_cfg = cfg.router
        manifests, manifest_errors = load_manifests(manifests_dir())
        if sub == "status":
            console.print(f"manifests loaded: {len(manifests)}"
                          + (f" ({len(manifest_errors)} invalid skipped)" if manifest_errors else ""))
            for error in manifest_errors:
                console.print(f"  [red]{error}[/]")
            for manifest in manifests:
                console.print(
                    f"  {manifest['id']}  [{manifest['locality']}] "
                    f"tools={manifest['tools']} vision={manifest['vision']} "
                    f"ctx={manifest['context_tokens']} "
                    f"privacy={manifest['privacy_class']}"
                )
            console.print(
                f"router: cloud opted-in={router_cfg.cloud_providers or '(none)'} · "
                f"max/request={router_cfg.max_cost_per_request} · "
                f"daily budget={router_cfg.daily_budget}"
            )
            return 0
        if sub == "route":
            marker = "--explain"
            if marker not in argv[2:]:
                console.print("usage: jarvis brain route --explain \"<prompt>\"")
                return 1
            index = argv[2:].index(marker)
            prompt_text = " ".join(argv[3:][index:]) if index + 1 < len(argv[2:]) else ""
            prompt_text = " ".join(argv[2:][index + 1:])
            manifest, why = route({"text": prompt_text}, manifests, router_cfg,
                                  config.config_dir() / "route-log.jsonl")
            console.print(f"sensitivity: {'PRIVATE DATA' if is_sensitive(prompt_text) else 'clean'}")
            console.print(f"classification: {classify(prompt_text)}")
            if manifest is None:
                console.print(f"[yellow]route: {why}[/]")
                return 1
            console.print(f"[green]route: {manifest['id']}[/] - {why}")
            return 0
        if sub == "budget":
            rest = argv[2:]
            if "--set" in rest:
                index = rest.index("--set")
                setting = rest[index + 1] if index + 1 < len(rest) else ""
                raw_value = rest[index + 2] if index + 2 < len(rest) else ""
                fields = {"max-cost": "max_cost_per_request",
                          "daily-budget": "daily_budget"}
                if setting not in fields or not raw_value:
                    console.print(
                        "usage: jarvis brain budget --set max-cost <amount> "
                        "| --set daily-budget <amount>")
                    return 1
                try:
                    value = float(raw_value)
                except ValueError:
                    console.print("[red]the budget value must be a number[/]")
                    return 1
                if value < 0:
                    console.print("[red]the budget value must not be negative[/]")
                    return 1
                setattr(cfg.router, fields[setting], value)
                cfg.save()
                console.print(f"[green]{fields[setting]} set to {value:g}[/]")
            route_log = config.config_dir() / "route-log.jsonl"
            spent = spent_today(route_log)
            remaining = cfg.router.daily_budget - spent
            console.print(
                f"max cost per request: {cfg.router.max_cost_per_request:g}\n"
                f"daily budget: {cfg.router.daily_budget:g}\n"
                f"spent today: {spent:.4f}\n"
                f"remaining today: {remaining:.4f}"
                + ("  [red](over budget)[/]" if remaining < 0 else ""))
            return 0
        console.print("usage: jarvis brain status | route --explain \"<prompt>\" | budget")
        return 1
    if argv and argv[0] == "eval":
        from .evals import compare_results, load_scenarios, run_scenarios

        def _eval_scenarios_dir() -> Path | None:
            candidate = Path(__file__).resolve().parents[2] / "tests" / "evals" / "scenarios"
            return candidate if candidate.is_dir() else None

        sub = argv[1] if len(argv) > 1 else "run"
        if sub == "run":
            rest = argv[2:]
            category = None
            if "--category" in rest:
                index = rest.index("--category")
                if index + 1 < len(rest):
                    category = rest[index + 1]
            scenarios_dir = _eval_scenarios_dir()
            if scenarios_dir is None:
                console.print(
                    "[red]Scenario directory not found.[/] Eval scenarios ship in the "
                    "repository checkout (tests/evals/scenarios)."
                )
                return 1
            scenarios = load_scenarios(scenarios_dir, category)
            if not scenarios:
                console.print(f"[red]no scenarios found for category {category!r}[/]")
                return 1
            if "--live" in rest:
                console.print(
                    "[yellow]LIVE mode:[/] the configured provider answers each "
                    "scenario; replies are recorded but NOT scored (model judgment "
                    "needs human review)."
                )
                from .brain import make_brain_chain

                cfg_live = config.Config.load()
                if cfg_live is None:
                    console.print("[red]No brain configured.[/]")
                    return 1
                chain = make_brain_chain(cfg_live)
                for scenario in scenarios:
                    console.print(f"  [bold]{scenario['id']}[/] {scenario.get('title', '')}")
                    try:
                        response = chain.create_chat(
                            messages=[{"role": "user",
                                       "content": str(scenario.get("input", ""))}]
                        )
                        reply_text = (response.choices[0].message.content or "")[:200]
                        console.print(f"    reply: {reply_text}")
                    except Exception as exc:
                        console.print(f"    [red]ERROR: {type(exc).__name__}: {exc}[/]")
                console.print("[dim]live run complete - replies recorded, not scored[/]")
                return 0
            with tempfile.TemporaryDirectory() as tmp_eval:
                results = run_scenarios(scenarios, Path(tmp_eval))
            for entry in results["results"]:
                mark = ("PASS" if entry["passed"]
                        else "KNOWN-FAIL" if entry["known_failure"] else "FAIL")
                detail = f" - {'; '.join(entry['failures'])}" if entry["failures"] else ""
                console.print(f"  [{mark}] {entry['id']} ({entry['category']}){detail}")
            console.print(
                f"{results['passed']}/{results['total']} passed · "
                f"{results['known_failures']} known failures · {results['failed']} failed"
            )
            return 1 if results["failed"] else 0
        if sub == "compare":
            rest = argv[2:]
            result_files = [item for item in rest if not item.startswith("--")]
            if len(result_files) < 2:
                console.print("usage: jarvis eval compare <baseline.json> <new.json>")
                return 1
            try:
                baseline_doc = json.loads(Path(result_files[0]).read_text(encoding="utf-8"))
                current_doc = json.loads(Path(result_files[1]).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                console.print(f"[red]could not read results: {exc}[/]")
                return 1
            report = compare_results(baseline_doc, current_doc)
            if report["regressions"]:
                console.print(f"[red]REGRESSIONS:[/] {', '.join(report['regressions'])}")
                return 1
            console.print(
                "[green]No regressions.[/] recovered: "
                f"{report['recovered'] or '(none)'} · still failing: "
                f"{report['still_failing'] or '(none)'}"
            )
            return 0
        console.print("usage: jarvis eval run [--live] [--category X] | "
                      "compare <baseline> <new>")
        return 1
    if argv and argv[0] == "plan":
        from .planner import execute_plan, plan_goal
        from .brain.manifest import load_manifests, manifests_dir

        rest = argv[1:]
        dry = "--dry-run" in rest
        goal = " ".join(part for part in rest if not part.startswith("--")).strip()
        if not goal:
            console.print('usage: jarvis plan "<goal>" [--dry-run]')
            return 1
        cfg = config.Config.load()
        if cfg is None:
            console.print(
                "[yellow]No brain configured yet.[/] Run [bold]python -m jarvis[/] "
                "once and complete the wizard - the planner speaks through that brain."
            )
            return 1
        chain = brain.make_brain_chain(cfg)
        manifests, _manifest_errors = load_manifests(manifests_dir())
        try:
            steps = plan_goal(goal, chain, manifests, cfg.router)
        except Exception as exc:
            console.print(f"[red]planning failed: {type(exc).__name__}: {exc}[/]")
            return 1
        console.print(f"[bold cyan]PLAN[/] for: {goal}")
        for index, step in enumerate(steps, 1):
            console.print(f"  {index}. [dim]{step.get('requires', '?')}[/] {step.get('step', '')}")
        if dry:
            console.print("[dim]dry-run: plan shown, nothing executed.[/]")
            return 0
        from rich.prompt import Confirm

        from . import access

        def confirm_step(description: str) -> bool:
            return Confirm.ask(description, default=False)

        results = execute_plan(steps, access.authorize, confirm_step, console)
        executed = sum(1 for r in results if r["status"] == "executed")
        denied = sum(1 for r in results if r["status"] == "denied")
        declined = sum(1 for r in results if r["status"] == "declined")
        console.print(
            f"[bold]Plan complete:[/] {executed} executed · {denied} denied · "
            f"{declined} declined (every step in the ledger)."
        )
        return 0
    if argv and argv[0] == "serve":
        if "--api" in argv[1:]:
            # Mark XXVI: the embeddable local API - loopback + token, the same
            # trust envelope as the dashboard (LITE); the LAN Bridge stays PRO.
            from .api import run_api

            if config.Config.load() is None:
                console.print(
                    "[yellow]No brain configured yet.[/] Run [bold]python -m jarvis[/] "
                    "once and complete the wizard - the API speaks through that brain."
                )
                return 1
            return run_api(console)
        from .serve import run_bridge

        if config.Config.load() is None:
            console.print(
                "[yellow]No brain configured yet.[/] Run [bold]python -m jarvis[/] "
                "once and complete the wizard - the bridge exposes that brain."
            )
            return 1
        if licensing.tier() != "pro":
            console.print(
                "[yellow]The Bridge is a PRO feature.[/] Install a PRO license "
                "with [bold]jarvis license activate <key>[/]."
            )
            return 1
        return run_bridge(console)
    if argv and argv[0] == "api":
        from .api import load_token, token_path

        sub = argv[1] if len(argv) > 1 else ""
        arg2 = argv[2] if len(argv) > 2 else ""
        if sub == "token" and arg2 == "rotate":
            from .api import rotate_token

            console.print("[green]API token rotated.[/] Shown once - store it in your client:")
            console.print(rotate_token())
            return 0
        if sub == "token" and arg2 == "show":
            from .config import mask_key

            console.print(f"token: {mask_key(load_token())}\nfile: {token_path()}")
            return 0
        if sub == "token" and arg2 == "issue":
            # Phase 26 - scoped, expiring /v1 tokens; raw shown once, stored hashed
            from . import apiv1

            scopes_raw = ""
            days = 7
            name = ""
            rest = argv[3:]
            if "--scopes" in rest:
                idx = rest.index("--scopes")
                scopes_raw = rest[idx + 1] if idx + 1 < len(rest) else ""
            if "--days" in rest:
                idx = rest.index("--days")
                try:
                    days = int(rest[idx + 1])
                except (IndexError, ValueError):
                    console.print("[red]--days needs a number[/]")
                    return 1
            if "--name" in rest:
                idx = rest.index("--name")
                name = rest[idx + 1] if idx + 1 < len(rest) else ""
            token, reason = apiv1.issue_token(
                [s for s in scopes_raw.split(",") if s], days=days, name=name)
            if token is None:
                console.print(f"[red]{reason}[/]")
                return 1
            console.print("[green]Scoped token issued.[/] Shown once - store it in your client:")
            console.print(token)
            for entry in apiv1.list_tokens():
                if entry["name"] == (name or "issued"):
                    console.print(f"scopes: {', '.join(entry['scopes'])} · "
                                  f"expires in {entry['expires_in_h']} h")
            return 0
        console.print("usage: jarvis api token rotate | token show | token issue --scopes ...")
        return 1
    if argv and argv[0] == "memory":
        from .memory import (
            count_notes,
            export_notes,
            forget_and_stash,
            recent_notes,
            search_notes,
            undo_forget,
            wipe_notes,
        )

        sub = argv[1] if len(argv) > 1 else "list"
        if sub == "list":
            notes = recent_notes(50)
            if not notes:
                console.print("[dim]Memory is empty.[/]")
                return 0
            for note in notes:
                console.print(f"  #{note['id']} [{note['created_at']}] {note['content']}")
            console.print(f"[dim]{count_notes()} note(s) total.[/]")
            return 0
        if sub == "search":
            query = " ".join(argv[2:]).strip()
            if not query:
                console.print("usage: jarvis memory search <query>")
                return 1
            results = search_notes(query, 20)
            if not results:
                console.print("[dim]No matching memories.[/]")
                return 0
            for note in results:
                console.print(f"  #{note['id']} [{note['created_at']}] {note['content']}")
            return 0
        if sub == "forget":
            if len(argv) < 3 or not argv[2].isdigit():
                console.print("usage: jarvis memory forget <id>")
                return 1
            note_id = int(argv[2])
            from rich.prompt import Confirm

            if not Confirm.ask(f"[yellow]Permanently delete memory #{note_id}?[/]", default=False):
                console.print("[dim]Aborted.[/]")
                return 1
            stashed = forget_and_stash(note_id)
            if stashed is None:
                console.print(f"[red]No memory with id {note_id}.[/]")
                return 1
            console.print(f"[green]Deleted memory #{note_id}.[/] Undo: jarvis memory undo")
            return 0
        if sub == "undo":
            stashed = undo_forget()
            if stashed is None:
                console.print("[yellow]Nothing to undo.[/]")
                return 1
            console.print(f"[green]Restored:[/] #{stashed['note_id']} {stashed['content']}")
            return 0
        if sub == "export":
            out = Path(argv[2] if len(argv) > 2 else "umbra-memory-export.json")
            count = export_notes(out)
            console.print(f"[green]Exported {count} note(s) to {out}[/]")
            return 0
        if sub == "wipe":
            if "--yes" not in argv[2:]:
                if not Confirm.ask("[yellow]Permanently delete ALL memories?[/]", default=False):
                    console.print("[dim]Aborted.[/]")
                    return 1
            count = wipe_notes()
            console.print(f"[green]Wiped {count} note(s).[/]")
            return 0
        console.print("usage: jarvis memory list | search <q> | forget <id> | undo | export [file] | wipe [--yes]")
        return 1
    if argv and argv[0] == "overlay":
        from .overlay import run_overlay

        rest = argv[1:]
        attach = None
        if "--attach" in rest:
            index = rest.index("--attach")
            if index + 1 < len(rest):
                attach = rest[index + 1]
        return run_overlay(
            console,
            attach_name=attach,
            no_ui="--no-ui" in rest,
            clickthrough="--clickthrough" in rest,
        )
    if argv and argv[0] == "plugin":
        from .plugins import scaffold_browser, scaffold_vscode

        rest = argv[1:]
        sub = rest[0] if rest else ""
        if sub in ("list", "install", "remove", "run"):
            # Phase 26 - the plugin SDK. Local-only install with a permission
            # prompt; no silent auto-update; undeclared reach is impossible.
            from . import pluginsdk

            args = rest[1:]
            if sub == "list":
                console.print(pluginsdk.list_installed())
                return 0
            if sub == "install" and args:
                console.print(pluginsdk.install(args[0]))
                return 0
            if sub == "remove" and args:
                console.print(pluginsdk.uninstall(args[0]))
                return 0
            if sub == "run" and args:
                console.print(pluginsdk.run_entry(
                    args[0], registry=tools.default_registry(confirm=lambda d: False)))
                return 0
            console.print("usage: jarvis plugin list | install <folder|zip> | remove <name> | run <name>")
            return 1
        if sub != "scaffold" or len(rest) < 3:
            console.print("usage: jarvis plugin scaffold <vscode|browser> --out <dir> | "
                          "list | install <folder|zip> | remove <name> | run <name>")
            return 1
        kind = rest[1]
        out_dir: Path | None = None
        if "--out" in rest:
            index = rest.index("--out")
            if index + 1 < len(rest):
                out_dir = Path(rest[index + 1])
        if out_dir is None:
            console.print("[red]--out <dir> is required[/]")
            return 1
        if kind == "vscode":
            files = scaffold_vscode(out_dir)
        elif kind == "browser":
            files = scaffold_browser(out_dir)
        else:
            console.print("[red]unknown scaffold kind - use vscode or browser[/]")
            return 1
        for written in files:
            console.print(f"  wrote {written}")
        console.print(
            "[dim]Scaffold only - no auto-install. Configure the token in the\n"
            "host's own settings at runtime; see the generated README.[/]"
        )
        return 0
    if argv and argv[0] == "access":
        from . import access

        sub = argv[1] if len(argv) > 1 else "status"
        if sub == "grant":
            rest = argv[2:]
            if "--full" in rest:
                console.print("[yellow]This grants UMBRA full reach: device installs,")
                console.print("[yellow]cross-app attachment, and the API's tool endpoints.")
                console.print(f"[yellow]The grant expires in {access.window_hours()}h and is logged.")
                typed = console.input("[bold cyan]Type the confirmation phrase> [/]")
                ok, message = access.grant_full(typed)
                console.print(f"[{'green' if ok else 'red'}]{message}[/]")
                return 0 if ok else 1
            if "--tiers" in rest:
                index = rest.index("--tiers")
                tiers_arg = rest[index + 1] if index + 1 < len(rest) else ""
                tiers = [tier.strip() for tier in tiers_arg.split(",") if tier.strip()]
                unknown = [tier for tier in tiers if tier not in access.TIERS]
                if not tiers or unknown:
                    if unknown:
                        console.print(f"[red]unknown tier(s): {', '.join(unknown)}[/]")
                    console.print(f"[dim]tiers, in rank order: {' < '.join(access.TIERS)}[/]")
                    console.print("usage: jarvis access grant --tiers <t1,t2> [--window-hours N]")
                    return 1
                window_h = None
                if "--window-hours" in rest:
                    windex = rest.index("--window-hours")
                    if windex + 1 >= len(rest):
                        console.print("[red]--window-hours needs an integer[/]")
                        return 1
                    try:
                        window_h = int(rest[windex + 1])
                    except ValueError:
                        console.print("[red]--window-hours needs an integer[/]")
                        return 1
                    if window_h < 1:
                        console.print("[red]--window-hours must be at least 1[/]")
                        return 1
                console.print(f"[yellow]This grants exactly the tiers: {', '.join(tiers)}")
                console.print(f"[yellow]The grant expires in {window_h or access.window_hours()}h and is logged.")
                typed = console.input("[bold cyan]Type the confirmation phrase> [/]")
                ok, message = access.grant_tiers(tiers, typed, window_h=window_h)
                console.print(f"[{'green' if ok else 'red'}]{message}[/]")
                return 0 if ok else 1
            console.print("usage: jarvis access grant --full | --tiers <t1,t2> [--window-hours N]")
            return 1
        if sub == "verify":
            # a report, not an enforcement gate: exit 0 either way
            console.print("ledger integrity: " + ("OK" if access.verify_log() else "TAMPERED"))
            return 0
        if sub == "status":
            console.print(access.status_text())
            return 0
        if sub == "log":
            entries = access.log_entries()
            if not entries:
                console.print("[dim]The access ledger is empty.[/]")
                return 0
            for entry in entries[-40:]:
                mark = "" if entry.get("integrity") == "ok" else " [red]" + entry.get("integrity", "") + "[/]"
                console.print(f"  [{entry.get('ts', '?')}] {entry.get('action', '?')}: {entry.get('detail', '')}{mark}")
            console.print("[dim]integrity: " + ("OK" if access.verify_log() else "TAMPERED") + "[/]")
            return 0
        if sub == "revoke":
            if "--all" not in argv[2:]:
                console.print("usage: jarvis access revoke --all")
                return 1
            console.print("[green]" + access.revoke_all() + "[/]")
            return 0
        console.print("usage: jarvis access grant --full | --tiers <t1,t2> | status | verify | log | revoke --all")
        return 1
    if argv and argv[0] == "voice":
        from .config import VoiceConfig

        sub = argv[1] if len(argv) > 1 else "show"
        current = config.Config.load() or config.Config()
        if sub == "show":
            profile = current.voice.profile or "(system default)"
            console.print(f"TTS profile: {profile}\nprofiles: system default, jarvis (British butler)")
            return 0
        if sub == "set":
            if len(argv) < 3:
                console.print("usage: jarvis voice set <default|jarvis>")
                return 1
            profile = argv[2].strip().lower()
            if profile in ("default", "system"):
                profile = ""
            if profile not in ("", "jarvis"):
                console.print("[red]unknown profile - use default or jarvis[/]")
                return 1
            current.voice.profile = profile
            current.save()
            console.print(f"[green]TTS profile set:[/] {profile or 'system default'}"
                          " (British-butler voice used when a matching SAPI voice exists)")
            return 0
        console.print("usage: jarvis voice show | set <default|jarvis>")
        return 1
    if argv and argv[0] == "gestures":
        # Phase 13 - opt-in hand control for the HUD. The camera runs in the
        # browser only; landmarks drive HUD-only actions; fist = kill switch.
        from . import gestures as gestures_module

        sub = argv[1] if len(argv) > 1 else "status"
        current = config.Config.load() or config.Config()
        if sub == "status":
            vendor = gestures_module.vendor_status()
            console.print(
                f"enabled: {current.gestures.enabled} · threshold: {current.gestures.threshold} · "
                f"idle timeout: {current.gestures.idle_timeout_s}s · "
                f"tracker: {'installed' if vendor['complete'] else 'missing (jarvis gestures vendor)'}"
            )
            console.print("map: point=cursor · pinch=select · swipe=nav · open palm=pause · fist=KILL SWITCH")
            console.print("[dim]gestures can never confirm money/send/publish/delete actions.[/]")
            return 0
        if sub == "vendor":
            ok, reason = gestures_module.vendor_download(
                lambda status: console.print(f"  [dim]>> {status}[/]")
            )
            if ok:
                console.print("[green]Tracker bundle installed locally.[/] (MediaPipe Hands, Apache-2.0)")
                return 0
            console.print(f"[red]{reason}[/]")
            return 1
        if sub in ("enable", "disable"):
            current.gestures.enabled = sub == "enable"
            current.save()
            console.print(f"[green]Hand gestures:[/] {current.gestures.enabled}")
            return 0
        if sub == "calibrate" and len(argv) > 2:
            try:
                value = float(argv[2])
            except ValueError:
                console.print("usage: jarvis gestures calibrate <0.2..5.0>")
                return 1
            value = max(0.2, min(5.0, value))
            current.gestures.threshold = value
            current.save()
            gestures_module.GESTURE_SESSION.threshold = value
            console.print(f"[green]Pinch threshold:[/] {value}")
            return 0
        console.print("usage: jarvis gestures status | vendor | enable | disable | calibrate <mult>")
        return 1

    if argv and argv[0] == "browser":
        # Phase 14 - the browser/app control engine. Opt-in; navigate/read
        # fetch public pages only; action verbs need PRO + an act grant;
        # money/account steps are hard-refused in code - the human
        # completes payments.
        from . import browser as browser_module

        sub = argv[1] if len(argv) > 1 else "status"
        current = config.Config.load() or config.Config()
        if sub == "status":
            ok, reason = browser_module.playwright_available()
            reason = reason.replace("[", "\\[") if reason else reason
            console.print(
                "enabled: " + str(current.browser.enabled)
                + " · backend: "
                + ("playwright (full DSL)" if ok else f"stdlib read-only ({reason})")
                + f" · max steps/navigation: {current.browser.max_steps} · "
                f"page cap: {current.browser.max_page_chars:,} chars"
            )
            console.print("tiers: navigate/read = assist · click/type/scroll/screenshot = act + PRO")
            console.print("[dim]money/account steps are hard-refused - the human completes payments.[/]")
            return 0
        if sub in ("enable", "disable"):
            current.browser.enabled = sub == "enable"
            current.save()
            console.print(f"[green]Browser engine:[/] {current.browser.enabled}")
            return 0
        console.print("usage: jarvis browser status | enable | disable")
        return 1

    if argv and argv[0] == "code":
        # Phase 21 - the repo assistant. Read-only verbs by default; patches
        # are saved to UMBRA's patches directory and applied only after a
        # confirmation that shows the diff. Never pushes.
        from . import devtools

        sub = argv[1] if len(argv) > 1 else ""
        rest = argv[2:]
        workspace = Path.cwd()
        if sub == "explain" and rest:
            start = int(rest[1]) if len(rest) > 1 and rest[1].isdigit() else 1
            end = int(rest[2]) if len(rest) > 2 and rest[2].isdigit() else 0
            console.print(devtools.explain_excerpt(workspace, rest[0], start, end))
            return 0
        if sub == "review" and rest:
            console.print(devtools.review_code(workspace, rest[0]))
            return 0
        if sub in ("test", "docs") and rest:
            console.print(devtools.draft_data(workspace, sub, rest[0]))
            return 0
        if sub == "commitmsg":
            console.print(devtools.draft_data(workspace, "commitmsg", ""))
            return 0
        if sub == "scan" and rest:
            kind = "deps" if "--deps" in rest else "secrets"
            target = rest[0]
            console.print(devtools.secret_scan(workspace, target) if kind == "secrets"
                          else devtools.dep_check(workspace, target))
            return 0
        if sub == "ci":
            import sys as _sys

            log = ""
            if "--file" in rest:
                idx = rest.index("--file")
                if idx + 1 < len(rest):
                    try:
                        log = Path(rest[idx + 1]).read_text(encoding="utf-8", errors="replace")
                    except OSError as exc:
                        console.print(f"[red]could not read log: {exc}[/]")
                        return 1
            elif not _sys.stdin.isatty():
                log = _sys.stdin.read()
            if not log.strip():
                console.print("usage: jarvis code ci --file <log> (or pipe the log on stdin)")
                return 1
            console.print(devtools.ci_analyze(log))
            return 0
        if sub == "patches":
            console.print(devtools.list_patches())
            return 0
        if sub == "apply" and rest:
            branch = "--branch" in rest
            console.print(devtools.patch_apply(workspace, rest[0], branch=branch))
            return 0
        console.print(
            "usage: jarvis code explain|review|test|docs <path> | commitmsg | "
            "scan <target> [--deps] | ci --file <log> | patches | apply <patch> [--branch]"
        )
        return 1

    if argv and argv[0] == "build":
        # Phase 22 - the app and site builder. Original templates only;
        # exact-clone-of-a-brand requests are refused in code; publish is
        # confirm-gated and local-only (no cloud deploy in this phase).
        from . import builder

        sub = argv[1] if len(argv) > 1 else ""
        rest = argv[2:]
        workspace = Path.cwd()

        def _opt(flag: str) -> str | None:
            return rest[rest.index(flag) + 1] if flag in rest and rest.index(flag) + 1 < len(rest) else None

        if sub == "plan" and rest:
            kind = _opt("--kind") or ""
            goal = rest[0]
            console.print(builder.plan_build(goal, kind))
            return 0
        if sub == "scaffold" and len(rest) >= 2:
            kind, goal = rest[0], rest[1]
            out = _opt("--out") or str(workspace / (builder._brand_from_goal(goal).lower() or "scaffold"))
            console.print(builder.scaffold(kind, goal, Path(out)))
            return 0
        if sub == "lint":
            console.print(builder.lint_site(Path(rest[0]) if rest else workspace))
            return 0
        if sub == "export":
            out = _opt("--out") or "build.zip"
            source = Path(rest[0]) if rest and not rest[0].startswith("--") else workspace
            console.print(builder.export_zip(source, Path(out)))
            return 0
        if sub == "publish" and "--to" in rest:
            source = Path(rest[0]) if rest and rest[0] != "--to" else workspace
            console.print(builder.publish(source, Path(_opt("--to") or "")))
            return 0
        if sub == "preview":
            import time as _time

            source = Path(rest[0]) if rest and not rest[0].startswith("--") else workspace
            port = int(_opt("--port") or 0)
            server, bound, thread = builder.preview_server(source, preferred_port=port)
            console.print(f"[green]Preview:[/] http://127.0.0.1:{bound} (loopback only, Ctrl+C stops)")
            try:
                while True:
                    _time.sleep(3600)
            except KeyboardInterrupt:
                pass
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
            return 0
        console.print(
            "usage: jarvis build plan \"<goal>\" [--kind landing|login|crud|api] | "
            "scaffold <kind> \"<goal>\" [--out <dir>] | lint [dir] | export [dir] [--out file] | "
            "publish [dir] --to <target> | preview [dir] [--port N]"
        )
        return 1

    if argv and argv[0] == "kb":
        # Phase 23 - the knowledge base: local index, cited answers.
        from . import kb as kb_module

        sub = argv[1] if len(argv) > 1 else "list"
        rest = argv[2:]
        workspace = Path.cwd()
        if sub == "add" and rest:
            for target in rest:
                console.print(kb_module.ingest(workspace, target))
            return 0
        if sub == "search" and rest:
            console.print(kb_module.search(workspace, " ".join(rest)))
            return 0
        if sub == "ask" and rest:
            console.print(kb_module.ask(workspace, " ".join(rest)))
            return 0
        if sub == "list":
            console.print(kb_module.list_documents())
            return 0
        if sub == "remove" and rest:
            console.print(kb_module.remove_document(workspace, rest[0]))
            return 0
        if sub == "wipe":
            console.print(kb_module.wipe())
            return 0
        console.print("usage: jarvis kb add <file...> | search <query> | ask <question> | list | remove <path> | wipe")
        return 1

    if argv and argv[0] == "data":
        # Phase 24 - the data analyst. Read-only over the source file; the
        # analysis sandbox is walled (temp copy, import allowlist, no
        # network, timeout); UMBRA gives no statistical or business advice.
        from . import dataanalyst

        sub = argv[1] if len(argv) > 1 else ""
        rest = argv[2:]
        workspace = Path.cwd()

        def _opt(flag: str) -> str | None:
            return rest[rest.index(flag) + 1] if flag in rest and rest.index(flag) + 1 < len(rest) else None

        if sub == "load" and rest:
            console.print(dataanalyst.load_preview(workspace, rest[0]))
            return 0
        if sub == "profile" and rest:
            console.print(dataanalyst.profile(workspace, rest[0]))
            return 0
        if sub == "chart" and rest:
            out = _opt("--out") or ""
            kind = _opt("--kind") or "line"
            column = _opt("--column") or ""
            console.print(dataanalyst.chart(workspace, rest[0], column, kind, out))
            return 0
        if sub == "report" and rest:
            fmt = _opt("--fmt") or "html"
            out = _opt("--out") or ""
            console.print(dataanalyst.build_report(workspace, rest[0], fmt, out))
            return 0
        if sub == "export" and rest and "--out" in rest:
            console.print(dataanalyst.export_csv(workspace, rest[0], _opt("--out") or ""))
            return 0
        if sub == "run" and rest and "--code-file" in rest:
            code_path = _opt("--code-file")
            try:
                code = Path(code_path or "").read_text(encoding="utf-8")
            except OSError as exc:
                console.print(f"[red]could not read code: {exc}[/]")
                return 1
            console.print(dataanalyst.run_analysis(workspace, rest[0], code))
            return 0
        console.print(
            "usage: jarvis data load|profile|chart|report|export <file.csv> "
            "[--column X] [--kind line|bar] [--fmt html|md] [--out path] | "
            "run <file.csv> --code-file <script.py>"
        )
        return 1

    if argv and argv[0] == "automations":
        # Phase 25 - the rule builder. HIGH-CONSEQUENCE actions always skip
        # + log; webhooks are HMAC-signed, timestamp-fresh, loopback by
        # default; the kill switch halts every tick.
        from . import automations

        sub = argv[1] if len(argv) > 1 else "list"
        rest = argv[2:]
        if sub == "list":
            console.print(automations.list_rules())
            return 0
        if sub == "add" and len(rest) >= 3:
            try:
                trigger_config = json.loads(rest[2])
                actions = json.loads(rest[3])
            except (ValueError, IndexError) as exc:
                console.print(f"[red]bad JSON: {exc}[/]")
                return 1
            console.print(automations.add_rule(rest[0], rest[1], trigger_config, actions))
            return 0
        if sub == "remove" and rest:
            console.print(automations.remove_rule(rest[0]))
            return 0
        if sub == "run":
            from .tools import default_registry as _reg

            registry = _reg(confirm=lambda description: False)  # auto-deny gates
            console.print(automations.run_due_rules(registry))
            return 0
        if sub == "serve":
            lan = "--lan" in rest
            state = automations.WebhookState(lan=lan)
            state.registry = None  # webhook actions log; full wiring via serve
            if lan:
                console.print("[yellow]WARNING: binding the webhook receiver to "
                              "the LAN - any device on this network can reach it.[/]")
            server, port, thread = automations.start_webhook_server(state, preferred_port=0)
            console.print(f"[green]Webhook receiver:[/] http://"
                          + ("0.0.0.0" if lan else "127.0.0.1")
                          + f":{port}/hook/<token> (Ctrl+C stops)")
            try:
                import time as _time

                while True:
                    _time.sleep(3600)
            except KeyboardInterrupt:
                pass
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
            return 0
        console.print("usage: jarvis automations add <name> <kind> <trigger-json> <actions-json> | "
                      "list | remove <name> | run | serve [--lan]")
        return 1

    if argv and argv[0] == "connectors":
        # Phase 25 - connector lifecycle. Tokens masked, never logged.
        from . import connectors

        sub = argv[1] if len(argv) > 1 else "status"
        rest = argv[2:]
        if sub == "status":
            console.print(connectors.status())
            return 0
        if sub == "connect" and len(rest) >= 2:
            console.print(connectors.connect(rest[0], rest[1]))
            return 0
        if sub == "revoke" and rest:
            console.print(connectors.revoke(rest[0]))
            return 0
        console.print("usage: jarvis connectors status | connect <name> <token> | revoke <name>")
        return 1

    if argv and argv[0] == "biz":
        # Phase 28 - the business suite. Local-first; SEND is confirm-gated
        # and transport is manual in this phase; no tax or legal advice.
        from . import biz as biz_module

        sub = argv[1] if len(argv) > 1 else ""
        rest = argv[2:]

        def _opt(flag: str) -> str | None:
            return rest[rest.index(flag) + 1] if flag in rest and rest.index(flag) + 1 < len(rest) else None

        if sub == "client" and rest:
            if rest[0] == "save" and len(rest) >= 2:
                console.print(biz_module.client_save(rest[1], _opt("--email") or "",
                                                     _opt("--notes") or ""))
                return 0
            console.print(biz_module.client_list())
            return 0
        if sub == "create" and len(rest) >= 2:
            try:
                items = json.loads(rest[1])
            except ValueError as exc:
                console.print(f"[red]bad items JSON: {exc}[/]")
                return 1
            console.print(biz_module.doc_create(rest[0] if rest[0] in ("invoice", "quote") else "invoice",
                                                rest[0] if rest[0] not in ("invoice", "quote") else rest[1],
                                                items, float(_opt("--tax") or 0)))
            return 0
        if sub == "docs":
            console.print(biz_module.doc_list())
            return 0
        if sub == "export" and rest:
            console.print(biz_module.doc_export(rest[0], _opt("--fmt") or "html",
                                                _opt("--out") or ""))
            return 0
        if sub == "send" and rest:
            console.print(biz_module.doc_send_draft(rest[0]))
            return 0
        if sub == "task":
            if rest and rest[0] == "add" and len(rest) >= 2:
                console.print(biz_module.task_add(" ".join(rest[1:])))
                return 0
            if rest and rest[0] == "set" and len(rest) >= 3:
                console.print(biz_module.task_set_status(int(rest[1]), rest[2]))
                return 0
            console.print(biz_module.task_list(rest[0] if rest else ""))
            return 0
        console.print("usage: jarvis biz client save|list | create invoice|quote <items-json> [--tax N] | "
                      "docs | export <number> [--fmt html|csv|md] | send <number> | "
                      "task add <title> | task set <id> <status> | task [status]")
        return 1

    if argv and argv[0] == "study":
        # Phase 29 - study mode. Local SM-2 decks over YOUR material; cards
        # cite file:line; "not in your material" instead of guessing.
        from . import study as study_module

        sub = argv[1] if len(argv) > 1 else "list"
        rest = argv[2:]
        workspace = Path.cwd()
        if sub == "notes" and len(rest) >= 2:
            console.print(study_module.deck_create(rest[0], rest[1], workspace))
            return 0
        if sub == "flashcards" and rest and rest[0] == "--note" and len(rest) >= 2:
            console.print(study_module.deck_from_note(int(rest[1])))
            return 0
        if sub == "list":
            console.print(study_module.list_decks())
            return 0
        if sub == "quiz":
            cards = study_module.due_cards(rest[0] if rest else "", limit=5)
            if not cards:
                console.print("Nothing due right now.")
                return 0
            for card in cards:
                console.print(f"[{card['deck']}] {card['citation']}\n  Q: {card['front']}")
            return 0
        if sub == "review" and len(rest) >= 2:
            console.print(study_module.review(rest[0], int(rest[1]), tools.default_registry(confirm=lambda d: False)))
            return 0
        if sub == "forget" and rest:
            console.print(study_module.forget_deck(rest[0]))
            return 0
        console.print("usage: jarvis study notes <deck> <file> | flashcards --note <id> | "
                      "quiz [deck] | review <deck> <grade 0-5> | list | forget <deck>")
        return 1

    if argv and argv[0] == "models":
        # Phase 30 - the local model manager. Downloads are explicit and
        # confirmed; bench is MOCKED offline; use writes the brain config.
        from . import modelmgr

        sub = argv[1] if len(argv) > 1 else "list"
        rest = argv[2:]
        if sub == "list":
            console.print(modelmgr.models_list())
            return 0
        if sub == "pull" and rest:
            console.print(modelmgr.models_pull(rest[0]))
            return 0
        if sub == "remove" and rest:
            console.print(modelmgr.models_remove(rest[0]))
            return 0
        if sub == "bench":
            console.print(modelmgr.models_bench())
            return 0
        if sub == "use" and rest:
            console.print(modelmgr.models_use(rest[0]))
            return 0
        console.print("usage: jarvis models list | pull <model> | remove <model> | bench | use <model>")
        return 1

    if argv and argv[0] == "offline":
        # Phase 30 - the offline wall: sockets refused, cloud disabled and
        # saying so; loopback (local brain, API, HUD) keeps working.
        from . import modelmgr

        sub = argv[1] if len(argv) > 1 else "status"
        if sub == "on":
            console.print(modelmgr.offline_on())
            return 0
        if sub == "off":
            console.print(modelmgr.offline_off())
            return 0
        console.print(modelmgr.offline_status())
        return 0

    if argv and argv[0] == "workspace":
        # Phase 31 - workspaces and roles. Isolation via profile dirs; roles
        # owner/editor/viewer; sharing is an encrypted bundle, no cloud sync.
        from . import workspaces as ws_module

        sub = argv[1] if len(argv) > 1 else "list"
        rest = argv[2:]

        def _opt(flag: str) -> str | None:
            return rest[rest.index(flag) + 1] if flag in rest and rest.index(flag) + 1 < len(rest) else None

        if sub == "list":
            console.print(ws_module.list_workspaces() + "\nactive: " + ws_module.active_workspace())
            return 0
        if sub == "use" and rest:
            console.print(ws_module.use_workspace(rest[0]))
            return 0
        if sub == "create" and rest:
            console.print(ws_module.create_workspace(rest[0]))
            return 0
        if sub == "grant" and len(rest) >= 3:
            console.print(ws_module.grant_role(rest[0], rest[1], rest[2],
                                               ws_module.active_workspace()))
            return 0
        if sub == "delete" and rest:
            console.print(ws_module.delete_workspace(rest[0],
                                                     ws_module.active_workspace()))
            return 0
        if sub == "share" and "--out" in rest:
            console.print(ws_module.export_bundle(rest[0], Path(_opt("--out") or ""),
                                                  _opt("--passphrase") or ""))
            return 0
        if sub == "import" and len(rest) >= 2:
            console.print(ws_module.import_bundle(rest[0], Path(rest[1]),
                                                  _opt("--passphrase") or ""))
            return 0
        console.print("usage: jarvis workspace list | use <name> | create <name> | "
                      "grant <name> <member> <role> | delete <name> | "
                      "share <name> --out <file> [--passphrase p] | "
                      "import <name> <bundle> [--passphrase p]")
        return 1

    if argv and argv[0] == "security":
        # Phase 32 - the security center. Masks everywhere; the selftest runs
        # the built-in red-team probes offline.
        from . import security as security_module

        sub = argv[1] if len(argv) > 1 else "status"
        if sub == "review":
            console.print(security_module.review_text())
            return 0
        if sub == "selftest":
            ok, lines = security_module.selftest()
            for line in lines:
                console.print(line)
            console.print("[green]SELFTEST PASS[/]" if ok else "[red]SELFTEST FAIL[/]")
            return 0 if ok else 1
        console.print(security_module.status_text())
        return 0

    if argv and argv[0] == "pair":
        # Phase 33 - pair this phone: single-use 6-digit code, expiring
        # device token, instant revoke.
        from . import pairing as pairing_module

        sub = argv[1] if len(argv) > 1 else "start"
        if sub == "start":
            console.print(pairing_module.pair_console())
            return 0
        if sub == "list":
            console.print(pairing_module.devices_list())
            return 0
        if sub == "revoke" and rest:
            console.print(pairing_module.devices_revoke(" ".join(rest)))
            return 0
        console.print("usage: jarvis pair start | devices list | devices revoke <label>")
        return 1

    if argv and argv[0] == "devices":
        from . import pairing as pairing_module

        sub = argv[1] if len(argv) > 1 else "list"
        rest = argv[2:]
        if sub == "list":
            console.print(pairing_module.devices_list())
            return 0
        if sub == "revoke" and rest:
            console.print(pairing_module.devices_revoke(" ".join(rest)))
            return 0
        console.print("usage: jarvis devices list | revoke <label>")
        return 1

    if argv and argv[0] == "usage":
        # Phase 26 - the usage/cost dashboard data (route-log metadata only).
        from . import usage as usage_module

        days = 7
        if "--days" in argv:
            try:
                days = int(argv[argv.index("--days") + 1])
            except (IndexError, ValueError):
                console.print("[red]--days needs a number[/]")
                return 1
        console.print(usage_module.usage_text(days))
        return 0

    if argv and argv[0] == "backup":
        # Phase 26 - backup/restore of all UMBRA data (secrets excluded by
        # default; encrypted option via passphrase).
        from . import usage as usage_module

        sub = argv[1] if len(argv) > 1 else ""
        rest = argv[2:]

        def _opt(flag: str) -> str | None:
            return rest[rest.index(flag) + 1] if flag in rest and rest.index(flag) + 1 < len(rest) else None

        if sub == "create" and "--out" in rest:
            console.print(usage_module.create_backup(
                Path(_opt("--out") or ""),
                include_secrets="--include-secrets" in rest,
                passphrase=_opt("--passphrase") or ""))
            return 0
        if sub == "restore" and rest:
            console.print(usage_module.restore_backup(
                Path(rest[0]), passphrase=_opt("--passphrase") or ""))
            return 0
        console.print("usage: jarvis backup create --out <file> [--passphrase p] "
                      "[--include-secrets] | restore <file> [--passphrase p]")
        return 1

    if argv and argv[0] == "stop":
        # Phase 11 - the global kill switch (HIGH-CONSEQUENCE rules).
        from . import hud as hud_module

        if "--clear" in argv[1:]:
            hud_module.clear_stop()
            console.print("[green]Kill switch rearmed.[/] Actions may run again.")
            return 0
        hud_module.request_stop("jarvis stop")
        console.print("[red]KILL SWITCH ENGAGED.[/] All wired actions halt at their next check.")
        console.print("Rearm with: [bold]jarvis stop --clear[/]")
        return 0
    if argv and argv[0] == "hud":
        sub = argv[1] if len(argv) > 1 else "show"
        current = config.Config.load() or config.Config()
        if sub == "show":
            console.print(
                f"theme: {current.hud.theme} · sound: {current.hud.sound} · "
                f"typed: {current.hud.typed} · boot: {current.hud.boot} · "
                f"reduced_motion: {current.hud.reduced_motion}"
            )
            return 0
        if sub == "theme":
            if len(argv) < 3 or argv[2] not in ("minimal", "hud", "scanline", "hologram"):
                console.print("usage: jarvis hud theme <minimal|hud|scanline> (hologram = legacy alias of hud)")
                return 1
            current.hud.theme = argv[2]
            current.save()
            console.print(f"[green]HUD theme:[/] {current.hud.theme}")
            return 0
        if sub == "serve":
            from .hud import run_hud

            return run_hud(console)
        if sub == "token" and len(argv) > 2 and argv[2] == "rotate":
            from .hud import rotate_token

            rotate_token()
            console.print("[green]HUD token rotated.[/] Reopen the HUD with the new URL.")
            return 0
        console.print("usage: jarvis hud show | theme <minimal|hud|scanline> | serve | token rotate")
        return 1
    if argv and argv[0] == "intro":
        from .intro import run_intro

        return run_intro(console, audio="--no-audio" not in argv[1:])
    if argv and argv[0] == "personality":
        from .personality import load, save

        sub = argv[1] if len(argv) > 1 else "show"
        if sub == "show":
            values = load()
            console.print(
                f"honorific: {values['honorific']} · verbosity: {values['verbosity']} · "
                f"humor: {values['humor']}/10 · proactive: {values['proactive']}/2"
            )
            console.print("[dim]set with: jarvis personality set --honorific X --verbosity concise|normal|chatty --humor 0-10 --proactive 0-2[/]")
            return 0
        if sub == "set":
            rest = argv[2:]
            updates: dict = {}
            for flag, key in (("--honorific", "honorific"), ("--verbosity", "verbosity")):
                if flag in rest:
                    index = rest.index(flag)
                    if index + 1 < len(rest):
                        updates[key] = rest[index + 1]
            for flag, key in (("--humor", "humor"), ("--proactive", "proactive")):
                if flag in rest:
                    index = rest.index(flag)
                    if index + 1 < len(rest):
                        try:
                            updates[key] = int(rest[index + 1])
                        except ValueError:
                            console.print(f"[red]{flag} needs an integer[/]")
                            return 1
            if not updates:
                console.print("usage: jarvis personality set [--honorific X] [--verbosity V] [--humor 0-10] [--proactive 0-2]")
                return 1
            try:
                values = save(updates)
            except ValueError as exc:
                console.print(f"[red]{exc}[/]")
                return 1
            console.print(
                f"[green]Personality saved.[/] honorific: {values['honorific']} · "
                f"verbosity: {values['verbosity']} · humor: {values['humor']}/10 · "
                f"proactive: {values['proactive']}/2"
            )
            return 0
        console.print("usage: jarvis personality show | set [...]")
        return 1
    if argv and argv[0] == "inject":
        from .inject import run_inject

        return run_inject(console, argv[1:])
    if argv and argv[0] == "profile":
        from .profiles import create_profile, delete_profile, list_profiles, use_profile

        sub = argv[1] if len(argv) > 1 else "list"
        try:
            if sub == "list":
                rows = [
                    f"  {entry['name']}{' [active]' if entry['active'] else ''}  -  {entry['path']}"
                    for entry in list_profiles()
                ]
                console.print(Panel("\n".join(rows), title="PROFILES", border_style="cyan"))
                console.print(
                    "[dim]Each profile has its own brain config, memories, "
                    "conversations, health data and license.[/]"
                )
                return 0
            if sub == "create":
                if len(argv) < 3:
                    console.print("usage: jarvis profile create <name>")
                    return 1
                created = create_profile(argv[2])
                console.print(
                    f"[green]Profile '{created['name']}' created at[/] {created['path']}\n"
                    f"[dim]Switch with[/] [bold]jarvis profile use {created['name']}[/]"
                    " [dim]- the first run there starts the setup wizard.[/]"
                )
                return 0
            if sub == "use":
                if len(argv) < 3:
                    console.print("usage: jarvis profile use <name>")
                    return 1
                name = use_profile(argv[2])
                console.print(f"[green]Active profile:[/] {name} (applies to every command from now on)")
                return 0
            if sub == "delete":
                if len(argv) < 3:
                    console.print("usage: jarvis profile delete <name> [--yes]")
                    return 1
                if "--yes" not in argv[3:]:
                    if not Confirm.ask(
                        f"Delete profile '{argv[2]}' and ALL of its data?", default=False
                    ):
                        console.print("[dim]Aborted.[/]")
                        return 1
                name = delete_profile(argv[2])
                console.print(f"[green]Profile '{name}' deleted.[/]")
                return 0
        except ValueError as exc:
            console.print(f"[red]{exc}[/]")
            return 1
        console.print("usage: jarvis profile list | create <name> | use <name> | delete <name> [--yes]")
        return 1
    if argv and argv[0] == "export":
        from .portability import export_profile
        from .profiles import validate_name

        rest = argv[1:]
        source = config.active_profile()
        if "--profile" in rest:
            index = rest.index("--profile")
            if index + 1 < len(rest):
                source = rest[index + 1]
        try:
            if source != "default":
                source = validate_name(source)
        except ValueError as exc:
            console.print(f"[red]{exc}[/]")
            return 1
        include_secrets = "--include-secrets" in rest
        if include_secrets and not Confirm.ask(
            "Include API keys in the export? The file will contain PLAINTEXT secrets.",
            default=False,
        ):
            console.print("[dim]Aborted the secret inclusion - exporting without secrets.[/]")
            include_secrets = False
        out_flag: Path | None = None
        if "--out" in rest:
            index = rest.index("--out")
            if index + 1 < len(rest):
                out_flag = Path(rest[index + 1])
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_path = out_flag or Path(f"umbra-export-{source}-{stamp}.json")
        with config.using_profile(source):
            data = export_profile(include_secrets=include_secrets)
        out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        if sys.platform != "win32" and include_secrets:
            try:
                out_path.chmod(0o600)
            except OSError:
                pass
        console.print(
            Panel(
                f"[green]Export written:[/] {out_path}\n"
                f"profile: {source}\n"
                f"secrets: {'INCLUDED - protect this file' if include_secrets else 'excluded'}\n"
                f"memories: {len(data['memories'])}  "
                f"sessions: {len(data['conversations']['sessions'])}",
                title="EXPORT",
                border_style="cyan",
            )
        )
        return 0
    if argv and argv[0] == "import":
        from .portability import import_profile, validate_export

        rest = argv[1:]
        candidates = [item for item in rest if not item.startswith("--")]
        if not candidates:
            console.print("usage: jarvis import <file.json> [--yes]")
            return 1
        source_file = Path(candidates[0])
        if not source_file.exists():
            console.print(f"[red]File not found:[/] {source_file}")
            return 1
        try:
            data = json.loads(source_file.read_text(encoding="utf-8"))
            validate_export(data)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            console.print(f"[red]Invalid export:[/] {exc}")
            return 1
        if "--yes" not in rest and not Confirm.ask(
            "Apply this export's configuration to the ACTIVE profile and add its "
            "memories and conversations? (existing data is kept; the config is replaced)",
            default=False,
        ):
            console.print("[dim]Aborted.[/]")
            return 1
        console.print(f"[green]{import_profile(data)}[/]")
        return 0
    if argv and argv[0] == "diagnostics":
        from .diagnostics import build_bundle

        rest = argv[1:]
        if (rest[0] if rest else "bundle") != "bundle":
            console.print("usage: jarvis diagnostics bundle [--include-conversations] [--out <file>]")
            return 1
        # LITE feature: local support tooling; works even before setup
        current = config.Config.load() or config.Config()
        include_conversations = "--include-conversations" in rest
        out_path: Path | None = None
        if "--out" in rest:
            index = rest.index("--out")
            if index + 1 < len(rest):
                out_path = Path(rest[index + 1])
        bundle_path = build_bundle(current, include_conversations=include_conversations, out=out_path)
        console.print(
            Panel(
                f"[green]Diagnostics bundle written:[/] {bundle_path}\n\n"
                "Redacted: no API keys, no license key, no message bodies\n"
                "(unless --include-conversations was passed - even then every\n"
                "line is scrubbed). Attach this file when requesting support.",
                title="DIAGNOSTICS",
                border_style="cyan",
            )
        )
        return 0
    if argv and argv[0] == "update":
        from .updates import check_for_update

        action = argv[1] if len(argv) > 1 else "check"
        if action == "check":
            # LITE feature: report-only, nothing is ever downloaded automatically
            result = check_for_update(__version__)
            if result.get("update_available"):
                lines = [
                    f"A new version is available: [bold cyan]{result['latest']}[/] "
                    f"(you are on {__version__})",
                ]
                if result.get("notes"):
                    lines += ["", result["notes"]]
                lines += [
                    "",
                    f"Release: {result.get('url', '(no url)')}",
                ]
                if result.get("pro_url"):
                    lines.append(f"PRO asset: {result['pro_url']}")
                lines += [
                    "",
                    "Apply it with [bold]jarvis update apply[/] (signature + hash verified),",
                    "or upgrade manually: [bold]pip install --upgrade jarvis-ai[/].",
                ]
                console.print(Panel("\n".join(lines), title="UPDATE AVAILABLE", border_style="amber"))
            else:
                console.print(
                    f"[dim]Update check: {result.get('reason', 'no update')} (current: {__version__})[/]"
                )
            return 0
        if action == "apply":
            from .ga import apply_update
            from .updates import check_for_update

            result = check_for_update(__version__)
            if not result.get("update_available"):
                console.print(f"[dim]{result.get('reason', 'no update')} - nothing to apply.[/]")
                return 0
            from .updates import DEFAULT_MANIFEST_URL

            manifest_url = result.get("manifest_url") or DEFAULT_MANIFEST_URL
            from . import safety

            try:
                raw, reason = safety.guarded_fetch_bytes(manifest_url, 64 * 1024, timeout=10.0)
            except Exception as exc:
                console.print(f"[red]manifest fetch failed: {exc}[/]")
                return 1
            import json as jsonlib

            manifest = jsonlib.loads((raw or b"{}").decode("utf-8"))
            ok, message = apply_update(manifest, __version__)
            console.print(f"[{'green' if ok else 'red'}]{message}[/]")
            return 0 if ok else 1
        if action == "rollback":
            from .ga import rollback_update

            ok, message = rollback_update()
            console.print(f"[{'green' if ok else 'red'}]{message}[/]")
            return 0 if ok else 1
        console.print("usage: jarvis update check | apply | rollback")
        return 1
    if argv and argv[0] == "payhub":
        from .ga import mark_sent, read_queue

        sub = argv[1] if len(argv) > 1 else "list"
        if sub == "serve":
            from .ga import run_payhub

            return run_payhub(console, argv[2:])
        if sub == "list":
            entries = read_queue()
            if not entries:
                console.print("[dim]The payment queue is empty.[/]")
                return 0
            for index, entry in enumerate(entries):
                flag = " [green]sent[/]" if entry.get("sent") else " [yellow]pending[/]"
                console.print(
                    f"  #{index} {entry.get('ts', '?')} {entry.get('source', '?')} "
                    f"{entry.get('email', '?')} {entry.get('product', '')}{flag}"
                )
            return 0
        if sub == "mark-sent":
            if len(argv) < 3 or not argv[2].isdigit():
                console.print("usage: jarvis payhub mark-sent <index>")
                return 1
            console.print("[green]marked sent[/]" if mark_sent(int(argv[2])) else "[red]no such entry[/]")
            return 0
        console.print("usage: jarvis payhub serve | list | mark-sent <index>")
        return 1
    if argv and argv[0] == "license":
        sub = argv[1] if len(argv) > 1 else ""
        if sub == "trial":
            from .licensing import start_trial

            ok, message = start_trial()
            console.print(f"[{'green' if ok else 'yellow'}]{message}[/]")
            return 0 if ok else 1
        return _license_command(console, argv[1:])
    if argv and argv[0] == "setup":
        # NOTE: import setup_noninteractive only - importing run_wizard here
        # would shadow the module-level import and turn the bare-chat
        # fallthrough (below) into an UnboundLocalError whenever _dispatch
        # walks past this branch with no config on disk.
        from .wizard import setup_noninteractive

        rest = argv[1:]
        if "--yes" in rest:
            new_cfg, message = setup_noninteractive(rest)
            if new_cfg is None:
                console.print(f"[red]{message}[/]")
                return 2
            console.print(f"[green]{message}[/]")
            return 0
        run_wizard(console)
        return 0
    if argv and argv[0] == "settings":
        from .settings import apply_setting, reset_config, show_text

        sub = argv[1] if len(argv) > 1 else "show"
        if sub == "show":
            current = config.Config.load()
            if current is None:
                console.print("[yellow]No configuration yet.[/] Run [bold]jarvis setup[/].")
                return 1
            console.print(Panel(show_text(current), title="SETTINGS", border_style="cyan"))
            return 0
        if sub == "set":
            current = config.Config.load()
            if current is None:
                console.print("[yellow]No configuration yet.[/] Run [bold]jarvis setup[/].")
                return 1
            if len(argv) < 3 or "=" not in argv[2]:
                console.print("usage: jarvis settings set <key>=<value>")
                return 1
            dotted, value = argv[2].split("=", 1)
            try:
                message = apply_setting(current, dotted.strip(), value.strip())
            except KeyError:
                console.print(f"[red]Unknown setting:[/] {dotted.strip()}")
                return 1
            except ValueError as exc:
                console.print(f"[red]{exc}[/]")
                return 1
            current.save()
            console.print(f"[green]{message}[/]")
            return 0
        if sub == "reset":
            if "--yes" not in argv[2:]:
                if not Confirm.ask(
                    "Reset configuration? Brain settings are wiped; memories, "
                    "health data and your license are kept.",
                    default=False,
                ):
                    console.print("[dim]Aborted.[/]")
                    return 1
            console.print(reset_config())
            return 0
        console.print("usage: jarvis settings show | set <key>=<value> | reset [--yes]")
        return 1
    if argv and argv[0] == "dashboard":
        from .dashboard import run_dashboard

        if config.Config.load() is None:
            console.print(
                "[yellow]No brain configured yet.[/] Run [bold]python -m jarvis[/] "
                "once and complete the wizard - the dashboard manages that brain."
            )
            return 1
        # LITE feature: bound to 127.0.0.1 only, no tool execution, no network
        return run_dashboard(console)

    dry_run = "--dry-run" in argv
    voice_requested = "--voice" in argv
    live_requested = "--live" in argv
    cfg = config.Config.load()
    if cfg is None:
        cfg = run_wizard(console)
    # Mark XVII: quiet background update check (opt-out via settings)
    if cfg.updates.check_on_start:
        threading.Thread(
            target=_startup_update_check, args=(cfg, console), daemon=True
        ).start()
    _chat_loop(
        cfg, console, dry_run=dry_run, voice_requested=voice_requested,
        live_requested=live_requested,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
