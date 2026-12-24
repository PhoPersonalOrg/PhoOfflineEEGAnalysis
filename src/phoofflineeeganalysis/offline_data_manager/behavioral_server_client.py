"""LAN client for pho-behavioral-server index, search, media Range, analysis products, and ensure jobs."""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DEFAULT_BEHAVIORAL_SERVER_URL = "http://127.0.0.1:8770"


def behavioral_server_url(*, default: bool = False) -> Optional[str]:
    raw = os.environ.get("PHO_BEHAVIORAL_SERVER_URL", "").strip()
    if raw:
        return raw.rstrip("/")
    if default:
        return DEFAULT_BEHAVIORAL_SERVER_URL
    return None


def behavioral_server_token() -> str:
    return os.environ.get("PHO_BEHAVIORAL_SERVER_TOKEN", "").strip()


class BehavioralServerClient:
    def __init__(self, base_url: Optional[str] = None, *, token: Optional[str] = None, timeout: float = 30.0):
        self.base_url = (base_url or behavioral_server_url(default=True) or "").rstrip("/")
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

    def post_json(self, path: str, payload: Dict[str, Any]) -> Any:
        req = Request(self.base_url + path, data=json.dumps(payload).encode("utf-8"), headers={**self._headers(), "Content-Type": "application/json"}, method="POST")
        with urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def health(self) -> Dict[str, Any]:
        return self.get_json("/v1/health")

    def search(self, q: str = "", *, t0: Optional[float] = None, t1: Optional[float] = None, limit: int = 100) -> Dict[str, Any]:
        return self.get_json("/v1/search", {"q": q, "t0": t0, "t1": t1, "limit": limit})

    def list_sessions(self, **params: Any) -> Dict[str, Any]:
        return self.get_json("/v1/sessions", params)

    def overview(self, t0: float, t1: float, tracks: Optional[str] = None) -> Dict[str, Any]:
        return self.get_json("/v1/overview", {"t0": t0, "t1": t1, "tracks": tracks})

    def list_modalities(self) -> Dict[str, Any]:
        return self.get_json("/v1/modalities")

    def list_media(self, **params: Any) -> Dict[str, Any]:
        return self.get_json("/v1/media", params)

    def media_meta(self, media_id: str) -> Dict[str, Any]:
        return self.get_json(f"/v1/media/{media_id}/meta")

    def analysis(self, modality: str, *, product: str = "intervals", t0: float, t1: float, max_rows: int = 5000) -> Dict[str, Any]:
        return self.get_json("/v1/analysis", {"modality": modality, "product": product, "t0": t0, "t1": t1, "max_rows": max_rows})

    def coverage(self, **params: Any) -> Dict[str, Any]:
        return self.get_json("/v1/coverage", params)

    def ensure(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.post_json("/v1/ensure", payload)

    def job(self, job_id: str) -> Dict[str, Any]:
        return self.get_json(f"/v1/jobs/{job_id}")

    def wait_job(self, job_id: str, *, timeout_s: float = 3600.0, poll_s: float = 1.0) -> Dict[str, Any]:
        deadline = time.time() + float(timeout_s)
        last: Dict[str, Any] = {}
        while time.time() < deadline:
            last = self.job(job_id)
            if last.get("status") in ("succeeded", "failed", "interrupted"):
                return last
            time.sleep(float(poll_s))
        ## END while job running...
        raise TimeoutError(f"job {job_id} still {last.get('status')} after {timeout_s}s")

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
