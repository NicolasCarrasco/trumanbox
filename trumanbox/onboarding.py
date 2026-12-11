"""First-run milestones, for the checklist the panel shows after the first login.

Three things happen once in the life of an installation and the panel ticks them off: a person opened
a box's viewer (``viewer``), an MCP client connected and listed its tools (``agent``), and an agent
made its first browser call (``task``). ``dismissed`` is the person closing the checklist. They are
kept in ``<data>/onboarding.json``; nothing else reads them and losing the file only shows the
checklist again.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from . import config

log = logging.getLogger("trumanbox.onboarding")
KEYS = ("viewer", "agent", "task", "dismissed")
_cache: tuple[Path, dict] | None = None


def _path() -> Path:
    return config.data_dir() / "onboarding.json"


def state() -> dict:
    """``{"viewer": bool, "agent": bool, "task": bool, "dismissed": bool}``."""
    global _cache
    path = _path()
    if _cache is None or _cache[0] != path:
        try:
            raw = json.loads(path.read_text())
        except (OSError, ValueError):
            raw = {}
        _cache = (path, {key: bool(isinstance(raw, dict) and raw.get(key)) for key in KEYS})
    return dict(_cache[1])


def mark(key: str) -> None:
    """Record a milestone. Cheap when it is already recorded, and it never raises: this is called from
    the middle of serving a viewer or an MCP request."""
    if key not in KEYS or state()[key]:
        return
    assert _cache is not None
    _cache[1][key] = True
    try:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(_cache[1]))
        tmp.replace(path)
    except OSError as exc:
        log.warning("could not save %s: %s", _path(), exc)
