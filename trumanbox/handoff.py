"""Handoffs: an agent asks the person for something only they can give, and the person answers from a phone.

An agent calls ``box_view`` (optionally with ``ask``): TrumanBox records a request here and answers with a
short link, ``/h/<id>``, behind the panel's login. The person opens it and, depending on the kind:

- ``approve``  reads the question and taps Approve or Deny (with an optional short note);
- ``code``     types a one-time code (SMS, authenticator app): TrumanBox types it into the field that has the
               focus on the box's screen. The value is never stored and never reaches the agent: it is kept
               in memory for ``CODE_SCRUB_S`` so results that would show it carry ``[code]`` instead;
- ``takeover`` gets the box's screen, full size, to do the step themselves (a sign-in, a captcha) and taps Done.

The agent reads the outcome with ``box_handoff_status {id}``: ``pending``, ``approved``, ``denied``, ``done`` or
``expired``, and the person's note. Only the panel session answers a request: an agent token cannot.

One file for the installation, ``<data>/handoff/requests.json`` (0600), newest last, at most ``KEEP``. The daemon
is the only writer and runs one event loop, so a read-modify-write without an ``await`` cannot interleave.
The agent gives the person the link in its reply; the panel also shows open requests on the box's card.
"""
from __future__ import annotations

import json
import logging
import os
import secrets as _secrets
import threading
import time
from pathlib import Path

from . import config

log = logging.getLogger("trumanbox.handoff")

KINDS = ("approve", "code", "takeover")
STATES = ("pending", "approved", "denied", "done", "expired")
KEEP = 100
TTL_S = 30 * 60          # an unanswered request expires after this long
CODE_SCRUB_S = 10 * 60   # how long a code typed through a handoff is scrubbed from tool results
CODE_MAX = 32
TEXT_MAX = 300
NOTE_MAX = 200
_ID_CHARS = "abcdefghijkmnpqrstuvwxyz23456789"  # no 0/o, 1/l: readable if someone types it

_codes: list[tuple[float, str, str]] = []  # (until, box, value): in memory only, never on disk
_codes_lock = threading.Lock()


def _dir() -> Path:
    return config.data_dir() / "handoff"


def _path() -> Path:
    return _dir() / "requests.json"


def _load() -> list[dict]:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def _save(items: list[dict]) -> None:
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(items[-KEEP:], indent=0))
    os.chmod(tmp, 0o600)
    tmp.replace(_path())


def _expire(items: list[dict], now: float) -> bool:
    changed = False
    for r in items:
        if r.get("status") == "pending" and now - r.get("at", now) > TTL_S:
            r["status"], r["answered_at"] = "expired", round(now, 3)
            changed = True
    return changed


def _clip(text: object, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def new_id() -> str:
    return "".join(_secrets.choice(_ID_CHARS) for _ in range(10))


def create(box_name: str, kind: str, text: str = "", *, site: str = "", who: str = "", session: str = "") -> dict:
    """Record a request and return it. ``kind`` falls back to ``takeover``; ``text`` is the question, the code's
    label or the reason, written by the agent (one line). A pending request of the same session in the same box
    is replaced: an agent that asks again means its earlier question is moot."""
    kind = kind if kind in KINDS else "takeover"
    now = time.time()
    item = {"id": new_id(), "box": box_name, "kind": kind, "text": _clip(text, TEXT_MAX), "site": _clip(site, 200),
            "who": _clip(who, 120), "session": session[:64], "at": round(now, 3), "status": "pending",
            "note": "", "answered_at": None}
    items = _load()
    _expire(items, now)
    for r in items:
        if r.get("status") == "pending" and r.get("box") == box_name and session and r.get("session") == session:
            r["status"], r["answered_at"] = "expired", round(now, 3)
    items.append(item)
    try:
        _save(items)
    except OSError as exc:
        log.warning("could not save a handoff request: %s", exc)
    return item


def reopen(handoff_id: str, box_name: str, text: str = "", *, site: str = "", kind: str | None = None) -> dict | None:
    """Put a request of this box back to pending with a new line for the person: a step that comes in parts
    (a check, then a password) keeps one link, and the page the person has open shows the next part. Works on a
    pending or answered request that has not expired; returns None when there is no such request."""
    items = _load()
    now = time.time()
    _expire(items, now)
    item = next((r for r in items if r.get("id") == handoff_id and r.get("box") == box_name), None)
    if item is None or item.get("status") == "expired":
        return None
    item.update(status="pending", note="", answered_at=None, at=round(now, 3))
    if text:
        item["text"] = _clip(text, TEXT_MAX)
    if site:
        item["site"] = _clip(site, 200)
    if kind in KINDS:
        item["kind"] = kind
    _save(items)
    return item


def get(handoff_id: str) -> dict | None:
    items = _load()
    if _expire(items, time.time()):
        try:
            _save(items)
        except OSError:
            pass
    return next((r for r in items if r.get("id") == handoff_id), None)


def pending(box_name: str | None = None) -> list[dict]:
    """Open requests, oldest first; only one box's with ``box_name``."""
    items = _load()
    if _expire(items, time.time()):
        try:
            _save(items)
        except OSError:
            pass
    return [r for r in items if r.get("status") == "pending" and (box_name is None or r.get("box") == box_name)]


def of_session(box_name: str, session_id: str) -> dict | None:
    """The newest request a session made in a box (any status), or None. The session reaper reads it: a
    session whose request is pending keeps its windows (the person is working in them), and once it is
    answered or expired the session's idle clock counts from then."""
    if not session_id:
        return None
    items = _load()
    if _expire(items, time.time()):
        try:
            _save(items)
        except OSError:
            pass
    mine = [r for r in items if r.get("box") == box_name and r.get("session") == session_id]
    return mine[-1] if mine else None


def ended_at(item: dict) -> float:
    """When a request stopped being pending: the answer, or for an expired one the end of its time to live
    (it is marked expired lazily, possibly much later;
    one replaced by a newer request ended when it was replaced)."""
    at = float(item.get("at") or 0)
    answered = float(item.get("answered_at") or at)
    return min(answered, at + TTL_S) if item.get("status") == "expired" else answered


def answer(handoff_id: str, status: str, note: str = "") -> dict:
    """The person's answer. ``status`` is approved, denied or done. Raises ValueError when it does not fit."""
    if status not in ("approved", "denied", "done"):
        raise ValueError("answer with approved, denied or done")
    items = _load()
    now = time.time()
    _expire(items, now)
    item = next((r for r in items if r.get("id") == handoff_id), None)
    if item is None:
        raise LookupError("no such request")
    if item.get("status") != "pending":
        raise ValueError(f"this request is already {item.get('status')}")
    if item["kind"] == "approve" and status == "done":
        status = "approved"
    if item["kind"] != "approve" and status == "approved":
        status = "done"
    item.update(status=status, note=_clip(note, NOTE_MAX), answered_at=round(now, 3))
    _save(items)
    return item


def public(item: dict) -> dict:
    """What the agent sees of a request: never the session id of others, never a code."""
    return {k: item.get(k) for k in ("id", "box", "kind", "text", "site", "status", "note", "at", "answered_at")}


def forget_box(box_name: str) -> None:
    items = [r for r in _load() if r.get("box") != box_name]
    try:
        _save(items)
    except OSError:
        pass


# ---------------------------------------------------------------------- one-time codes, in memory

def remember_code(box_name: str, value: str) -> None:
    """Keep a code typed through a handoff so tool results show ``[code]`` instead, for ``CODE_SCRUB_S``."""
    with _codes_lock:
        now = time.time()
        _codes[:] = [c for c in _codes if c[0] > now]
        _codes.append((now + CODE_SCRUB_S, box_name, value))


def codes() -> list[tuple[str, str]]:
    """``[(box, value)]`` of the codes still being scrubbed."""
    with _codes_lock:
        now = time.time()
        _codes[:] = [c for c in _codes if c[0] > now]
        return [(box, value) for _, box, value in _codes]


def clean_code(value: object) -> str:
    """A code as typed: digits, letters and dashes only (a code with spaces from a copy-paste keeps working)."""
    if not isinstance(value, str):
        raise ValueError("code is text")
    code = "".join(c for c in value.strip() if c.isalnum() or c == "-")
    if not code or len(code) > CODE_MAX:
        raise ValueError(f"a code has 1 to {CODE_MAX} letters or digits")
    return code
