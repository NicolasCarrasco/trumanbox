"""What agents spend, in tokens, per box: an estimate per tool call (``lean.estimate``), summed per day.

``record`` is called for every tool result that leaves the gateway (``http._call_tool``); the panel shows
``today(box)`` on the box's card. Kept in memory and written to ``<data>/usage.json`` at most every
``WRITE_EVERY_S`` seconds, so a restart loses at most that much. Only today's numbers are kept.
"""
from __future__ import annotations

import json
import os
import time

from .. import config

WRITE_EVERY_S = 30
TOP_TOOLS = 3

_days: dict[str, dict] = {}   # box -> {"day", "tokens", "calls", "tools": {name: tokens}}
_loaded = False
_written = 0.0


def _path():
    return config.data_dir() / "usage.json"


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        raw = json.loads(_path().read_text())
    except (OSError, ValueError):
        return
    if isinstance(raw, dict):
        for box, d in raw.items():
            if isinstance(d, dict) and d.get("day") == _today():
                _days[box] = {"day": d["day"], "tokens": int(d.get("tokens") or 0), "calls": int(d.get("calls") or 0),
                              "tools": {k: int(v) for k, v in (d.get("tools") or {}).items() if isinstance(v, int)}}


def _save(now: float) -> None:
    global _written
    if now - _written < WRITE_EVERY_S:
        return
    _written = now
    try:
        p = _path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(_days))
        os.replace(tmp, p)
    except OSError:
        pass  # a counter is a help, never a reason for a call to fail


def record(box: str | None, tool: str, tokens: int, now: float | None = None) -> None:
    if not box or not isinstance(box, str):
        return
    _load()
    now = now or time.time()
    day = _today()
    d = _days.get(box)
    if d is None or d["day"] != day:
        d = _days[box] = {"day": day, "tokens": 0, "calls": 0, "tools": {}}
    d["tokens"] += int(tokens)
    d["calls"] += 1
    d["tools"][tool] = d["tools"].get(tool, 0) + int(tokens)
    _save(now)


def today(box: str) -> dict:
    """``{"tokens", "calls", "top": [{"tool", "tokens"}]}`` for today (zeros when nothing was used)."""
    _load()
    d = _days.get(box)
    if d is None or d["day"] != _today():
        return {"tokens": 0, "calls": 0, "top": []}
    top = sorted(d["tools"].items(), key=lambda kv: kv[1], reverse=True)[:TOP_TOOLS]
    return {"tokens": d["tokens"], "calls": d["calls"], "top": [{"tool": k, "tokens": v} for k, v in top]}
