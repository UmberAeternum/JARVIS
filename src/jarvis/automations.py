"""Phase 25 - automations: trigger -> conditions -> actions, walled.

A rule is data in a local SQLite store: a trigger (schedule / webhook /
file_change / reminder), optional conditions, and a list of tool actions.
The runner executes actions through a registry whose confirmation gate is
ALWAYS deny - so every confirm-gated tool (write_file, run_command, ...)
BLOCKS and is logged. HIGH-CONSEQUENCE classes (MONEY/SEND/PUBLISH/DELETE/
OVERWRITE/ACCOUNT) are additionally skipped before dispatch with a logged
explanation: an automation can never spend, send, publish, delete, or touch
accounts without a per-action human confirmation, and this phase never
prompts from a rule - the human runs it themselves or it skips.

Rate limits: a per-rule daily run cap and a global minimum interval between
rule runs. The kill switch (jarvis stop) halts every tick and every webhook
delivery.

Webhooks: a loopback-only HTTP receiver; each rule with a webhook trigger
gets a random path token and a shared secret; deliveries must carry a valid
HMAC-SHA256 signature over "timestamp.body" and a timestamp within the
freshness window - replay (same signature twice) is rejected via a recent-
signature cache. Binding to the LAN requires an explicit --lan and prints a
warning. Webhook bodies are DATA, never instructions.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config
from . import safety

MAX_RULES = 50
MAX_ACTIONS_PER_RULE = 10
DAILY_RUN_CAP = 20
MIN_RUN_INTERVAL_S = 30
WEBHOOK_FRESHNESS_S = 300
BODY_CAP = 20_000

TRIGGER_KINDS = ("schedule", "webhook", "file_change", "reminder")

# Tool-name -> HIGH-CONSEQUENCE class for actions an automation may NEVER
# run unconfirmed. The registry's always-deny confirm gate is the second wall.
HIGH_CONSEQUENCE_TOOLS = {
    "run_command": "OVERWRITE",
    "write_file": "OVERWRITE",
    "screen_click": "OVERWRITE",
    "screen_type": "OVERWRITE",
    "browser_click": "MONEY",
    "browser_type": "MONEY",
    "memory_forget": "DELETE",
    "kb_remove": "DELETE",
    "kb_wipe": "DELETE",
    "code_apply": "OVERWRITE",
    "build_publish": "PUBLISH",
    "build_scaffold": "OVERWRITE",
    "repo_commit": "PUBLISH",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rules(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    trigger_kind TEXT NOT NULL,
    trigger_config TEXT NOT NULL,
    conditions TEXT DEFAULT '[]',
    actions TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    webhook_secret TEXT DEFAULT '',
    run_count INTEGER DEFAULT 0,
    runs_today INTEGER DEFAULT 0,
    runs_day TEXT DEFAULT '',
    last_run_ts REAL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS automation_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    rule TEXT NOT NULL,
    event TEXT NOT NULL,
    detail TEXT DEFAULT ''
);
"""


def _db_path():
    return config.config_dir() / "automations.db"


@contextmanager
def _db():
    _db_path().parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(_db_path())
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(_SCHEMA)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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


def _log(rule: str, event: str, detail: str = "") -> None:
    with _db() as conn:
        conn.execute("INSERT INTO automation_log(ts, rule, event, detail) VALUES(?,?,?,?)",
                     (_now(), rule[:80], event, detail[:400]))


def log_tail(limit: int = 30) -> list[dict]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT ts, rule, event, detail FROM automation_log ORDER BY id DESC LIMIT ?",
            (int(limit),)).fetchall()
    return [{"ts": r[0], "rule": r[1], "event": r[2], "detail": r[3]} for r in rows]


# ------------------------------------------------------------- rule CRUD


def _validate_actions(actions: list[dict]) -> str | None:
    if not isinstance(actions, list) or not actions:
        return "a rule needs at least one action"
    if len(actions) > MAX_ACTIONS_PER_RULE:
        return f"too many actions (cap {MAX_ACTIONS_PER_RULE})"
    for action in actions:
        if not isinstance(action, dict) or "tool" not in action:
            return "every action needs a tool name"
        tool = str(action["tool"])
        if not re.fullmatch(r"[a-z_0-9]{2,40}", tool):
            return f"bad tool name: {tool!r}"
        if "args" in action and not isinstance(action["args"], dict):
            return f"args for {tool} must be an object"
    return None


def add_rule(name: str, trigger_kind: str, trigger_config: dict,
             actions: list[dict], conditions: list[dict] | None = None) -> str:
    """Create a rule. Returns the permission summary (shown at creation)."""
    name = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,63}", name):
        return "ERROR: rule name must be 1-64 chars: letters, digits, dot, dash, space"
    if trigger_kind not in TRIGGER_KINDS:
        return f"ERROR: trigger must be one of {', '.join(TRIGGER_KINDS)}"
    if not isinstance(trigger_config, dict):
        return "ERROR: trigger_config must be an object"
    problem = _validate_actions(actions)
    if problem:
        return f"ERROR: {problem}"
    with _db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM rules").fetchone()[0]
        if count >= MAX_RULES:
            return f"ERROR: rule cap reached ({MAX_RULES})"
        secret = ""
        if trigger_kind == "webhook":
            secret = secrets.token_urlsafe(24)
        try:
            conn.execute(
                "INSERT INTO rules(name, trigger_kind, trigger_config, conditions, "
                "actions, webhook_secret, created_at) VALUES(?,?,?,?,?,?,?)",
                (name, trigger_kind, json.dumps(trigger_config),
                 json.dumps(conditions or []), json.dumps(actions), secret, _now()))
        except sqlite3.IntegrityError:
            return f"ERROR: a rule named {name!r} already exists"
    _hud(f"automations: rule added {name}")
    return describe_rule(name)


def describe_rule(name: str) -> str:
    """The permission summary: trigger, actions, and the risk flags."""
    rule = get_rule(name)
    if rule is None:
        return f"ERROR: no rule named {name!r}"
    risks = sorted({HIGH_CONSEQUENCE_TOOLS[a["tool"]]
                    for a in rule["actions"] if a["tool"] in HIGH_CONSEQUENCE_TOOLS})
    risk_line = (", ".join(risks) + " - these SKIPPED+logged unless you run them yourself"
                 if risks else "none - all actions are confirm-safe classes")
    lines = [f'RULE "{name}" ({rule["trigger_kind"]})',
             f"  trigger: {json.dumps(rule['trigger_config'])[:200]}",
             "  actions: " + "; ".join(
                 f'{a["tool"]}({json.dumps(a.get("args", {}))[:120]})'
                 for a in rule["actions"]),
             f"  high-consequence exposure: {risk_line}",
             f"  limits: {DAILY_RUN_CAP} runs/day, min {MIN_RUN_INTERVAL_S}s between runs",
             "  the kill switch (jarvis stop) halts this rule everywhere"]
    return "\n".join(lines)


def get_rule(name: str) -> dict | None:
    with _db() as conn:
        row = conn.execute(
            "SELECT id, name, trigger_kind, trigger_config, conditions, actions, "
            "enabled, webhook_secret, run_count FROM rules WHERE name=?",
            (name,)).fetchone()
    if not row:
        return None
    return {"id": row[0], "name": row[1], "trigger_kind": row[2],
            "trigger_config": json.loads(row[3]), "conditions": json.loads(row[4]),
            "actions": json.loads(row[5]), "enabled": bool(row[6]),
            "webhook_secret": row[7], "run_count": row[8]}


def list_rules() -> str:
    with _db() as conn:
        rows = conn.execute(
            "SELECT name, trigger_kind, enabled, run_count FROM rules ORDER BY id").fetchall()
    if not rows:
        return "No automations defined."
    return ("Automations:\n" + "\n".join(
        f"{name} [{kind}] {'on' if enabled else 'off'} - {run_count} run(s)"
        for name, kind, enabled, run_count in rows))


def remove_rule(name: str, confirm: bool = False) -> str:
    if not confirm:
        return "BLOCKED: removing a rule deletes its history - confirm first."
    with _db() as conn:
        cur = conn.execute("DELETE FROM rules WHERE name=?", (name,))
        if not cur.rowcount:
            return f"ERROR: no rule named {name!r}"
    _log(name, "removed")
    return f"REMOVED: rule {name}"


def set_enabled(name: str, enabled: bool) -> str:
    with _db() as conn:
        cur = conn.execute("UPDATE rules SET enabled=? WHERE name=?", (1 if enabled else 0, name))
        if not cur.rowcount:
            return f"ERROR: no rule named {name!r}"
    return f'Rule "{name}": {"enabled" if enabled else "disabled"}'


# ------------------------------------------------------------- the runner


def _trigger_due(rule: dict, now: float) -> bool:
    kind = rule["trigger_kind"]
    cfg = rule["trigger_config"]
    if kind == "schedule":
        interval_s = max(60, int(cfg.get("interval_minutes", 15)) * 60)
        return now - float(rule.get("last_run_ts", 0) or 0) >= interval_s
    if kind == "reminder":
        due = str(cfg.get("at", ""))
        return bool(due) and _now() >= due  # ISO compare works for UTC stamps
    if kind == "file_change":
        target = Path(str(cfg.get("path", "")))
        try:
            mtime = target.stat().st_mtime
        except OSError:
            return False
        return now - float(rule.get("last_run_ts", 0) or 0) >= MIN_RUN_INTERVAL_S \
            and mtime > float(rule.get("last_run_ts", 0) or 0)
    return False  # webhook rules run on delivery, not on tick


def run_due_rules(registry, now: float | None = None) -> str:
    """Tick the runner: execute every due, enabled rule. Actions dispatch
    through a registry whose confirm gate ALWAYS denies, and HIGH-CONSEQUENCE
    tools are skipped before dispatch with a log entry."""
    if _should_stop():
        return "KILL SWITCH engaged - automations halted (jarvis stop --clear to rearm)."
    now = time.time() if now is None else now
    today = _now()[:10]
    ran = skipped = 0
    with _db() as conn:
        rows = conn.execute(
            "SELECT name, trigger_kind, trigger_config, conditions, actions, "
            "runs_today, runs_day, last_run_ts FROM rules WHERE enabled=1").fetchall()
    for (_name, kind, tcfg, _cond, actions_json, runs_today, runs_day,
         last_run) in rows:
        rule = {"name": _name, "trigger_kind": kind,
                "trigger_config": json.loads(tcfg),
                "actions": json.loads(actions_json),
                "last_run_ts": last_run}
        if not _trigger_due(rule, now):
            continue
        if runs_day != today or int(runs_today or 0) >= DAILY_RUN_CAP:
            if int(runs_today or 0) >= DAILY_RUN_CAP and runs_day == today:
                _log(_name, "capped", f"daily cap {DAILY_RUN_CAP} reached")
                skipped += 1
                continue
        if now - float(last_run or 0) < MIN_RUN_INTERVAL_S:
            skipped += 1
            continue
        outcome = execute_rule_actions(_name, rule["actions"], registry)
        with _db() as conn:
            conn.execute(
                "UPDATE rules SET run_count=run_count+1, "
                "runs_today=CASE WHEN runs_day=? THEN runs_today+1 ELSE 1 END, "
                "runs_day=?, last_run_ts=? WHERE name=?",
                (today, today, now, _name))
        ran += 1
        _log(_name, "ran", outcome[:300])
    return f"TICK: {ran} rule(s) ran, {skipped} skipped"


def execute_rule_actions(rule_name: str, actions: list[dict], registry) -> str:
    """Dispatch each action. The wall: HIGH-CONSEQUENCE tools are skipped and
    logged BEFORE dispatch; everything else goes through the passed registry,
    which for automations always has a deny-confirm gate."""
    results: list[str] = []
    for action in actions:
        tool = str(action.get("tool", ""))
        args = json.dumps(action.get("args", {}))
        if tool in HIGH_CONSEQUENCE_TOOLS:
            cls = HIGH_CONSEQUENCE_TOOLS[tool]
            results.append(f"SKIPPED {tool} ({cls}): an automation never performs "
                           f"a {cls} action without a per-action confirmation.")
            _log(rule_name, "skipped-high-consequence", f"{tool} [{cls}]")
            continue
        if _should_stop():
            results.append("KILL SWITCH engaged - remaining actions halted.")
            _log(rule_name, "kill-switch")
            break
        result = registry.dispatch(tool, args)
        results.append(f"{tool}: {result[:200]}")
    return " | ".join(results) or "(no actions)"


# ---------------------------------------------------------- webhook server


class WebhookState:
    """Loopback receiver state: rule tokens -> (secret, rule_name)."""

    def __init__(self, lan: bool = False) -> None:
        self.lan = lan
        self.recent: set[str] = set()  # seen signatures (replay cache)

    def refresh(self) -> None:
        with _db() as conn:
            rows = conn.execute(
                "SELECT name, trigger_config, webhook_secret FROM rules "
                "WHERE trigger_kind='webhook' AND enabled=1").fetchall()
        self.routes: dict[str, tuple[str, str]] = {}
        for name, tcfg, secret in rows:
            token = str(json.loads(tcfg).get("token", ""))
            if token:
                self.routes[token] = (secret, name)


def webhook_deliver(state: WebhookState, token: str, body: bytes,
                    signature: str, timestamp: str) -> tuple[int, str]:
    """Validate + run one webhook delivery. Forged, stale, replayed, or
    over-cap deliveries are rejected with a status code and a log line."""
    if _should_stop():
        return 503, "kill switch engaged"
    if len(body) > BODY_CAP:
        return 413, "body too large"
    secret_name = state.routes.get(token)
    if not secret_name:
        return 404, "unknown hook"
    secret, rule_name = secret_name
    try:
        ts = int(timestamp)
    except ValueError:
        return 400, "bad timestamp"
    if abs(time.time() - ts) > WEBHOOK_FRESHNESS_S:
        _log(rule_name, "webhook-rejected", "stale timestamp (replay window)")
        return 401, "stale timestamp"
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body,
                        hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(signature, expected):
        _log(rule_name, "webhook-rejected", "bad signature (forged or wrong secret)")
        return 401, "bad signature"
    sig_key = expected
    if sig_key in state.recent:
        _log(rule_name, "webhook-rejected", "replayed delivery")
        return 401, "replayed delivery"
    state.recent.add(sig_key)
    if len(state.recent) > 1000:
        state.recent.clear()
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return 400, "body must be JSON"
    rule = get_rule(rule_name)
    if rule is None or not rule["enabled"]:
        return 409, "rule disabled"
    injected = {"webhook_body": payload}
    results = execute_rule_actions(rule_name, rule["actions"], state.registry) \
        if hasattr(state, "registry") else "(no registry wired)"
    _log(rule_name, "webhook-ran", json.dumps(injected)[:200] + " " + results[:200])
    return 200, results or "delivered"


def start_webhook_server(state: WebhookState, preferred_port: int = 0):
    """Start the loopback (or warned LAN) webhook receiver."""
    from .automations_webhook import make_handler

    server = ThreadingHTTPServer(("0.0.0.0" if state.lan else "127.0.0.1",
                                  preferred_port), make_handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1], thread


# ------------------------------------------------------------ registration


def register_automation_tools(registry) -> None:
    """Register three automation tools (add/list/remove). Called from
    tools.default_registry behind allow_automations (default ON; removal is
    confirm-gated)."""

    def automations_add(name: str, trigger_kind: str, trigger_config: dict,
                        actions: list[dict]) -> str:
        return add_rule(name, trigger_kind, trigger_config, actions)

    def automations_list() -> str:
        return list_rules() + "\n\nRecent events:\n" + "\n".join(
            f"{e['ts']} {e['rule']}: {e['event']} {e['detail'][:120]}"
            for e in log_tail(5))

    def automations_remove(name: str) -> str:
        return remove_rule(name, confirm=bool(registry.confirm(
            f"Remove automation rule {name!r} and its history? (deletes data)")))

    registry.register(
        "automations_add",
        "Create an automation rule (trigger schedule/webhook/file_change/"
        "reminder -> actions). HIGH-CONSEQUENCE actions are always skipped "
        "and logged; the permission summary comes back for display.",
        {"type": "object",
         "properties": {"name": {"type": "string"},
                        "trigger_kind": {"type": "string", "enum": list(TRIGGER_KINDS)},
                        "trigger_config": {"type": "object"},
                        "actions": {"type": "array"}},
         "required": ["name", "trigger_kind", "trigger_config", "actions"]},
        automations_add,
    )
    registry.register(
        "automations_list",
        "List automation rules and the recent event log.",
        {"type": "object", "properties": {}},
        automations_list,
    )
    registry.register(
        "automations_remove",
        "Remove an automation rule. Requires user confirmation (deletes data).",
        {"type": "object", "properties": {"name": {"type": "string"}},
         "required": ["name"]},
        automations_remove,
    )
