"""Handoff from the session calendar to pyPhoTimeline offline viewer.

Tries the running offline QLocalServer first; otherwise cold-starts
``main_offline_timeline.py --show-session``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

OFFLINE_TIMELINE_SERVER_NAME = "pypho_timeline_offline"
_COMPUTED_STATUSES = frozenset({"computed", "exported"})
_LAST_SPAWN_MONOTONIC: float = 0.0
_COLD_START_GRACE_SECONDS: float = 15.0

# Sibling repo next to PhoOfflineEEGAnalysis under ACTIVE_DEV
_DEFAULT_PYPHOTIMELINE_ROOT = Path(__file__).resolve().parents[4] / "pyPhoTimeline"


def _to_handoff_time(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    return value


def _prefer_cached_from_status(status: Optional[str], prefer_cached_spectrograms: Optional[bool]) -> bool:
    """Default to preferring cached spectrograms/bundles regardless of catalog status."""
    if prefer_cached_spectrograms is not None:
        return bool(prefer_cached_spectrograms)
    return True


def resolve_interaction_output_root() -> Optional[str]:
    """Interaction-event results root forwarded to the timeline (None if no day outputs exist yet)."""
    try:
        from phoofflineeeganalysis.interaction_events.store import default_interaction_output_root
        root = Path(os.environ.get("PHO_INTERACTION_OUTPUT_ROOT") or default_interaction_output_root())
    except Exception:
        return None
    return str(root.resolve()) if (root / "days").is_dir() else None


def resolve_behavior_output_root() -> Optional[str]:
    """Behavior-video results root forwarded to the timeline so it can add behavior tracks for loaded days (None if not computed yet)."""
    try:
        from phoofflineeeganalysis.behavior_video.store import default_behavior_output_root
        root = Path(os.environ.get("PHO_BEHAVIOR_OUTPUT_ROOT") or default_behavior_output_root())
    except Exception:
        return None
    return str(root.resolve()) if (root / "days").is_dir() else None


def resolve_screen_output_root() -> Optional[str]:
    """Desktop screen-recording results root forwarded to the timeline (None if no day outputs exist yet)."""
    try:
        from phoofflineeeganalysis.screen_recording.store import default_screen_output_root
        root = Path(os.environ.get("PHO_SCREEN_OUTPUT_ROOT") or default_screen_output_root())
    except Exception:
        return None
    return str(root.resolve()) if (root / "days").is_dir() else None


def resolve_eye_output_root() -> Optional[str]:
    """Eye-video pupillometry results root forwarded to the timeline (None if no day outputs exist yet)."""
    try:
        from phoofflineeeganalysis.eye_video.store import default_eye_output_root
        root = Path(os.environ.get("PHO_EYE_OUTPUT_ROOT") or default_eye_output_root())
    except Exception:
        return None
    return str(root.resolve()) if (root / "days").is_dir() else None


def resolve_pyphotimeline_root() -> Path:
    env = os.environ.get("PYPHOTIMELINE_ROOT")
    if env:
        return Path(env).resolve()
    return _DEFAULT_PYPHOTIMELINE_ROOT.resolve()


def resolve_offline_python(pyphotimeline_root: Optional[Path] = None) -> Path:
    root = pyphotimeline_root if pyphotimeline_root is not None else resolve_pyphotimeline_root()
    for name in ("pythonw.exe", "python.exe"):
        venv_py = root / ".venv" / "Scripts" / name
        if venv_py.exists():
            return venv_py
    ## END for name in ("pythonw.exe", "python.exe")...

    venv_py_unix = root / ".venv" / "bin" / "python"
    if venv_py_unix.exists():
        return venv_py_unix
    return Path(sys.executable)


def _caller_is_gui_thread() -> bool:
    """True when this thread owns the ``QApplication`` and may call ``processEvents``."""
    from qtpy.QtCore import QThread
    from qtpy.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return False
    return QThread.currentThread() is app.thread()


def _wait_for_socket_response(sock, timeout_ms: int) -> bool:
    """Wait for response bytes, pumping the Qt event loop so a same-process server can accept."""
    from qtpy.QtWidgets import QApplication

    app = QApplication.instance()
    pump_gui = _caller_is_gui_thread()
    remaining = max(0, int(timeout_ms))
    slice_ms = 50
    while remaining >= 0:
        if sock.bytesAvailable() > 0:
            return True
        if sock.waitForReadyRead(min(slice_ms, max(remaining, 0))):
            return True
        if pump_gui and app is not None:
            app.processEvents()
        if sock.bytesAvailable() > 0:
            return True
        remaining -= slice_ms
        if remaining < 0:
            break
    ## END while remaining >= 0....
    return sock.bytesAvailable() > 0


def _timeline_spawn_log_path() -> Path:
    return Path(tempfile.gettempdir()) / "pypho_timeline_offline.log"


def _is_profile_env_enabled() -> bool:
    return str(os.environ.get("PHO_TIMELINE_PROFILE", "")).strip().lower() in ("1", "true", "yes", "on")


def _handoff_profile_log_path() -> Path:
    return Path(tempfile.gettempdir()) / "pypho_timeline_profile" / "podm_handoff.log"


def _log_handoff_profile(count: int, mode: str, elapsed_ms: float, result: str) -> None:
    if not _is_profile_env_enabled():
        return
    try:
        path = _handoff_profile_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} count={count} mode={mode} elapsed_ms={elapsed_ms:.2f} result={result}\n")
            fh.flush()
    except OSError:
        pass


def _breakaway_was_rejected(exc: BaseException) -> bool:
    """True when Windows refused ``CREATE_BREAKAWAY_FROM_JOB`` (access denied)."""
    if not isinstance(exc, OSError):
        return False
    winerror = getattr(exc, "winerror", None)
    if winerror in (5, 87):
        return True
    return exc.errno in (1, 13)


def _popen_detached(cmd: List[str], *, cwd: str, env: Dict[str, str], stdout_handle: Any) -> subprocess.Popen:
    """Start *cmd* outside the parent console and, on Windows, outside the parent job when allowed.

    ``DETACHED_PROCESS`` is not combined with ``CREATE_NO_WINDOW``: Windows ignores the latter when the former is set,
    and a console-subsystem ``python.exe`` with redirected stdout still opens an empty console.
    Do not pass ``SW_HIDE``. Qt uses the process show command for the first ``QWidget.show()``, which would leave the timeline hidden.
    """
    popen_kwargs: Dict[str, Any] = {"cwd": cwd, "env": env, "stdin": subprocess.DEVNULL, "stdout": stdout_handle, "stderr": subprocess.STDOUT}
    if sys.platform == "win32":
        base_flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        try:
            return subprocess.Popen(cmd, creationflags=base_flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **popen_kwargs)
        except OSError as exc:
            if not _breakaway_was_rejected(exc):
                raise
            return subprocess.Popen(cmd, creationflags=base_flags, **popen_kwargs)
    return subprocess.Popen(cmd, start_new_session=True, **popen_kwargs)


def _build_clean_child_env(pyphotimeline_root: Optional[Path] = None, python_exe: Optional[Path] = None) -> Dict[str, str]:
    """Return a copy of ``os.environ`` scrubbed of parent PyQt5 / venv variables so PyQt6 child launches cleanly."""
    env = dict(os.environ)
    for key in ("QT_API", "PYQTGRAPH_QT_LIB", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH"):
        env.pop(key, None)
    ## END for key in ("QT_API", ...)...

    parent_prefix = str(Path(sys.prefix).resolve()).lower()
    raw_path = env.get("PATH", "")
    kept_parts: List[str] = []
    for part in raw_path.split(os.pathsep):
        if not part:
            continue
        low = part.lower()
        try:
            norm_part = str(Path(part).resolve()).lower()
        except OSError:
            norm_part = low
        if "pyqt5" in low or (parent_prefix and norm_part.startswith(parent_prefix)):
            continue
        kept_parts.append(part)
    ## END for part in raw_path.split(os.pathsep)...

    if python_exe is not None:
        exe_dir = str(Path(python_exe).parent)
        if exe_dir and exe_dir not in kept_parts:
            kept_parts.insert(0, exe_dir)
    elif pyphotimeline_root is not None:
        for rel in (Path(".venv") / "Scripts", Path(".venv") / "bin"):
            cand = pyphotimeline_root / rel
            if cand.exists():
                kept_parts.insert(0, str(cand))
                break
        ## END for rel in (Path(".venv") / "Scripts", Path(".venv") / "bin")...

    env["PATH"] = os.pathsep.join(kept_parts)
    env["PYTHONUNBUFFERED"] = "1"
    return env


def normalize_session_handoff_items(sessions: Sequence[Union[str, Path, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Validate and normalize session records/paths into IPC/CLI handoff dicts."""
    normalized: List[Dict[str, Any]] = []
    seen_resolved = set()
    for item in sessions:
        if isinstance(item, dict):
            raw_path = item.get("xdf_path") or item.get("path")
            if not raw_path:
                raise ValueError("Session record has no xdf_path")
            start = item.get("start", item.get("recording_datetime"))
            end = item.get("end")
            duration_sec = item.get("duration_sec")
            status = item.get("status")
            prefer_cached = item.get("prefer_cached_spectrograms")
            prefer_cached_bundles = item.get("prefer_cached_bundles")
        else:
            raw_path = item
            start = None
            end = None
            duration_sec = None
            status = None
            prefer_cached = None
            prefer_cached_bundles = None

        path = Path(str(raw_path))
        if not path.exists():
            raise FileNotFoundError(f"XDF does not exist: {path}")
        resolved = path.resolve()
        if resolved in seen_resolved:
            continue
        seen_resolved.add(resolved)

        end_val = end
        if end_val is None and start is not None and duration_sec is not None:
            try:
                if isinstance(start, datetime):
                    end_val = start + timedelta(seconds=float(duration_sec))
                else:
                    end_val = float(start) + float(duration_sec)
            except Exception:
                end_val = None

        eff_prefer_cached = _prefer_cached_from_status(status, prefer_cached)
        eff_prefer_bundles = True if prefer_cached_bundles is None else bool(prefer_cached_bundles)
        normalized.append({
            "xdf_path": str(resolved),
            "start": _to_handoff_time(start),
            "end": _to_handoff_time(end_val),
            "prefer_cached_spectrograms": eff_prefer_cached,
            "prefer_cached_bundles": eff_prefer_bundles,
            "status": status,
        })
    ## END for item in sessions...

    return normalized


def _send_local_socket_payload(payload: Dict[str, Any], *, server_name: str = OFFLINE_TIMELINE_SERVER_NAME, timeout_ms: int = 1500) -> Tuple[bool, Optional[bool]]:
    from qtpy.QtNetwork import QLocalSocket

    sock = QLocalSocket()
    sock.connectToServer(server_name)
    if not sock.waitForConnected(timeout_ms):
        return False, None
    sock.write((json.dumps(payload) + "\n").encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(timeout_ms)
    if _wait_for_socket_response(sock, timeout_ms):
        try:
            raw = bytes(sock.readAll()).decode("utf-8", errors="replace").strip()
            if not raw:
                sock.disconnectFromServer()
                return True, True
            line = raw.splitlines()[0]
            resp = json.loads(line)
            sock.disconnectFromServer()
            if "ok" in resp:
                return True, bool(resp.get("ok"))
            return True, True
        except Exception:
            sock.disconnectFromServer()
            return True, True
    sock.disconnectFromServer()
    return True, True


def try_send_show_sessions(sessions: Sequence[Union[str, Path, Dict[str, Any]]], *, mode: str = "append", server_name: str = OFFLINE_TIMELINE_SERVER_NAME, timeout_ms: int = 1500) -> Tuple[bool, Optional[bool]]:
    """Send a batch ``show_sessions`` command to a running offline timeline."""
    serialized: List[Dict[str, Any]] = []
    for item in sessions:
        if isinstance(item, dict):
            raw_p = item.get("xdf_path") or item.get("path")
            if not raw_p:
                continue
            st = item.get("status")
            pc = _prefer_cached_from_status(st, item.get("prefer_cached_spectrograms"))
            pcb = item.get("prefer_cached_bundles")
            serialized.append({
                "xdf_path": str(Path(str(raw_p))),
                "start": _to_handoff_time(item.get("start", item.get("recording_datetime"))),
                "end": _to_handoff_time(item.get("end")),
                "prefer_cached_spectrograms": pc,
                "prefer_cached_bundles": True if pcb is None else bool(pcb),
                "status": st,
            })
        else:
            serialized.append({"xdf_path": str(Path(item)), "prefer_cached_spectrograms": True, "prefer_cached_bundles": True})
    ## END for item in sessions...

    if not serialized:
        return False, False
    payload = {"cmd": "show_sessions", "sessions": serialized, "mode": str(mode or "append").strip().lower(), "behavior_root": resolve_behavior_output_root(), "interaction_root": resolve_interaction_output_root(), "screen_root": resolve_screen_output_root(), "eye_root": resolve_eye_output_root()}
    return _send_local_socket_payload(payload, server_name=server_name, timeout_ms=timeout_ms)


def try_send_show_session(xdf_path: Union[str, Path], start: Any = None, end: Any = None, prefer_cached_spectrograms: Optional[bool] = None, status: Optional[str] = None, timeout_ms: int = 1500, *, mode: str = "append", prefer_cached_bundles: Optional[bool] = None, server_name: str = OFFLINE_TIMELINE_SERVER_NAME) -> Tuple[bool, Optional[bool]]:
    """Attempt show_session against a running offline timeline.

    Returns ``(connected, ok)``:
    - ``(False, None)`` if no server accepted the connection
    - ``(True, True/False)`` if connected; ``ok`` from the ack (True when response missing/unparseable)
    """
    prefer_cached = _prefer_cached_from_status(status, prefer_cached_spectrograms)
    payload = {
        "cmd": "show_session",
        "xdf_path": str(Path(xdf_path)),
        "start": _to_handoff_time(start),
        "end": _to_handoff_time(end),
        "prefer_cached_spectrograms": prefer_cached,
        "prefer_cached_bundles": True if prefer_cached_bundles is None else bool(prefer_cached_bundles),
        "status": status,
        "mode": str(mode or "append").strip().lower(),
        "behavior_root": resolve_behavior_output_root(),
        "interaction_root": resolve_interaction_output_root(),
        "screen_root": resolve_screen_output_root(),
        "eye_root": resolve_eye_output_root(),
    }
    return _send_local_socket_payload(payload, server_name=server_name, timeout_ms=timeout_ms)


def spawn_offline_timeline_sessions(sessions: Sequence[Union[str, Path, Dict[str, Any]]], *, mode: str = "append") -> subprocess.Popen:
    """Cold-start ``pyPhoTimeline/main_offline_timeline.py`` with one or more ``--show-session`` paths."""
    global _LAST_SPAWN_MONOTONIC
    root = resolve_pyphotimeline_root()
    script = root / "main_offline_timeline.py"
    if not script.exists():
        raise FileNotFoundError(f"main_offline_timeline.py not found at {script}")
    python_exe = resolve_offline_python(root)

    items: List[Dict[str, Any]] = []
    for s in sessions:
        if isinstance(s, dict):
            raw_p = s.get("xdf_path") or s.get("path")
            if not raw_p:
                continue
            st = s.get("status")
            pcb = s.get("prefer_cached_bundles")
            items.append({
                "xdf_path": str(Path(str(raw_p))),
                "start": _to_handoff_time(s.get("start", s.get("recording_datetime"))),
                "end": _to_handoff_time(s.get("end")),
                "prefer_cached_spectrograms": _prefer_cached_from_status(st, s.get("prefer_cached_spectrograms")),
                "prefer_cached_bundles": True if pcb is None else bool(pcb),
                "status": st,
            })
        else:
            items.append({"xdf_path": str(Path(s)), "start": None, "end": None, "prefer_cached_spectrograms": True, "prefer_cached_bundles": True, "status": None})
    ## END for s in sessions...

    if not items:
        raise ValueError("No sessions supplied to spawn_offline_timeline_sessions")

    cmd: List[str] = [str(python_exe), str(script)]
    for item in items:
        cmd.extend(["--show-session", item["xdf_path"]])
    ## END for item in items...

    mode_norm = str(mode or "append").strip().lower()
    if mode_norm in ("append", "replace"):
        cmd.extend(["--mode", mode_norm])
    if len(items) == 1:
        if items[0].get("start") is not None:
            cmd.extend(["--start", str(items[0]["start"])])
        if items[0].get("end") is not None:
            cmd.extend(["--end", str(items[0]["end"])])
        if items[0].get("status") is not None:
            cmd.extend(["--session-status", str(items[0]["status"])])
    if any(bool(item.get("prefer_cached_spectrograms")) for item in items):
        cmd.append("--prefer-cached-spectrograms")
    if any(not bool(item.get("prefer_cached_bundles", True)) for item in items):
        cmd.append("--no-cached-bundles")

    clean_env = _build_clean_child_env(pyphotimeline_root=root, python_exe=python_exe)
    behavior_root = resolve_behavior_output_root()
    if behavior_root:
        clean_env.setdefault("PHO_BEHAVIOR_OUTPUT_ROOT", behavior_root)
    interaction_root = resolve_interaction_output_root()
    if interaction_root:
        clean_env.setdefault("PHO_INTERACTION_OUTPUT_ROOT", interaction_root)
    screen_root = resolve_screen_output_root()
    if screen_root:
        clean_env.setdefault("PHO_SCREEN_OUTPUT_ROOT", screen_root)
    eye_root = resolve_eye_output_root()
    if eye_root:
        clean_env.setdefault("PHO_EYE_OUTPUT_ROOT", eye_root)
    _LAST_SPAWN_MONOTONIC = time.monotonic()
    log_path = _timeline_spawn_log_path()
    log_fh = open(log_path, "ab", buffering=0)
    try:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        log_fh.write(f"\n----- {stamp} spawn -----\n".encode("utf-8", errors="replace"))
        return _popen_detached(cmd, cwd=str(root), env=clean_env, stdout_handle=log_fh)
    finally:
        log_fh.close()


def spawn_offline_timeline(xdf_path: Union[str, Path], start: Any = None, end: Any = None, prefer_cached_spectrograms: Optional[bool] = None, status: Optional[str] = None) -> subprocess.Popen:
    """Cold-start pyPhoTimeline offline with --show-session."""
    return spawn_offline_timeline_sessions([{"xdf_path": xdf_path, "start": start, "end": end, "prefer_cached_spectrograms": prefer_cached_spectrograms, "status": status}], mode="append")


def open_sessions_in_timeline(sessions: Sequence[Union[str, Path, Dict[str, Any]]], *, mode: str = "append", connect_attempts: int = 3, retry_delay_s: float = 0.15, server_name: str = OFFLINE_TIMELINE_SERVER_NAME) -> str:
    """Show one or more ``.xdf`` sessions in offline timeline (batch IPC merge/replace, or single cold-start).

    Returns a short status string: ``ipc``, ``spawned``, or ``ipc_error``.
    """
    t0 = time.perf_counter() if _is_profile_env_enabled() else None
    items = normalize_session_handoff_items(sessions)
    if not items:
        raise ValueError("No valid XDF sessions provided")

    eff_attempts = max(1, int(connect_attempts))
    eff_delay = float(retry_delay_s)
    if _LAST_SPAWN_MONOTONIC > 0.0 and (time.monotonic() - _LAST_SPAWN_MONOTONIC) < _COLD_START_GRACE_SECONDS:
        # Another cold-start was just triggered; wait a bit longer for its early QLocalServer to bind.
        eff_attempts = max(eff_attempts, 12)
        eff_delay = max(eff_delay, 0.25)

    for attempt in range(eff_attempts):
        connected, ok = try_send_show_sessions(items, mode=mode, server_name=server_name)
        if connected:
            result = "ipc" if ok else "ipc_error"
            if t0 is not None:
                _log_handoff_profile(len(items), str(mode or "append").strip().lower(), (time.perf_counter() - t0) * 1000.0, result)
            return result
        if attempt + 1 < eff_attempts:
            time.sleep(eff_delay)
    ## END for attempt in range(eff_attempts)...

    spawn_offline_timeline_sessions(items, mode=mode)
    if t0 is not None:
        _log_handoff_profile(len(items), str(mode or "append").strip().lower(), (time.perf_counter() - t0) * 1000.0, "spawned")
    return "spawned"


def open_session_in_timeline(xdf_path: Union[str, Path], start: Any = None, end: Any = None, duration_sec: Optional[float] = None, prefer_cached_spectrograms: Optional[bool] = None, status: Optional[str] = None, connect_attempts: int = 3, retry_delay_s: float = 0.15, *, mode: str = "append", prefer_cached_bundles: Optional[bool] = None, server_name: str = OFFLINE_TIMELINE_SERVER_NAME) -> str:
    """Show *xdf_path* in offline timeline (IPC zoom/append, or cold-start).

    Returns a short status string: ``ipc``, ``spawned``, or ``ipc_error``.
    Spawns only when no server accepts the connection.
    """
    return open_sessions_in_timeline(
        [{
            "xdf_path": xdf_path,
            "start": start,
            "end": end,
            "duration_sec": duration_sec,
            "prefer_cached_spectrograms": prefer_cached_spectrograms,
            "prefer_cached_bundles": prefer_cached_bundles,
            "status": status,
        }],
        mode=mode,
        connect_attempts=connect_attempts,
        retry_delay_s=retry_delay_s,
        server_name=server_name,
    )
