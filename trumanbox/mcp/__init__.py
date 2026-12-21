"""MCP gateway: agents reach every box over MCP Streamable HTTP at ``/mcp`` (or one box at ``/mcp/<box>``).

    mcp.setup(app)                              # mount the routes on the daemon's aiohttp app
    mcp.sessions("work")                        # [{"id", "client", "windows", "busy", "last_used", "has_focus"}]
    mcp.session_tab("work", "a1b2c3d4")         # CDP target id of the tab that session used last, or None
    mcp.focus("work")                           # {"who", "kind", "reason", "until", "session"} or None
    mcp.usage("work")                           # {"tokens", "calls", "top"}: estimated tokens agents spent today
    await mcp.take_focus("work", "viewer", 10)  # a person entered the viewer; 0 minutes gives it back

See docs/ARCHITECTURE.md (contract) and docs/MCP.md (protocol notes).
"""
from __future__ import annotations

from typing import Any

from aiohttp import web

from . import http as _http, tally as _tally
from .session import Gateway
from .windows import BoxError

__all__ = ["setup", "sessions", "session_tab", "take_focus", "focus", "box_slept", "box_reset", "retire_idle", "usage", "Gateway",
           "BoxError"]

_gateway: Gateway | None = None


def setup(app: web.Application, *, runtime: Any = None, secrets: Any = None, manager: Any = None) -> Gateway:
    """Add the ``/mcp`` and ``/mcp/<box>`` routes to ``app``.

    ``runtime``, ``secrets`` and ``manager`` (what creates and changes boxes) default to
    ``trumanbox.runtime``, ``trumanbox.secrets`` and ``trumanbox.api``, imported on first use; pass
    replacements only in tests.
    """
    global _gateway
    _gateway = _http.setup(app, runtime=runtime, secrets=secrets, manager=manager)
    return _gateway


def sessions(box_name: str) -> list[dict]:
    """Open MCP sessions of a box, most recently used first."""
    return _gateway.list_sessions(box_name) if _gateway else []


def session_tab(box_name: str, session_id: str) -> str | None:
    """The CDP target id of the tab a session of that box worked in last, or None."""
    return _gateway.session_tab(box_name, session_id) if _gateway else None


async def take_focus(box_name: str, who: str, minutes: float) -> dict | None:
    """Give the box's screen to a person (the viewer calls this). ``minutes <= 0`` gives it back.

    A person always wins: agents keep working through CDP but stop raising their windows.
    """
    if _gateway is None:
        raise RuntimeError("trumanbox.mcp.setup(app) has not been called")
    return await _gateway.take_focus(box_name, who, minutes)


async def box_slept(box_name: str) -> int:
    """The runtime put the box to sleep: stop the Playwright processes of its sessions. Returns how many."""
    return await _gateway.box_slept(box_name) if _gateway else 0


async def box_reset(box_name: str) -> int:
    """The box is about to be wiped: end its sessions and forget its focus and lock. Returns how many."""
    return await _gateway.box_reset(box_name) if _gateway else 0


async def retire_idle(min_idle_s: float = 120) -> int:
    """Memory is short: stop the Playwright processes of sessions quiet for that long. Returns how many."""
    return await _gateway.retire_idle(min_idle_s) if _gateway else 0


def usage(box_name: str) -> dict:
    """Tokens agents spent on a box today, estimated per tool result: ``{"tokens", "calls", "top"}``."""
    return _tally.today(box_name)


def focus(box_name: str) -> dict | None:
    """Who holds the box's screen right now, or None.

    ``{"who", "kind", "reason", "until", "session", "needs_person"}``: ``kind`` is ``"person"`` (viewer or
    RDP; ``session`` is None) or ``"agent"`` (``session`` is the public id of the MCP session); ``until``
    is epoch seconds; ``needs_person`` is true while a session that called ``box_view`` waits for somebody.
    """
    if _gateway is None:
        return None
    box = _gateway.box(box_name)
    if box is None:
        return None
    f = _gateway.state(box).focus()
    if not f:
        return None
    return {"who": f.get("who") or "", "kind": "agent" if f.get("session") else "person",
            "reason": f.get("reason") or "", "until": f.get("until"), "session": f.get("session"),
            "needs_person": bool(f.get("session") and f.get("needs_person"))}
