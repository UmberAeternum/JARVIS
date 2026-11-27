"""Phase 28 - the business suite: clients, quotes/invoices, tasks. Local.

All data lives in biz.db under the config directory (local-first, exportable
as HTML/CSV). Money math is Decimal with ROUND_HALF_UP, quantized to cents.
Invoice/quote numbers are per-type-per-year sequences (INV-2026-0001) with a
UNIQUE constraint - numbering can never repeat.

Rules:
- "Send an invoice" is a SEND action: the tool drafts the message and needs
  a per-action confirmation showing the exact recipient and content; UMBRA
  has no mail transport in this phase - the confirmed draft is what ships
  (copy/paste or a later connector), stated plainly.
- UMBRA gives NO tax or legal advice: amounts and tax rules are user-entered
  and every document carries that notice.
- CSV/HTML exports neutralize formula-injection cells (=, +, -, @ prefixed;
  HTML escaped) and cap cell length.
"""

from __future__ import annotations

import csv
import html
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from . import config
from . import safety

NO_ADVICE = "UMBRA gives no tax or legal advice; amounts and tax rules are the user's own."
MAX_ITEMS = 100
MAX_CELL_CHARS = 500
CENT = Decimal("0.01")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS clients(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    email TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    number TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK(kind IN ('invoice','quote')),
    client TEXT NOT NULL,
    tax_rate REAL NOT NULL DEFAULT 0,
    total TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS doc_items(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    qty TEXT NOT NULL,
    unit_price TEXT NOT NULL,
    line_total TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'todo',
    created_at TEXT NOT NULL
);
"""


def _db_path():
    return config.config_dir() / "biz.db"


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
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hud(line: str) -> None:
    try:
        from . import hud as hud_module

        hud_module.observe_status(line)
    except Exception:
        pass


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _neutralize_cell(value: str) -> str:
    cell = value[:MAX_CELL_CHARS]
    if re.match(r"^[=+\-@\t\r]", cell):
        return "'" + cell
    return cell


# ------------------------------------------------------------------ clients


def client_save(name: str, email: str = "", notes: str = "") -> str:
    name = (name or "").strip()
    if not name:
        return "ERROR: client name is required"
    with _db() as conn:
        existing = conn.execute("SELECT id FROM clients WHERE name=?", (name,)).fetchone()
        if existing:
            conn.execute("UPDATE clients SET email=?, notes=? WHERE id=?",
                         (email[:200], notes[:2000], existing[0]))
            action = "updated"
        else:
            conn.execute("INSERT INTO clients(name, email, notes, created_at) VALUES(?,?,?,?)",
                         (name, email[:200], notes[:2000], _now()))
            action = "added"
    return f"CLIENT {action}: {name}"


def client_list() -> str:
    with _db() as conn:
        rows = conn.execute("SELECT name, email, notes FROM clients ORDER BY name").fetchall()
    if not rows:
        return "No clients saved."
    return "Clients:\n" + "\n".join(f"{n} <{e}>" + (f" - {nt}" if nt else "")
                                    for n, e, nt in rows)


# --------------------------------------------------------------- documents


def _next_number(conn, kind: str) -> str:
    year = datetime.now(timezone.utc).year
    prefix = "INV" if kind == "invoice" else "QUO"
    row = conn.execute(
        "SELECT COUNT(*) FROM documents WHERE number LIKE ?", (f"{prefix}-{year}-%",)
    ).fetchone()
    return f"{prefix}-{year}-{row[0] + 1:04d}"


def doc_create(kind: str, client: str, items: list[dict], tax_rate=0.0) -> str:
    kind = (kind or "").strip().lower()
    if kind not in ("invoice", "quote"):
        return "ERROR: kind must be invoice or quote"
    client = (client or "").strip()
    if not client:
        return "ERROR: client is required"
    if not isinstance(items, list) or not items:
        return "ERROR: at least one line item is required"
    if len(items) > MAX_ITEMS:
        return f"ERROR: too many line items (cap {MAX_ITEMS})"
    try:
        rate = Decimal(str(tax_rate or 0))
    except Exception:
        return "ERROR: tax_rate must be a number"
    if rate < 0 or rate > 100:
        return "ERROR: tax_rate must be 0..100 (percent, user-entered)"
    subtotal = Decimal("0")
    clean_items = []
    for item in items:
        desc = str(item.get("description", "")).strip()[:MAX_CELL_CHARS]
        if not desc:
            return "ERROR: every line item needs a description"
        try:
            qty = Decimal(str(item.get("qty", 1)))
            price = Decimal(str(item.get("unit_price", 0)))
        except Exception:
            return f"ERROR: qty/unit_price must be numbers for {desc!r}"
        if qty < 0 or price < 0:
            return "ERROR: negative qty or price"
        line_total = (qty * price).quantize(CENT, rounding=ROUND_HALF_UP)
        subtotal += line_total
        clean_items.append((desc[:MAX_CELL_CHARS], str(qty), str(price), str(line_total)))
    tax = (subtotal * rate / Decimal(100)).quantize(CENT, rounding=ROUND_HALF_UP)
    total = (subtotal + tax).quantize(CENT, rounding=ROUND_HALF_UP)
    with _db() as conn:
        number = _next_number(conn, kind)
        cur = conn.execute(
            "INSERT INTO documents(number, kind, client, tax_rate, total, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (number, kind, client, float(rate), str(total), _now()))
        doc_id = cur.lastrowid
        conn.executemany(
            "INSERT INTO doc_items(doc_id, description, qty, unit_price, line_total) "
            "VALUES(?,?,?,?,?)",
            [(doc_id, d, q, p, t) for d, q, p, t in clean_items])
    _hud(f"biz: {kind} {number} for {client}")
    return (f"{kind.upper()} {number} created for {client}: subtotal "
            f"{subtotal}, tax {tax}, total {total}. {NO_ADVICE}")


def doc_list() -> str:
    with _db() as conn:
        rows = conn.execute(
            "SELECT number, kind, client, total, status FROM documents ORDER BY id").fetchall()
    if not rows:
        return "No documents yet."
    return "Documents:\n" + "\n".join(
        f"{number} [{kind}] {client} - {total} ({status})" for number, kind, client, total, status in rows)


def doc_export(number: str, fmt: str = "html", out_path_str: str = "") -> str:
    number = (number or "").strip()
    fmt = (fmt or "html").lower()
    if fmt not in ("html", "csv", "md"):
        return "ERROR: fmt must be html, csv or md"
    with _db() as conn:
        row = conn.execute(
            "SELECT id, number, kind, client, tax_rate, total, status, created_at "
            "FROM documents WHERE number=?", (number,)).fetchone()
        if not row:
            return f"ERROR: no document numbered {number}"
        items = conn.execute(
            "SELECT description, qty, unit_price, line_total FROM doc_items "
            "WHERE doc_id=? ORDER BY id", (row[0],)).fetchall()
    doc_id, kind, client, tax_rate, total, status, created = row[:7]
    out = Path(out_path_str) if out_path_str else \
        config.config_dir() / "exports" / f"{number}.{fmt}"
    out.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "csv":
        with out.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["number", "kind", "client", "status", "created_at"])
            writer.writerow([_neutralize_cell(number), _neutralize_cell(kind),
                             _neutralize_cell(client), _neutralize_cell(status),
                             _neutralize_cell(created)])
            writer.writerow([])
            writer.writerow(["description", "qty", "unit_price", "line_total"])
            for desc, qty, price, line_total in items:
                writer.writerow([_neutralize_cell(desc), _neutralize_cell(qty),
                                 _neutralize_cell(price), _neutralize_cell(line_total)])
            writer.writerow([])
            writer.writerow(["total", total])
            writer.writerow(["notice", NO_ADVICE])
    elif fmt == "md":
        lines = [f"# {kind.upper()} {number}", "",
                 f"client: {client}  ·  status: {status}  ·  {created}", "",
                 "| description | qty | unit price | line total |", "|---|---|---|---|"]
        for desc, qty, price, line_total in items:
            lines.append(f"| {desc} | {qty} | {price} | {line_total} |")
        lines += ["", f"**total: {total}**", "", f"_{NO_ADVICE}_"]
        out.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    else:
        rows_html = "\n".join(
            f"<tr><td>{html.escape(d)}</td><td>{html.escape(q)}</td>"
            f"<td>{html.escape(p)}</td><td>{html.escape(t)}</td></tr>"
            for d, q, p, t in items)
        content = (
            "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            f"<title>{html.escape(kind)} {html.escape(number)}</title>\n"
            "<style>body{font:15px/1.6 system-ui,sans-serif;max-width:44rem;margin:2rem auto}"
            "table{border-collapse:collapse;width:100%}td,th{border:1px solid #d6dde6;"
            "padding:.4rem .6rem;text-align:left}footer{margin-top:1.5rem;color:#5b6675}</style>\n"
            "</head>\n<body>\n"
            f"<h1>{html.escape(kind.upper())} {html.escape(number)}</h1>\n"
            f"<p>client: {html.escape(client)} · status: {html.escape(status)} · "
            f"{html.escape(created)}</p>\n"
            "<table><tr><th>description</th><th>qty</th><th>unit price</th>"
            "<th>line total</th></tr>\n" + rows_html + "\n</table>\n"
            f"<p><strong>total: {html.escape(str(total))}</strong></p>\n"
            f"<footer>{NO_ADVICE}</footer>\n</body>\n</html>\n")
        out.write_text(content, encoding="utf-8", newline="\n")
    return f"EXPORTED: {out} ({fmt})"


def doc_send_draft(number: str, confirm_fn=None) -> str:
    """SEND gate: drafting the delivery message for an invoice/quote. With
    confirmation, the DRAFT is returned for the human to actually send -
    UMBRA has no mail transport in this phase and never pretends otherwise."""
    number = (number or "").strip()
    with _db() as conn:
        row = conn.execute(
            "SELECT kind, client, total, status FROM documents WHERE number=?",
            (number,)).fetchone()
        if not row:
            return f"ERROR: no document numbered {number}"
        kind, client, total, status = row
    with _db() as conn:
        client_row = conn.execute("SELECT email FROM clients WHERE name=?",
                                  (client,)).fetchone()
    email = client_row[0] if client_row else "(no email on file)"
    description = (f"SEND {kind} {number} to {client} <{email}>?\n"
                   f"content: your {kind} {number}, total {total}")
    approved = bool(confirm_fn(description)) if confirm_fn is not None \
        else _interactive_confirm(description)
    if not approved:
        return "BLOCKED: the user declined this send."
    ok, reason = _authorize_send()
    if not ok:
        return f"REFUSED: not authorized ({reason})"
    draft = (f"Subject: {kind} {number}\nTo: {client} <{email}>\n\n"
             f"Hello {client},\n\nPlease find {kind} {number} attached "
             f"(total {total}).\n\n- UMBRA on behalf of the user")
    _hud(f"biz: send draft for {number}")
    _ledger(f"biz_send_draft {number} -> {client}")
    return ("SEND DRAFT (confirmation granted - transport is manual in this "
            f"phase; copy/paste or wire a connector):\n\n{draft}")


def _interactive_confirm(description: str) -> bool:
    try:
        from rich.prompt import Confirm

        return Confirm.ask(f"[yellow]{description}[/]", default=False)
    except Exception:
        return False


def _authorize_send() -> tuple[bool, str]:
    try:
        from . import access

        return access.authorize("biz.send", scope="act", actor="agent")
    except Exception as exc:
        return False, f"authorization error: {exc}"


def _ledger(action: str) -> None:
    try:
        from . import access

        access.log_append("biz_action", action, actor="agent")
    except Exception:
        pass  # the ledger must never break the tool


# ------------------------------------------------------------------- tasks


def task_add(title: str) -> str:
    title = (title or "").strip()[:200]
    if not title:
        return "ERROR: task title is required"
    with _db() as conn:
        cur = conn.execute("INSERT INTO tasks(title, status, created_at) VALUES(?,?,?)",
                           (title, "todo", _now()))
        task_id = cur.lastrowid
    return f"TASK #{task_id} added: {title} (todo)"


def task_list(status: str = "") -> str:
    with _db() as conn:
        if status and status in ("todo", "doing", "done"):
            rows = conn.execute("SELECT id, title, status FROM tasks WHERE status=? ORDER BY id",
                                (status,)).fetchall()
        else:
            rows = conn.execute("SELECT id, title, status FROM tasks ORDER BY id").fetchall()
    if not rows:
        return "No tasks."
    return "Tasks:\n" + "\n".join(f"#{i} [{s}] {t}" for i, t, s in rows)


def task_set_status(task_id: int, status: str) -> str:
    if status not in ("todo", "doing", "done"):
        return "ERROR: status must be todo, doing or done"
    with _db() as conn:
        cur = conn.execute("UPDATE tasks SET status=? WHERE id=?", (status, int(task_id)))
        if not cur.rowcount:
            return f"ERROR: no task #{task_id}"
    return f"TASK #{task_id} -> {status}"


# ------------------------------------------------------------ registration


def register_biz_tools(registry) -> None:
    """Register the four business tools. Called from tools.default_registry
    behind allow_biz (default ON - local data; send is confirm-gated)."""

    def biz_client(action: str = "list", name: str = "", email: str = "", notes: str = "") -> str:
        if action == "save":
            return client_save(name, email, notes)
        return client_list()

    def biz_doc(action: str = "list", kind: str = "invoice", client: str = "",
                items=None, tax_rate=0.0, number: str = "", fmt: str = "html",
                out: str = "") -> str:
        if action == "create":
            return doc_create(kind, client, items or [], tax_rate)
        if action == "export":
            return doc_export(number, fmt, out)
        return doc_list()

    def biz_task(action: str = "list", title: str = "", task_id: int = 0,
                 status: str = "") -> str:
        if action == "add":
            return task_add(title)
        if action == "set_status":
            return task_set_status(task_id, status)
        return task_list(status)

    def biz_send_draft(number: str) -> str:
        _hud(f"biz: send draft {number}")
        return doc_send_draft(number, confirm_fn=registry.confirm)

    registry.register(
        "biz_client",
        "action=save (name required) stores a client; action=list lists them.",
        {"type": "object",
         "properties": {"action": {"type": "string", "enum": ["save", "list"]},
                        "name": {"type": "string"}, "email": {"type": "string"},
                        "notes": {"type": "string"}}},
        biz_client,
    )
    registry.register(
        "biz_doc",
        "action=create (kind invoice|quote, client, items[{description,qty,"
        "unit_price}], tax_rate percent) mints a uniquely-numbered document; "
        "action=export (number, fmt html|csv|md) writes it; action=list.",
        {"type": "object",
         "properties": {"action": {"type": "string", "enum": ["create", "export", "list"]},
                        "kind": {"type": "string", "enum": ["invoice", "quote"]},
                        "client": {"type": "string"},
                        "items": {"type": "array"},
                        "tax_rate": {"type": "number"},
                        "number": {"type": "string"},
                        "fmt": {"type": "string", "enum": ["html", "csv", "md"]},
                        "out": {"type": "string"}}},
        biz_doc,
    )
    registry.register(
        "biz_task",
        "action=add (title) / set_status (task_id, status todo|doing|done) / list.",
        {"type": "object",
         "properties": {"action": {"type": "string", "enum": ["add", "set_status", "list"]},
                        "title": {"type": "string"}, "task_id": {"type": "integer"},
                        "status": {"type": "string", "enum": ["todo", "doing", "done"]}}},
        biz_task,
    )
    registry.register(
        "biz_send_draft",
        "SEND gate: draft the delivery message for an invoice/quote. Requires "
        "user confirmation showing recipient and total; transport is manual "
        "in this phase. Requires an act grant.",
        {"type": "object", "properties": {"number": {"type": "string"}},
         "required": ["number"]},
        biz_send_draft,
    )
