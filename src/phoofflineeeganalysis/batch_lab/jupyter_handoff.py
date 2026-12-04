"""Serialize BatchLabContext and launch Jupyter Lab that rebuilds ``lab`` on startup."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional, Union

from phoofflineeeganalysis.batch_lab.context import BatchLabContext
from phoofflineeeganalysis.offline_data_manager.app_paths import default_repo_root


def default_snapshot_dir() -> Path:
    d = default_repo_root().joinpath("output", "batch_lab_sessions")
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_startup_script(snapshot_path: Path, script_path: Path) -> Path:
    """Write a small Python startup file that loads ``lab`` from *snapshot_path*."""
    snap_posix = snapshot_path.resolve().as_posix()
    body = f'''# Auto-generated Batch Analysis Lab Jupyter startup
from pathlib import Path
from phoofflineeeganalysis.batch_lab.context import BatchLabContext

_SNAPSHOT = Path(r"{snap_posix}")
lab = BatchLabContext.from_snapshot(_SNAPSHOT)
print(f"Batch Lab restored from {{_SNAPSHOT}}")
print(f"  selection={{len(lab.selection)}} sessions, active_node={{lab.active_node_id!r}}")
print("  Try: lab.coverage(); lab.load_results(); lab.manifold_dataframe(lab.selected_xdf_paths()[0])")
'''
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(body, encoding="utf-8")
    return script_path


def launch_jupyter_with_lab(lab: BatchLabContext, *, snapshot_path: Optional[Union[str, Path]] = None, open_browser: bool = True) -> Dict[str, Any]:
    """Write a snapshot + startup script and spawn ``jupyter lab``.

    Returns dict with ``snapshot``, ``startup``, ``pid`` (if spawned).
    """
    if snapshot_path is None:
        snapshot_path = default_snapshot_dir().joinpath(f"lab_snapshot_{os.getpid()}.json")
    snapshot_path = Path(snapshot_path)
    lab.write_snapshot(snapshot_path)

    startup = snapshot_path.with_suffix(".startup.py")
    write_startup_script(snapshot_path, startup)

    # Prefer project venv python
    python = sys.executable
    env = dict(os.environ)
    # PYTHONSTARTUP runs for plain python; for Jupyter use a notebook that imports startup
    # Create a tiny bootstrap notebook or use --LabApp with jupyter_server config.
    # Simplest reliable approach: write a bootstrap .ipynb that execs the startup file.
    nb_path = snapshot_path.with_suffix(".ipynb")
    _write_bootstrap_notebook(nb_path, startup)

    cmd = [python, "-m", "jupyter", "lab", str(nb_path)]
    if not open_browser:
        cmd.append("--no-browser")
    proc = subprocess.Popen(cmd, cwd=str(default_repo_root()), env=env)
    return {
        "snapshot": str(snapshot_path),
        "startup": str(startup),
        "notebook": str(nb_path),
        "pid": proc.pid,
        "url": None,
        "command": cmd,
    }


def _write_bootstrap_notebook(nb_path: Path, startup_path: Path) -> None:
    import json

    cell_src = (
        f"%run {startup_path.as_posix()}\n"
        "# `lab` is now defined (BatchLabContext)\n"
        "lab\n"
    )
    nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python"},
        },
        "cells": [
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": ["# Batch Analysis Lab\n", "This notebook restores the Offline Data Manager selection into `lab`.\n"],
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": cell_src.splitlines(keepends=True),
            },
        ],
    }
    nb_path.write_text(json.dumps(nb, indent=1), encoding="utf-8")


__all__ = [
    "default_snapshot_dir",
    "write_startup_script",
    "launch_jupyter_with_lab",
]
