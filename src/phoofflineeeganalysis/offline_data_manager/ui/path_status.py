"""Qt-free filesystem path classification for PODM path fields."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Optional

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:([\\/]|$)")
_WINDOWS_UNC_RE = re.compile(r"^(\\\\|//)[^\\/]+[\\/]+[^\\/]+")
_WINDOWS_RESERVED = frozenset(
    ["CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]]
)
_WINDOWS_ILLEGAL = frozenset('<>:"|?*')


class PathStatusKind(str, Enum):
    """Display states for a configured filesystem path."""

    EMPTY = "empty"
    INVALID = "invalid"
    INACCESSIBLE = "inaccessible"
    CREATABLE = "creatable"
    OK = "ok"


@dataclass(frozen=True)
class PathStatus:
    """Classification result for one path field."""

    kind: PathStatusKind
    message: str
    normalized: str = ""


def classify_path(path_text: str, *, expect_dir: bool, allow_create: bool, platform: Optional[str] = None) -> PathStatus:
    """Classify ``path_text`` for the current (or overridden) platform without touching Qt."""
    raw = str(path_text or "")
    stripped = raw.strip()
    if not stripped:
        return PathStatus(PathStatusKind.EMPTY, "Path is empty.", "")

    plat = str(platform or sys.platform)
    is_windows = plat.startswith("win")
    invalid_reason = _platform_invalid_reason(stripped, is_windows=is_windows)
    if invalid_reason:
        return PathStatus(PathStatusKind.INVALID, invalid_reason, stripped)

    expanded = os.path.expanduser(stripped)
    path = Path(expanded)
    try:
        os.stat(expanded)
    except FileNotFoundError:
        return _classify_missing(path, expect_dir=expect_dir, allow_create=allow_create, normalized=stripped)
    except OSError as exc:
        return PathStatus(PathStatusKind.INACCESSIBLE, f"Path is inaccessible: {exc}", stripped)

    is_dir = os.path.isdir(expanded)
    is_file = os.path.isfile(expanded)
    if expect_dir and not is_dir:
        return PathStatus(PathStatusKind.INVALID, "Expected a directory, but this path is a file.", stripped)
    if (not expect_dir) and is_dir:
        return PathStatus(PathStatusKind.INVALID, "Expected a file, but this path is a directory.", stripped)
    if (not expect_dir) and (not is_file):
        return PathStatus(PathStatusKind.INACCESSIBLE, "Path exists but is not a readable file.", stripped)

    if not os.access(expanded, os.R_OK):
        return PathStatus(PathStatusKind.INACCESSIBLE, "Path exists but is not readable.", stripped)
    if allow_create and not os.access(expanded, os.W_OK):
        return PathStatus(PathStatusKind.INACCESSIBLE, "Path exists but is not writable.", stripped)
    if expect_dir and not os.access(expanded, os.X_OK) and not is_windows:
        return PathStatus(PathStatusKind.INACCESSIBLE, "Directory exists but is not accessible.", stripped)

    kind_label = "directory" if expect_dir else "file"
    return PathStatus(PathStatusKind.OK, f"Existing accessible {kind_label}.", stripped)


def _platform_invalid_reason(path_text: str, *, is_windows: bool) -> Optional[str]:
    if "\x00" in path_text:
        return "Path contains a NUL character."
    if any(ord(ch) < 32 for ch in path_text):
        return "Path contains control characters."

    if not is_windows:
        if _WINDOWS_DRIVE_RE.match(path_text) or path_text.startswith("\\\\") or "\\" in path_text:
            return "Path is not valid on this POSIX system."
        return None

    if path_text.startswith("\\\\") or path_text.startswith("//"):
        if not _WINDOWS_UNC_RE.match(path_text):
            return "UNC path is incomplete or invalid."
        remainder = path_text[2:]
    elif _WINDOWS_DRIVE_RE.match(path_text):
        remainder = path_text[2:]
    else:
        remainder = path_text

    if ":" in remainder:
        return "Path contains an invalid ':' character."
    if any(ch in _WINDOWS_ILLEGAL for ch in remainder):
        return "Path contains characters that are invalid on Windows."

    for part in re.split(r"[\\/]+", path_text):
        if not part or part.endswith(":"):
            continue
        stem = part.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED:
            return f"Path uses reserved Windows device name '{part}'."
        if part.endswith(" ") or part.endswith("."):
            return "Windows path components cannot end with a space or period."
    ## END for part in re.split(r"[\\/]+", path_text)...

    return None


def _classify_missing(path: Path, *, expect_dir: bool, allow_create: bool, normalized: str) -> PathStatus:
    if not allow_create:
        kind_label = "directory" if expect_dir else "file"
        return PathStatus(PathStatusKind.INACCESSIBLE, f"{kind_label.capitalize()} does not exist.", normalized)

    ancestor = _nearest_existing_ancestor(path)
    if ancestor is None:
        return PathStatus(PathStatusKind.INACCESSIBLE, "No existing parent directory is reachable.", normalized)
    try:
        ancestor_stat_is_dir = ancestor.is_dir()
    except OSError as exc:
        return PathStatus(PathStatusKind.INACCESSIBLE, f"Parent path is inaccessible: {exc}", normalized)
    if not ancestor_stat_is_dir:
        return PathStatus(PathStatusKind.INACCESSIBLE, "Nearest existing parent is not a directory.", normalized)
    if not os.access(str(ancestor), os.W_OK):
        return PathStatus(PathStatusKind.INACCESSIBLE, "Nearest existing parent is not writable.", normalized)
    kind_label = "directory" if expect_dir else "file"
    return PathStatus(PathStatusKind.CREATABLE, f"{kind_label.capitalize()} does not exist yet and can be created.", normalized)


def _nearest_existing_ancestor(path: Path) -> Optional[Path]:
    current = path
    seen = set()
    while True:
        parent = current.parent
        if parent == current:
            try:
                os.stat(str(current))
                return current
            except OSError:
                return None
        current = parent
        key = os.path.normcase(str(current))
        if key in seen:
            return None
        seen.add(key)
        try:
            os.stat(str(current))
            return current
        except FileNotFoundError:
            continue
        except OSError:
            return None
    ## END while True...


__all__ = ["PathStatus", "PathStatusKind", "classify_path"]
