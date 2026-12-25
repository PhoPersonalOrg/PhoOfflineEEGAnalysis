"""Demonstrate pho-behavioral-server + pho-behavioral-mcp against PhoOfflineEEGAnalysis stores.

PowerShell, from the PhoOfflineEEGAnalysis repo root:

    powershell -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\launch_behavioral_servers.ps1
    uv run --frozen python scripts/demo_behavioral_servers.py
    uv run --frozen python scripts/demo_behavioral_servers.py --compute --ensure
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from phoofflineeeganalysis.offline_data_manager.behavioral_server_client import BehavioralServerClient

TZ = ZoneInfo("America/Los_Angeles")
MCP_URL = os.environ.get("PHO_BEHAVIORAL_MCP_URL", "http://127.0.0.1:8765/mcp")


def _local_window(day: str) -> tuple[float, float]:
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=TZ)
    end = start + timedelta(days=1) - timedelta(microseconds=1)
    return start.timestamp(), end.timestamp()


def _print_section(title: str) -> None:
    print()
    print(f"== {title} ==")


def _mcp_call(method: str, params: Optional[Dict[str, Any]] = None, *, session_id: Optional[str] = None) -> Dict[str, Any]:
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    req = Request(MCP_URL, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urlopen(req, timeout=60) as resp:
        raw = resp.read().decode("utf-8")
        sid = resp.headers.get("Mcp-Session-Id") or session_id
    if raw.startswith("event:") or "data:" in raw[:20]:
        data_lines = [line[5:].strip() for line in raw.splitlines() if line.startswith("data:")]
        raw = data_lines[-1] if data_lines else raw
    body = json.loads(raw) if raw else {}
    body["_session_id"] = sid
    return body


def _mcp_tool(name: str, arguments: Dict[str, Any], session_id: Optional[str]) -> str:
    result = _mcp_call("tools/call", {"name": name, "arguments": arguments}, session_id=session_id)
    content = ((result.get("result") or {}).get("content") or [])
    texts = [c.get("text", "") for c in content if isinstance(c, dict)]
    if result.get("error"):
        return f"error: {result['error']}"
    return "\n".join(texts) if texts else json.dumps(result.get("result") or result, indent=2)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Query behavioral servers, request compute, and fetch with compute-as-needed")
    parser.add_argument("--day", default="", help="Local YYYY-MM-DD window (default: yesterday)")
    parser.add_argument("--compute", action="store_true", help="Explicitly enqueue a one-day pipeline status job on MCP")
    parser.add_argument("--ensure", action="store_true", help="Ask the data server to compute missing modality products for the window")
    parser.add_argument("--wait", action="store_true", help="Wait for ensure/compute jobs to finish")
    args = parser.parse_args(argv)

    day = args.day or (datetime.now(TZ) - timedelta(days=1)).strftime("%Y-%m-%d")
    t0, t1 = _local_window(day)
    client = BehavioralServerClient()

    _print_section("1. launch / health")
    health = client.health()
    print(json.dumps(health, indent=2))
    print(f"window: {day} ({t0:.0f} .. {t1:.0f})")

    _print_section("2. query existing data")
    modalities = client.list_modalities()
    print("modalities:", ", ".join(m["id"] for m in modalities.get("modalities") or []))
    sessions = client.list_sessions(t0=t0, t1=t1, limit=5)
    print(f"sessions in window: {sessions.get('total')}")
    for rec in sessions.get("sessions") or []:
        print(f"  {rec.get('t_start_local')}  {rec.get('status')}  {rec.get('xdf_filename')}")
    ## END for rec in sessions...
    for category in ("EyeRecordings", "WebcamRecordings", "ScreenRecordings", "InteractionEvents"):
        media = client.list_media(category=category, t0=t0, t1=t1, limit=5)
        print(f"{category}: {media.get('total')} file(s)")
        for rec in media.get("media") or []:
            print(f"  {rec.get('t_start_local')}  {rec.get('filename')}  status={rec.get('analysis_status')}")
        ## END for rec in media rows...
    ## END for category in media categories...
    for modality in ("eye", "behavior", "screen", "interaction"):
        analysis = client.analysis(modality, product="manifest", t0=t0, t1=t1, max_rows=5)
        print(f"{modality} manifests: n={analysis.get('n')} missing={analysis.get('missing_days')}")
    ## END for modality in analysis modalities...

    session_id = None
    try:
        init = _mcp_call("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "pho-demo", "version": "0.1"}})
        session_id = init.get("_session_id")
        _mcp_call("notifications/initialized", {}, session_id=session_id)
        _print_section("2b. MCP query")
        print(_mcp_tool("behavioral_server_info", {}, session_id))
        print(_mcp_tool("media_list", {"category": "EyeRecordings", "start": day, "end": day, "limit": 5}, session_id))
        print(_mcp_tool("analysis_get", {"modality": "eye", "product": "manifest", "start": day, "end": day}, session_id))
    except Exception as exc:
        print(f"MCP query skipped: {exc}")

    if args.compute:
        _print_section("3. explicit compute")
        if session_id is None:
            print("MCP is not reachable; start pho-behavioral-mcp serve")
        else:
            print(_mcp_tool("computations_enqueue", {"kind": "pipeline", "command": "status", "start": day, "end": day}, session_id))

    if args.ensure:
        _print_section("4. query with compute-as-needed")
        for modality in ("eye", "behavior", "screen", "interaction"):
            cov = client.coverage(modality=modality, t0=t0, t1=t1)
            print(f"{modality} ready={cov.get('ready')}")
            if cov.get("ready"):
                analysis = client.analysis(modality, product="intervals", t0=t0, t1=t1, max_rows=5)
                print(f"  existing intervals n={analysis.get('n')}")
                continue
            ensure = client.ensure({"t0": t0, "t1": t1, "modality_products": [{"modality": modality, "products": ["intervals", "timeseries", "manifest"]}]})
            print(f"  ensure status={ensure.get('status')} job_id={ensure.get('job_id')}")
            if args.wait and ensure.get("job_id"):
                job = client.wait_job(str(ensure["job_id"]), timeout_s=3600)
                print(f"  job {job.get('status')} error={job.get('error')}")
                analysis = client.analysis(modality, product="intervals", t0=t0, t1=t1, max_rows=5)
                print(f"  intervals after compute n={analysis.get('n')} missing={analysis.get('missing_days')}")
        ## END for modality in ensure modalities...
        if session_id is not None:
            print(_mcp_tool("analysis_get", {"modality": "interaction", "product": "manifest", "start": day, "end": day, "compute_if_needed": True}, session_id))

    return 0


if __name__ == "__main__":
    sys.exit(main())
