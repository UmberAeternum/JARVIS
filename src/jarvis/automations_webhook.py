"""Phase 25 - the webhook receiver for automations (separate module so the
HTTP surface stays small and auditable). Handlers are thin: validate, log,
delegate to automations.webhook_deliver."""

from __future__ import annotations


def make_handler(state):
    from http.server import BaseHTTPRequestHandler

    class Handler(BaseHTTPRequestHandler):
        def _body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(min(length, 25_000))

        def do_POST(self):
            if not self.path.startswith("/hook/"):
                self._reply(404, "not found")
                return
            token = self.path[len("/hook/"):]
            body = self._body()
            signature = self.headers.get("X-Signature") or ""
            timestamp = self.headers.get("X-Timestamp") or ""
            code, message = self._deliver(token, body, signature, timestamp)
            self._reply(code, message)

        def _deliver(self, token, body, signature, timestamp):
            from . import automations

            try:
                return automations.webhook_deliver(state, token, body,
                                                   signature, timestamp)
            except Exception as exc:  # never leak a traceback to the wire
                return 500, "internal error"

        def _reply(self, code: int, message: str) -> None:
            body = (message[:500]).encode("utf-8", "replace")
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # quiet console
            pass

    return Handler
