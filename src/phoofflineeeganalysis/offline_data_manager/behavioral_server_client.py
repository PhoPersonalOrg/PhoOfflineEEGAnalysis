"""LAN client for pho-behavioral-server index, search, media Range, and viewport tiles."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def behavioral_server_url() -> Optional[str]:
    raw = os.environ.get("PHO_BEHAVIORAL_SERVER_URL", "").strip()
    return raw.rstrip("/") if raw else None


def behavioral_server_token() -> str:
    return os.environ.get("PHO_BEHAVIORAL_SERVER_TOKEN", "").strip()


class BehavioralServerClient:
    def __init__(self, base_url: Optional[str] = None, *, token: Optional[str] = None, timeout: float = 30.0):
        self.base_url = (base_url or behavioral_server_url() or "").rstrip("/")
        self.token = token if token is not None else behavioral_server_token()
        self.timeout = float(timeout)

    def _headers(self, accept: str = "application/json") -> Dict[str, str]:
        headers = {"Accept": accept}
        if self.token:
            headers["X-Pho-Token"] = self.token
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def get_json(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        url = self.base_url + path
        if params:
            url += "?" + urlencode({k: v for k, v in params.items() if v is not None})
        req = Request(url, headers=self._headers())
        with urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def search(self, q: str = "", *, t0: Optional[float] = None, t1: Optional[float] = None, limit: int = 100) -> Dict[str, Any]:
        return self.get_json("/v1/search", {"q": q, "t0": t0, "t1": t1, "limit": limit})

    def list_sessions(self, **params: Any) -> Dict[str, Any]:
        return self.get_json("/v1/sessions", params)

    def overview(self, t0: float, t1: float, tracks: Optional[str] = None) -> Dict[str, Any]:
        return self.get_json("/v1/overview", {"t0": t0, "t1": t1, "tracks": tracks})

    def media_bytes(self, media_id: str, *, start: int = 0, end: Optional[int] = None) -> bytes:
        headers = self._headers("application/octet-stream")
        if end is None:
            headers["Range"] = f"bytes={int(start)}-"
        else:
            headers["Range"] = f"bytes={int(start)}-{int(end)}"
        req = Request(self.base_url + f"/v1/media/{media_id}", headers=headers)
        with urlopen(req, timeout=self.timeout) as resp:
            return resp.read()


def search_if_configured(q: str = "", **kwargs: Any) -> Optional[Dict[str, Any]]:
    """Return LAN search results when ``PHO_BEHAVIORAL_SERVER_URL`` is set; otherwise ``None``."""
    if not behavioral_server_url():
        return None
    return BehavioralServerClient().search(q, **kwargs)
