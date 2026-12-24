from __future__ import annotations

from phoofflineeeganalysis.offline_data_manager.behavioral_server_client import search_if_configured, behavioral_server_url


def test_search_if_configured_returns_none_without_url(monkeypatch):
    monkeypatch.delenv("PHO_BEHAVIORAL_SERVER_URL", raising=False)
    assert behavioral_server_url() is None
    assert behavioral_server_url(default=True) == "http://127.0.0.1:8770"
    assert search_if_configured("recording") is None
