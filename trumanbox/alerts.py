"""Sensitive actions: what a person watching a box should notice, without anything being blocked.

When an agent fills a box secret (``box_fill_secret``), or submits the form right after filling one, the
daemon records an event for that box: when, what kind, the secret's name (never its value), the page's
origin and which agent session did it. The viewer of that box shows each new one as a banner, and the panel
shows the latest on the box's card and the recent ones in a list. The action itself goes ahead: the person
already allowed it by storing the secret for that site.

Per box, in ``<data>/events/<box>.json``: a JSON list, newest last, at most ``KEEP`` entries. The daemon is
the only writer and runs one event loop, so a read-modify-write without an ``await`` cannot interleave.
"""
from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path

from . import config

KEEP = 200
KINDS = ("secret_filled", "submit_after_fill")
SUBMIT_WINDOW_S = 120  # a click or Enter this soon after a fill, in the same session, counts as submitting it


def _dir() -> Path:
    return config.data_dir() / "events"


def path(box_name: str) -> Path:
    return _dir() / f"{box_name}.json"


def load(box_name: str) -> list[dict]:
    try:
        data = json.loads(path(box_name).read_text())
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def record(box_name: str, kind: str, *, secret: str = "", origin: str = "", who: str = "", field: str = "") -> dict:
    """Add one event and keep the last ``KEEP``. Never raises: an alert must not break the action."""
    event = {"at": round(time.time(), 3), "kind": kind if kind in KINDS else "secret_filled",
             "secret": secret[:40], "origin": origin[:200], "who": who[:120], "field": field[:120]}
    from . import settings
    try:
        if not settings.get("alerts.enabled", box_name):  # turned off in settings.json: nothing is kept
            return event
        events = load(box_name)[-(KEEP - 1):] + [event]
        d = _dir()
        d.mkdir(parents=True, exist_ok=True)
        tmp = path(box_name).with_suffix(".tmp")
        tmp.write_text(json.dumps(events, indent=0))
        os.chmod(tmp, 0o600)
        tmp.replace(path(box_name))
    except OSError:
        pass
    return event


def recent(box_name: str, limit: int = 5) -> list[dict]:
    """The newest ``limit`` events of a box, newest first."""
    return list(reversed(load(box_name)[-max(0, limit):])) if limit else []


def forget(box_name: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        path(box_name).unlink()
