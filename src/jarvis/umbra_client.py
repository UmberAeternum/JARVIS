"""Phase 26 - the stdlib Python client for UMBRA's versioned local API.

Zero dependencies (urllib only). Point it at the loopback API, hold one
scoped token, call health/tools/chat. The token is never printed by the
client; repr shows only a masked hint.
"""

from __future__ import annotations

import json
import urllib.request
from urllib.error import HTTPError, URLError


class UmbraClient:
    """Small, honest client for the /v1 API.

    Example:
        client = UmbraClient("http://127.0.0.1:8775", token="umbra_...")
        client.health()
        client.chat("what is on my plate today?")
    """

    def __init__(self, base_url: str = "http://127.0.0.1:8775", token: str = "",
                 timeout: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def __repr__(self) -> str:  # never leak the token
        masked = (self.token[:6] + "...") if self.token else "(no token)"
        return f"UmbraClient({self.base_url!r}, token={masked!r})"

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        headers = {"X-Umbra-Token": self.token, "User-Agent": "umbra-client/1.0"}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(  # noqa: S310 - local API by design
            self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                return {"status": resp.status,
                        "body": json.loads(resp.read().decode("utf-8", "replace"))}
        except HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8", "replace"))
            except Exception:
                body = {"error": str(exc)}
            return {"status": exc.code, "body": body}
        except URLError as exc:
            return {"status": 0, "body": {"error": f"connection failed: {exc.reason}"}}

    def health(self) -> dict:
        return self._request("GET", "/v1/health")

    def tools(self) -> list[str]:
        result = self._request("GET", "/v1/tools")
        return list(result["body"].get("tools", [])) if result["status"] == 200 else []

    def chat(self, text: str) -> dict:
        return self._request("POST", "/v1/chat", {"text": text})
