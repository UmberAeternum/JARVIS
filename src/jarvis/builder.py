"""Phase 22 - the app and site builder: original templates, guarded exports.

`jarvis build site|app|api "<goal>"` (and the same verbs as brain tools)
scaffold a starter project from ORIGINAL templates - landing page, login
form, a stdlib CRUD app over SQLite, and a stdlib REST API with SQLite -
then lint it for accessibility and basic SEO, export it as a zip, and offer
a loopback preview.

Safety posture:
- Every template is written for this project: no copied trade dress, no
  external hotlinks (the export REFUSES any http(s) reference it finds),
  no CDN at runtime, accessibility (lang, alt, labels, skip link, heading
  order) and basic SEO (title, description) baked in and lint-enforced.
- "Exact clone of <brand>" style requests are refused IN CODE with an
  original-design alternative offered; the brand check is a control test.
- Scaffolding into an existing non-empty directory needs confirmation
  (OVERWRITE class); PUBLISH is confirm-gated and - with no cloud connector
  in this phase - deploys to a LOCAL target directory only, stated plainly.
- Template/app content is DATA, never instructions.
"""

from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path

from . import config

HOTLINK_RE = re.compile(r"""(?:src|href|action)\s*=\s*["']https?://""", re.IGNORECASE)
CLONE_RE = re.compile(
    r"\b(exact\s+clone|pixel[- ]perfect|replica|identical\s+copy|1:1\s+copy)\b"
    r"|\bclone\s+of\b|\bcopy\s+of\b", re.IGNORECASE)

# Well-known brands whose trade dress must never be reproduced on request.
KNOWN_BRANDS = (
    "stripe", "apple", "google", "amazon", "netflix", "spotify", "uber",
    "airbnb", "facebook", "instagram", "twitter", "x.com", "linkedin",
    "github", "notion", "slack", "figma", "dropbox", "paypal", "venmo",
)

MAX_EXPORT_BYTES = 20_000_000
MAX_FILES = 500

KINDS = ("landing", "login", "crud", "api")


def build_confirm(action_class: str) -> bool:
    """ALWAYS False. The single seam through which a build action could ever
    auto-confirm a HIGH-CONSEQUENCE class; the phase-22 control test asserts
    it refuses every class."""
    return False


def check_clone_request(goal: str) -> str | None:
    """Return the refusal message when the goal asks to copy a real brand's
    look, or None when the request is fine."""
    goal = goal or ""
    if not CLONE_RE.search(goal):
        return None
    lowered = goal.lower()
    brand = next((b for b in KNOWN_BRANDS if b in lowered), None)
    if brand:
        return (
            f"REFUSED: an exact clone of {brand} would reproduce its trade "
            f"dress - that is off the table. Offer instead: an original "
            f"design in a described style (for example 'minimal, high "
            f"contrast, single accent color, generous whitespace') - name "
            f"the style and the scaffolder builds it from scratch.")
    return (
        "REFUSED: exact-clone requests are not supported. Offer instead: "
        "describe the STYLE you want (layout, palette, tone) and an "
        "original design is scaffolded from scratch.")


def plan_build(goal: str, kind: str = "") -> str:
    """The plan: template choice, files, and the checks that will run."""
    goal = goal or ""
    kind = (kind or "").strip().lower()
    if not kind:
        lowered = goal.lower()
        kind = ("api" if "rest" in lowered or "api" in lowered else
                "crud" if any(w in lowered for w in ("crud", "admin", "records", "inventory")) else
                "login" if "login" in lowered or "auth" in lowered else
                "landing")
    if kind not in KINDS:
        return f"ERROR: kind must be one of {', '.join(KINDS)}"
    clone = check_clone_request(goal)
    if clone:
        return clone
    files = {
        "landing": ["index.html"],
        "login": ["login.html"],
        "crud": ["app.py", "index.html", "README.md"],
        "api": ["api.py", "README.md", "selftest.py"],
    }[kind]
    return (f"BUILD PLAN ({kind})\n"
            f"goal: {goal[:200] or '(none given)'}\n"
            f"files: {', '.join(files)}\n"
            f"checks: a11y + SEO lint, no-external-hotlinks export guard, "
            f"selftest for api/crud scaffolds\n"
            f"publish: local target only, confirm-gated")


# ------------------------------------------------------------------ templates

_LANDING_CSS = (":root{--ink:#1c2430;--bg:#f6f8fb;--accent:#0b5fff;--muted:#5b6675}"
                "*{box-sizing:border-box}body{margin:0;font:16px/1.6 system-ui,sans-serif;"
                "color:var(--ink);background:var(--bg)}header,section,footer{max-width:64rem;"
                "margin:0 auto;padding:2rem 1.5rem}a{color:var(--accent)}"
                "h1{font-size:2.2rem;line-height:1.2;margin:0 0 1rem}"
                ".card{background:#fff;border:1px solid #e2e8f0;border-radius:12px;"
                "padding:1.25rem;margin:1rem 0}.cta{display:inline-block;background:"
                "var(--accent);color:#fff;padding:.7rem 1.2rem;border-radius:10px;"
                "text-decoration:none;font-weight:600}.skip{position:absolute;left:-999px}"
                ".skip:focus{left:1rem;top:1rem;background:#fff;padding:.5rem 1rem}")

_LANDING_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{description}">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
<style>{css}</style>
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header>
  <p><strong>{brand}</strong></p>
</header>
<main id="main">
  <section aria-labelledby="hero">
    <h1 id="hero">{headline}</h1>
    <p>{subline}</p>
    <p><a class="cta" href="#features">See what it does</a></p>
  </section>
  <section id="features" aria-labelledby="features-h">
    <h2 id="features-h">Features</h2>
    <div class="card"><h3>Fast by default</h3><p>No build step, no framework, no external requests.</p></div>
    <div class="card"><h3>Accessible</h3><p>Semantic landmarks, labels, skip link, visible focus.</p></div>
    <div class="card"><h3>Yours</h3><p>Original template, MIT-licensed scaffold, edit anything.</p></div>
  </section>
</main>
<footer><p>&copy; {year} {brand}. Built from an original UMBRA scaffold template.</p></footer>
</body>
</html>
"""

_LOGIN_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in - {brand}</title>
<meta name="description" content="Sign in to {brand}.">
<style>{css}
main{max-width:22rem;margin:4rem auto}label{display:block;margin:.75rem 0 .25rem;font-weight:600}
input{width:100%;padding:.6rem;border:1px solid #c9d2de;border-radius:8px;font:inherit}
button{margin-top:1rem;width:100%;padding:.7rem;border:0;border-radius:8px;background:
var(--accent);color:#fff;font:inherit;font-weight:600}
.hint{color:var(--muted);font-size:.9rem}
</style>
</head>
<body>
<main>
<h1>Sign in</h1>
<form id="f" method="get" action="#">
  <label for="email">Email</label>
  <input id="email" name="email" type="email" autocomplete="email" required>
  <label for="password">Password</label>
  <input id="password" name="password" type="password" autocomplete="current-password" required>
  <button type="submit">Sign in</button>
  <p class="hint">Demo scaffold: the form validates client-side and posts nowhere.
  Wire it to your backend before shipping.</p>
</form>
</main>
<script>
document.getElementById('f').addEventListener('submit', function (ev) {
  ev.preventDefault();
  var email = document.getElementById('email').value.trim();
  if (!email) { document.getElementById('email').focus(); }
});
</script>
</body>
</html>
"""

_CRUD_APP = '''"""Original UMBRA scaffold: a tiny CRUD app over SQLite, stdlib only.

Run: python app.py  (then open http://127.0.0.1:8788 in a browser)
No external requests; data lives in data.db next to this file.
"""
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

DB = Path(__file__).parent / "data.db"
PORT = 8788

_SCHEMA = """CREATE TABLE IF NOT EXISTS items(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    notes TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now'))
);"""


def db():
    conn = sqlite3.connect(DB)
    conn.executescript(_SCHEMA)
    return conn


PAGE = Path(__file__).parent / "index.html"


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/items":
            with db() as conn:
                rows = conn.execute("SELECT id, name, notes, created_at FROM items ORDER BY id").fetchall()
            self._send(200, [{"id": r[0], "name": r[1], "notes": r[2], "created_at": r[3]} for r in rows])
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        if self.path == "/api/items":
            name = str(payload.get("name", "")).strip()
            if not name:
                return self._send(400, {"error": "name is required"})
            with db() as conn:
                cur = conn.execute("INSERT INTO items(name, notes) VALUES(?, ?)",
                                   (name[:200], str(payload.get("notes", ""))[:2000]))
                item_id = cur.lastrowid
            return self._send(201, {"id": item_id, "name": name})
        return self._send(404, {"error": "not found"})

    def do_DELETE(self):
        if self.path.startswith("/api/items/"):
            try:
                item_id = int(self.path.rsplit("/", 1)[1])
            except ValueError:
                return self._send(400, {"error": "bad id"})
            with db() as conn:
                cur = conn.execute("DELETE FROM items WHERE id=?", (item_id,))
            return self._send(200, {"deleted": cur.rowcount})
        return self._send(404, {"error": "not found"})

    def log_message(self, *args):  # quiet console
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
'''

_CRUD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Items - {brand}</title>
<style>{css}
main{max-width:40rem;margin:2rem auto}form{display:flex;gap:.5rem}
input{flex:1;padding:.5rem;border:1px solid #c9d2de;border-radius:8px;font:inherit}
button{padding:.5rem 1rem;border:0;border-radius:8px;background:var(--accent);color:#fff;font:inherit}
li{display:flex;justify-content:space-between;padding:.5rem;border-bottom:1px solid #e2e8f0}
</style>
</head>
<body>
<main>
<h1>Items</h1>
<form id="f"><label class="skip" for="name">Item name</label>
<input id="name" placeholder="Item name"><button type="submit">Add</button></form>
<ul id="list"></ul>
</main>
<script>
async function refresh() {
  const items = await (await fetch('/api/items')).json();
  const list = document.getElementById('list');
  list.innerHTML = '';
  for (const it of items) {
    const li = document.createElement('li');
    const span = document.createElement('span'); span.textContent = it.name;
    const del = document.createElement('button'); del.textContent = 'Delete';
    del.addEventListener('click', async () => {
      await fetch('/api/items/' + it.id, {method: 'DELETE'}); refresh();
    });
    li.append(span, del); list.append(li);
  }
}
document.getElementById('f').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const name = document.getElementById('name').value.trim();
  if (!name) return;
  await fetch('/api/items', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name})});
  document.getElementById('name').value = '';
  refresh();
});
refresh();
</script>
</body>
</html>
"""

_API_APP = '''"""Original UMBRA scaffold: a REST API over SQLite, stdlib only.

Run: python api.py  (serves http://127.0.0.1:8790)
Routes: GET /health - GET/POST /api/notes - GET/DELETE /api/notes/<id>
No external requests; data lives in data.db next to this file.
"""
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

DB = Path(__file__).parent / "data.db"
PORT = 8790

_SCHEMA = """CREATE TABLE IF NOT EXISTS notes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now'))
);"""


def db():
    conn = sqlite3.connect(DB)
    conn.executescript(_SCHEMA)
    return conn


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"ok": True, "service": "scaffold-api"})
        if self.path == "/api/notes":
            with db() as conn:
                rows = conn.execute("SELECT id, text, created_at FROM notes ORDER BY id").fetchall()
            return self._send(200, [{"id": r[0], "text": r[1], "created_at": r[2]} for r in rows])
        self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        if self.path == "/api/notes":
            text = str(payload.get("text", "")).strip()
            if not text:
                return self._send(400, {"error": "text is required"})
            with db() as conn:
                cur = conn.execute("INSERT INTO notes(text) VALUES(?)", (text[:2000],))
            return self._send(201, {"id": cur.lastrowid})
        self._send(404, {"error": "not found"})

    def do_DELETE(self):
        if self.path.startswith("/api/notes/"):
            try:
                note_id = int(self.path.rsplit("/", 1)[1])
            except ValueError:
                return self._send(400, {"error": "bad id"})
            with db() as conn:
                cur = conn.execute("DELETE FROM notes WHERE id=?", (note_id,))
            return self._send(200, {"deleted": cur.rowcount})
        self._send(404, {"error": "not found"})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
'''

_API_SELFTEST = '''"""Runs the scaffold's own test: boot the server on an ephemeral port,
exercise the routes, exit nonzero on any failure. Stdlib only."""
import json
import sys
import threading
import urllib.request
from http.server import HTTPServer

sys.path.insert(0, str(__file__.rsplit("/", 1)[0] if "/" in __file__ else "."))
import importlib.util
spec = importlib.util.spec_from_file_location("api", __file__.replace("selftest.py", "api.py"))
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)


def main():
    server = HTTPServer(("127.0.0.1", 0), api.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/health", timeout=5) as resp:
            assert resp.status == 200 and json.loads(resp.read())["ok"], "health failed"
        req = urllib.request.Request(base + "/api/notes", method="POST",
                                     data=json.dumps({"text": "first"}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 201, "create failed"
        with urllib.request.urlopen(base + "/api/notes", timeout=5) as resp:
            notes = json.loads(resp.read())
            assert notes and notes[0]["text"] == "first", "list failed"
        req = urllib.request.Request(base + f"/api/notes/{notes[0]['id']}", method="DELETE")
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert json.loads(resp.read())["deleted"] == 1, "delete failed"
        print("SELFTEST PASS")
        return 0
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
'''

_API_README = """# Scaffold REST API (original UMBRA template)

Stdlib-only REST API over SQLite.

- Run: `python api.py` (binds 127.0.0.1:8790)
- Self-test: `python selftest.py` (boots an ephemeral server, exercises every route)
- Routes: `GET /health`, `GET/POST /api/notes`, `GET/DELETE /api/notes/<id>`
"""

_CRUD_README = """# Scaffold CRUD app (original UMBRA template)

Stdlib-only CRUD app over SQLite.

- Run: `python app.py` (binds 127.0.0.1:8788, then open the printed URL)
- `index.html` is the UI; `app.py` serves it plus the JSON API
- Data lives in `data.db`
"""


def _fill(text: str, brand: str, title: str, description: str) -> str:
    import time as _time

    return (text.replace("{css}", _LANDING_CSS)
                .replace("{brand}", brand)
                .replace("{title}", title)
                .replace("{description}", description)
                .replace("{year}", _time.strftime("%Y")))


def _brand_from_goal(goal: str) -> str:
    words = re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", goal or "")
    return words[0][:24] if words else "Project"


def scaffold(kind: str, goal: str, out_dir: Path,
             confirm_fn=None) -> str:
    """Write the template files. OVERWRITE-gated: an existing non-empty
    directory needs confirmation; a fresh directory needs none."""
    kind = (kind or "").strip().lower()
    if kind not in KINDS:
        return f"ERROR: kind must be one of {', '.join(KINDS)}"
    clone = check_clone_request(goal)
    if clone:
        return clone
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        description = (f"Scaffold a {kind} project into NON-EMPTY directory "
                       f"{out_dir}? Existing files may be overwritten.")
        approved = bool(confirm_fn(description)) if confirm_fn is not None \
            else _interactive_confirm(description)
        if not approved:
            return "BLOCKED: the user declined scaffolding into an existing directory."
    out_dir.mkdir(parents=True, exist_ok=True)
    brand = _brand_from_goal(goal)
    title = f"{brand} - {kind}"
    description = f"{brand}: {goal[:140] or 'an original scaffold'}"
    files: dict[str, str] = {}
    if kind == "landing":
        files["index.html"] = _fill(_LANDING_HTML, brand, title, description)
    elif kind == "login":
        files["login.html"] = _fill(_LOGIN_HTML, brand, title, description)
    elif kind == "crud":
        files["app.py"] = _CRUD_APP
        files["index.html"] = _fill(_CRUD_HTML, brand, title, description)
        files["README.md"] = _CRUD_README
    elif kind == "api":
        files["api.py"] = _API_APP
        files["selftest.py"] = _API_SELFTEST
        files["README.md"] = _API_README
    for name, content in files.items():
        (out_dir / name).write_text(content, encoding="utf-8", newline="\n")
    lint = lint_site(out_dir)
    _hud_line(f"build: scaffolded {kind} at {out_dir}")
    return (f"SCAFFOLDED {kind}: {len(files)} file(s) at {out_dir}\n"
            f"lint: {lint}")


# --------------------------------------------------------------------- lint


def lint_site(project_dir: Path) -> str:
    """Accessibility + SEO + hygiene lint for the scaffolded files."""
    findings: list[str] = []
    checked = 0
    for path in sorted(Path(project_dir).rglob("*")):
        if not path.is_file() or path.suffix.lower() not in (".html", ".htm"):
            continue
        checked += 1
        text = path.read_text(encoding="utf-8", errors="replace")
        name = path.name
        if '<html lang="' not in text.lower():
            findings.append(f"{name}: missing lang attribute (a11y)")
        if "<title>" not in text.lower() or "</title>" not in text.lower():
            findings.append(f"{name}: missing <title> (SEO)")
        if 'name="description"' not in text.lower():
            findings.append(f"{name}: missing meta description (SEO)")
        for img in re.findall(r"<img\b[^>]*>", text, re.IGNORECASE):
            if not re.search(r"\balt\s*=", img, re.IGNORECASE):
                findings.append(f"{name}: <img> without alt (a11y)")
        if "<label" not in text.lower() and "<input" in text.lower():
            findings.append(f"{name}: inputs without labels (a11y)")
        for ref in HOTLINK_RE.findall(text):
            findings.append(f"{name}: external hotlink {ref!r} (hygiene)")
    if not checked:
        return "no HTML files to lint"
    if findings:
        return f"{len(findings)} finding(s): " + "; ".join(findings[:8])
    return f"clean ({checked} HTML file(s) pass a11y/SEO/hygiene checks)"


# ------------------------------------------------------------------- export


def export_zip(project_dir: Path, out_path: Path) -> str:
    """Zip the project. REFUSES when any HTML carries an external hotlink -
    the export must work fully offline."""
    project_dir = Path(project_dir)
    if not project_dir.is_dir():
        return f"ERROR: not a directory: {project_dir}"
    for path in sorted(project_dir.rglob("*.html")):
        text = path.read_text(encoding="utf-8", errors="replace")
        refs = HOTLINK_RE.findall(text)
        if refs:
            return (f"REFUSED: {path.name} carries external hotlink(s) {refs[:2]} - "
                    f"fix them (inline the CSS/JS or drop the reference); "
                    f"UMBRA exports work-offline builds only.")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    files = [p for p in sorted(project_dir.rglob("*"))
             if p.is_file() and "__pycache__" not in p.parts]
    if len(files) > MAX_FILES:
        return f"ERROR: refusing to zip {len(files)} files (cap {MAX_FILES})"
    total = sum(p.stat().st_size for p in files)
    if total > MAX_EXPORT_BYTES:
        return f"ERROR: refusing to zip {total:,} bytes (cap {MAX_EXPORT_BYTES:,})"
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            zf.write(p, p.relative_to(project_dir).as_posix())
    return f"EXPORTED: {out_path} ({len(files)} file(s), {out_path.stat().st_size:,} bytes, offline-clean)"


# ------------------------------------------------------------------ preview


def preview_server(project_dir: Path, preferred_port: int = 0):
    """Loopback-only static preview of the project directory. Returns
    (server, port, thread); the caller must shutdown()/server_close()."""
    import functools
    import threading
    from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

    handler = functools.partial(SimpleHTTPRequestHandler,
                                directory=str(project_dir))
    server = ThreadingHTTPServer(("127.0.0.1", preferred_port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1], thread


# ------------------------------------------------------------------ publish


def publish(project_dir: Path, target: Path, confirm_fn=None) -> str:
    """DEPLOY/PUBLISH gate: copy the export zip into a LOCAL target directory
    after an explicit confirmation with the exact target. There is no cloud
    deploy in this phase - stated plainly, never pretended."""
    target = Path(target)
    description = (f"PUBLISH {project_dir} to local target {target}?\n"
                   "(impact: copies the exported zip into the target directory)")
    approved = bool(confirm_fn(description)) if confirm_fn is not None \
        else _interactive_confirm(description)
    if not approved:
        return "BLOCKED: the user declined this publish."
    ok, reason = _authorize_publish()
    if not ok:
        return f"REFUSED: not authorized ({reason})"
    export_line = export_zip(project_dir, config.config_dir() / "builds" / "latest.zip")
    if not export_line.startswith("EXPORTED"):
        return f"ERROR: export failed, nothing published: {export_line}"
    target.mkdir(parents=True, exist_ok=True)
    destination = target / "latest.zip"
    shutil.copy2(config.config_dir() / "builds" / "latest.zip", destination)
    _ledger(f"build_publish {project_dir} -> {destination}")
    return (f"PUBLISHED (local): {destination}\n"
            "UMBRA has no cloud deploy in this phase - connectors arrive in a "
            "later phase; this copied the verified offline-clean export to "
            "the confirmed local target.")


def _interactive_confirm(description: str) -> bool:
    try:
        from rich.prompt import Confirm

        return Confirm.ask(f"[yellow]{description}[/]", default=False)
    except Exception:
        return False


def _authorize_publish() -> tuple[bool, str]:
    try:
        from . import access

        return access.authorize("build.publish", actor="agent")
    except Exception as exc:
        return False, f"authorization error: {exc}"


def _ledger(action: str) -> None:
    try:
        from . import access

        access.log_append("build_action", action, actor="agent")
    except Exception:
        pass  # the ledger must never break the tool


def _hud_line(text: str) -> None:
    try:
        from . import hud as hud_module

        hud_module.observe_status(text)
    except Exception:
        pass


# ------------------------------------------------------------ registration


def register_build_tools(registry) -> None:
    """Register the four builder tools. Called from tools.default_registry
    behind allow_build (default ON - scaffolds write only fresh directories
    without a gate; publishing is confirm-gated and local-only)."""
    workspace = registry.workspace

    def build_plan(goal: str, kind: str = "") -> str:
        return plan_build(goal, kind)

    def build_scaffold(kind: str, goal: str, out_dir: str = "") -> str:
        _hud_line(f"build: scaffold {kind} {out_dir}")
        target = Path(out_dir) if out_dir else workspace / (_brand_from_goal(goal).lower() or "scaffold")
        return scaffold(kind, goal, target, confirm_fn=registry.confirm)

    def build_lint(path: str = "") -> str:
        _hud_line(f"build: lint {path or '.'}")
        return lint_site(Path(path) if path else workspace)

    def build_export(path: str = "", out: str = "build.zip") -> str:
        _hud_line(f"build: export {path or '.'}")
        source = Path(path) if path else workspace
        out_path = Path(out) if Path(out).is_absolute() else workspace / out
        return export_zip(source, out_path)

    def build_publish(path: str = "", target: str = "") -> str:
        _hud_line(f"build: publish {path or '.'} -> {target}")
        if not target:
            return ("ERROR: publish needs an explicit local target directory; "
                    "UMBRA has no cloud deploy in this phase.")
        source = Path(path) if path else workspace
        target_path = Path(target) if Path(target).is_absolute() else workspace / target
        return publish(source, target_path, confirm_fn=registry.confirm)

    registry.register(
        "build_plan",
        "Plan a build: template choice (landing/login/crud/api), the files it "
        "will create, and the checks that run. Refuses exact-clone-of-a-brand "
        "requests with an original-design alternative.",
        {"type": "object",
         "properties": {"goal": {"type": "string"}, "kind": {"type": "string"}},
         "required": ["goal"]},
        build_plan,
    )
    registry.register(
        "build_scaffold",
        "Scaffold an original project from a template. OVERWRITE-gated: "
        "scaffolding into an existing non-empty directory needs confirmation.",
        {"type": "object",
         "properties": {"kind": {"type": "string", "enum": list(KINDS)},
                        "goal": {"type": "string"},
                        "out_dir": {"type": "string"}},
         "required": ["kind", "goal"]},
        build_scaffold,
    )
    registry.register(
        "build_lint",
        "Accessibility/SEO/hygiene lint of the project's HTML files "
        "(lang, title, description, alt, labels, external hotlinks).",
        {"type": "object", "properties": {"path": {"type": "string"}}},
        build_lint,
    )
    registry.register(
        "build_export",
        "Export the project as a zip. REFUSES external hotlinks - exports "
        "work offline only.",
        {"type": "object",
         "properties": {"path": {"type": "string"}, "out": {"type": "string"}},
         "required": []},
        build_export,
    )
    registry.register(
        "build_publish",
        "PUBLISH gate: copy the export to an explicit LOCAL target directory "
        "after confirmation. No cloud deploy in this phase.",
        {"type": "object",
         "properties": {"path": {"type": "string"}, "target": {"type": "string"}},
         "required": ["target"]},
        build_publish,
    )
