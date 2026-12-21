"""Who owns which window of a box, who holds the screen, and who locked the box.

Several MCP sessions drive the same Chromium at once, each in its own windows. This module keeps,
per box:

- the **registry**: which tab (CDP target id) belongs to which session;
- the **focus**: a box has one screen, so whatever needs the screen holds it and its window stays on
  top. A person in the viewer and an explicit ``box_focus``/``box_view`` hold it for minutes; a
  ``screen_*`` call holds it only while it runs, plus a few seconds for the same session's next call
  (an *implicit* hold: other sessions' ``screen_*`` calls wait for it instead of failing);
- the **exclusive lock**: for the rare site that cannot share a browser with another session.

The daemon is the only writer, so memory is the source of truth. Every change is mirrored to
``state/windows.json``, ``state/focus.json`` and ``state/lock.json`` so other tools can look, and so
windows left behind by a previous daemon run can be found and closed.

It also carries a minimal CDP client (aiohttp websocket) used to close and raise windows.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import itertools
import contextvars
import json
import logging
import math
import os
import time
from pathlib import Path
from typing import Any, Callable, Iterable

import aiohttp

EXCLUSIVE_IDLE_MINUTES = int(os.environ.get("TRUMANBOX_EXCLUSIVE_IDLE_MINUTES", "30"))
# A screen_* call holds the screen for at most this long while it runs...
SCREEN_FOCUS_SECONDS = int(os.environ.get("TRUMANBOX_SCREEN_FOCUS_SECONDS", "120"))
# ...then keeps it this long for a follow-up call of the same session...
SCREEN_GRACE_SECONDS = float(os.environ.get("TRUMANBOX_SCREEN_GRACE_SECONDS", "5"))
# ...and another session's screen_* call waits this long for such a hold to end before giving up.
SCREEN_WAIT_SECONDS = float(os.environ.get("TRUMANBOX_SCREEN_WAIT_SECONDS", "20"))
# A session whose request to the person is unanswered keeps the screen; its hold is renewed by this much.
WAITING_HOLD_SECONDS = 60


log = logging.getLogger("trumanbox.mcp")

# The lane whose window a box_view, box_focus or screen_* call is about (tools.call sets it for the length of
# the call): the screen stays the client session's, the window put on top is that lane's.
VIEW_LANE: contextvars.ContextVar = contextvars.ContextVar("trumanbox_view_lane", default=None)


class BoxError(Exception):
    """An expected failure with a stable machine-readable ``code``."""

    def __init__(self, code: str, message: str, **data: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **self.data}


def _clock(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


class BoxState:
    """Registry, focus and exclusive lock of one box."""

    def __init__(self, name: str, state_dir: Path, is_live: Callable[[str], bool] = lambda sid: True,
                 waits: Callable[[str], bool] = lambda sid: False):
        self.name = name
        self.dir = Path(state_dir)
        self.is_live = is_live  # is this session id still an open MCP session?
        self.waits = waits      # does this session have a request to the person (a handoff) still unanswered?
        self.windows: dict[str, dict] = {}  # target id -> {"session", "since"}
        self._focus: dict | None = None
        self._lock: dict | None = None
        saved = _read_json(self.dir / "windows.json") or {}
        if isinstance(saved.get("windows"), dict):
            self.windows = {t: v for t, v in saved["windows"].items() if isinstance(v, dict)}
        # Focus and lock do not survive a daemon restart: the MCP sessions that held them are gone, and a
        # person holds the screen only while their viewer is connected (it takes it again on reconnecting).
        for stale in ("focus.json", "lock.json"):
            if (self.dir / stale).exists():
                self._save(stale, None)

    # ------------------------------------------------------------------ persistence

    def _save(self, name: str, data: Any) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            path = self.dir / name
            if data is None:
                path.unlink(missing_ok=True)
                return
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            tmp.replace(path)
        except OSError:
            pass  # the files are a mirror; losing one write is not worth failing a tool call

    def _save_windows(self) -> None:
        self._save("windows.json", {"windows": self.windows})

    # ------------------------------------------------------------------ registry

    def register(self, target_id: str, session_id: str) -> None:
        entry = self.windows.setdefault(target_id, {"session": session_id, "since": time.time()})
        entry["session"] = session_id
        self._save_windows()

    def forget(self, target_ids: Iterable[str]) -> None:
        for t in list(target_ids):
            self.windows.pop(t, None)
        self._save_windows()

    def owner(self, target_id: str) -> str | None:
        """The live session that owns this tab, if any."""
        entry = self.windows.get(target_id)
        if entry and self.is_live(entry.get("session", "")):
            return entry["session"]
        return None

    def owned_by(self, session_id: str) -> set[str]:
        return {t for t, v in self.windows.items() if v.get("session") == session_id}

    def owns(self, session_id: str, target_id: str) -> bool:
        entry = self.windows.get(target_id)
        return bool(entry) and entry.get("session") == session_id

    def drop_session(self, session_id: str) -> None:
        self.forget(self.owned_by(session_id))
        self.release_focus(session_id)
        self.release_exclusive(session_id)

    def orphans(self, live_targets: set[str] | None = None) -> list[str]:
        """Forget tabs of sessions that no longer exist and return them (so they can be closed).

        With ``live_targets`` (what Chromium has right now) also forget tabs that are already gone.
        """
        dead = []
        for t, v in list(self.windows.items()):
            if live_targets is not None and t not in live_targets:
                self.windows.pop(t)
            elif not self.is_live(v.get("session", "")):
                dead.append(t)
                self.windows.pop(t)
        self._save_windows()
        return dead

    # ------------------------------------------------------------------ focus

    def focus(self) -> dict | None:
        """The current focus (holder alive, not expired) or None."""
        f = self._focus
        if not f:
            return None
        gone = bool(f.get("session")) and not self.is_live(f["session"])
        if not gone and time.time() > f.get("until", 0):
            # A session that asked for the person keeps the screen while its request is unanswered: the
            # person may open the link minutes later, and must find that window, not another agent's.
            if f.get("session") and f.get("needs_person") and self._waits(f["session"]):
                f["until"] = time.time() + WAITING_HOLD_SECONDS
                self._save("focus.json", f)
                return f
            gone = True
        if gone:
            self._note(f, None, "its session ended" if f.get("session") and not self.is_live(f["session"])
                       else "time ran out")
            self._focus = None
            self._save("focus.json", None)
            return None
        return f

    def _waits(self, session_id: str) -> bool:
        try:
            return bool(self.waits(session_id))
        except Exception:  # noqa: BLE001 - bookkeeping must never take the screen away from everybody
            log.exception("%s: could not tell whether session %s waits for the person", self.name, session_id)
            return False

    def _note(self, old: dict | None, new: dict | None, why: str = "") -> None:
        """One log line when the screen changes hands: who had it, who has it now and why. The hold of a single
        screen_* call comes and goes all the time, so that one is logged for debugging only."""
        def holder(f: dict | None) -> str:
            if not f:
                return "nobody"
            return (f.get("who") or f"session {f['session']}") if f.get("session") else \
                f"a person ({f.get('who') or 'viewer'})"
        if old and new and old.get("session") == new.get("session") and \
                bool(old.get("needs_person")) == bool(new.get("needs_person")) and \
                bool(old.get("implicit")) == bool(new.get("implicit")):
            return  # the same holder renewing its hold
        quiet = (new or old or {}).get("implicit") and not (old and new)
        log.log(logging.DEBUG if quiet else logging.INFO, "%s: screen: %s -> %s%s%s", self.name, holder(old),
                holder(new), f" ({new.get('reason')}" + (", waits for the person)" if new.get("needs_person") else ")")
                if new else "", f" [{why}]" if why else "")

    def focus_of_other(self, session_id: str | None) -> dict | None:
        """The focus if somebody else holds it; None if it is free or mine."""
        f = self.focus()
        if not f or (session_id and f.get("session") == session_id):
            return None
        return f

    def take_focus(self, session_id: str | None, who: str, target: str | None, seconds: float,
                   reason: str, force: bool = False, implicit: bool = False,
                   needs_person: bool = False) -> dict:
        """Give the screen to ``session_id`` (or to a person when it is None).

        Raises ``BoxError("focus_held")`` when somebody else holds it, unless ``force``.
        Taking it again never shortens the time already granted. ``implicit`` is the hold of one
        ``screen_*`` call: it never replaces an explicit hold of the same session, and
        ``end_implicit`` cuts it down to a short grace when the call ends.
        """
        other = self.focus_of_other(session_id)
        if other and not force:
            left = max(0.0, other["until"] - time.time())
            person = not other.get("session")
            raise BoxError(
                "focus_held",
                f"The screen of box '{self.name}' is held by "
                + (f"a person ({other.get('who') or 'viewer'})" if person else other.get("who", "another session"))
                + f" ({other.get('reason', '')}) until {_clock(other['until'])}, {math.ceil(left / 60)} min from "
                f"now. Your windows keep working through the browser_* tools; wait for the screen only if you "
                f"really need it."
                + (" To show the person your window, call box_view: it puts your window on top for them and "
                   "leaves them the screen." if person else ""),
                holder=other.get("who"), holder_kind="person" if person else "agent", until=other["until"],
                remaining_s=round(left))
        now = time.time()
        mine = self.focus() if not other else None
        kept = {}
        if force and session_id is None and other and not other.get("session"):
            # A person's hold renewed (the viewer does it while it is used): the window an agent showed them stays.
            kept = {k: other[k] for k in ("target", "shown_for", "shown_who") if other.get(k)}
        elif force and session_id is None and other and other.get("needs_person") and other.get("target"):
            # The person arrives while a session waits for them: the window it put up is the one they came for.
            kept = {"target": other["target"], "shown_for": other["session"], "shown_who": other.get("who")}
        if implicit and mine and not mine.get("implicit"):
            if target:
                mine["target"] = target
            return mine  # the session already holds the screen on purpose: nothing to add
        until = max(now + seconds, mine["until"] if mine and not force and not mine.get("implicit") else 0)
        self._focus = {"session": session_id, "who": who, "target": target, "reason": reason,
                       "since": mine["since"] if mine else now, "until": until}
        if kept and not target:
            self._focus.update(kept)
        if implicit:
            self._focus["implicit"] = True
        if needs_person or (mine and mine.get("needs_person") and not force):
            self._focus["needs_person"] = True  # the session called box_view and waits for somebody
        self._note(other or mine, self._focus)
        self._save("focus.json", self._focus)
        return self._focus

    def show_to_person(self, session_id: str, target: str | None) -> dict | None:
        """A session asks for the person (``box_view``) while the person holds the screen: their hold stays, and
        the session's window becomes the one kept on top for them. None when the screen is not a person's."""
        f = self.focus()
        if not f or f.get("session"):
            return None
        if target:
            f["target"] = target
        f["shown_for"] = session_id
        self._save("focus.json", f)
        return f

    def end_implicit(self, session_id: str, grace: float) -> None:
        """A ``screen_*`` call ended: its hold lasts ``grace`` more seconds, for a follow-up call."""
        f = self._focus
        if f and f.get("implicit") and f.get("session") == session_id:
            f["until"] = time.time() + grace
            self._save("focus.json", f)

    def release_focus(self, session_id: str | None = None, force: bool = False) -> bool:
        f = self._focus
        if not f:
            return False
        if not self.focus():
            return True  # it had ended already (focus() said why)
        if force or f.get("session") == session_id:
            back = f.get("shown_for") if not f.get("session") and not force else None
            if back and f.get("target") and self.is_live(back) and self._waits(back):
                # The person left before answering (a closed tab, a phone that slept): the session that
                # waits for them has the screen again, so its window is still there when they come back.
                self._focus = {"session": back, "who": f.get("shown_who") or f"session {back}",
                               "target": f["target"], "reason": "the session asked for a person",
                               "since": time.time(), "until": time.time() + WAITING_HOLD_SECONDS,
                               "needs_person": True}
                self._note(f, self._focus, "the person left before answering")
                self._save("focus.json", self._focus)
                return True
            self._note(f, None, "released")
            self._focus = None
            self._save("focus.json", None)
            return True
        if session_id and f.get("shown_for") == session_id:  # the person keeps the screen, not that window
            f.pop("target", None)
            f.pop("shown_for", None)
            self._save("focus.json", f)
            return True
        return False

    # ------------------------------------------------------------------ exclusive lock

    def exclusive(self) -> dict | None:
        """The current exclusive lock (holder alive and used recently) or None."""
        d = self._lock
        if not d:
            return None
        if not self.is_live(d.get("session", "")) or \
                time.time() - d.get("last_used", 0) > EXCLUSIVE_IDLE_MINUTES * 60:
            self._lock = None
            self._save("lock.json", None)
            return None
        return d

    def exclusive_of_other(self, session_id: str) -> dict | None:
        d = self.exclusive()
        return d if d and d.get("session") != session_id else None

    def check_exclusive(self, session_id: str) -> None:
        """Raise ``BoxError("exclusive_held")`` if another session locked the box; renew mine."""
        d = self.exclusive()
        if not d:
            return
        if d.get("session") == session_id:
            d["last_used"] = time.time()
            return
        idle = int((time.time() - d.get("last_used", 0)) // 60)
        raise BoxError(
            "exclusive_held",
            f"Box '{self.name}' is locked for exclusive use by {d.get('who', 'another session')} "
            f"(last used {idle} min ago). Wait, use another box, or ask the "
            f"person. The lock frees itself after {EXCLUSIVE_IDLE_MINUTES} min without use.",
            holder=d.get("who"), idle_minutes=idle)

    def take_exclusive(self, session_id: str, who: str) -> dict:
        self.check_exclusive(session_id)
        now = time.time()
        mine = self.exclusive()
        self._lock = {"session": session_id, "who": who, "since": mine["since"] if mine else now,
                      "last_used": now}
        self._save("lock.json", self._lock)
        return self._lock

    def release_exclusive(self, session_id: str | None = None, force: bool = False) -> bool:
        d = self._lock
        if d and (force or d.get("session") == session_id or not self.exclusive()):
            self._lock = None
            self._save("lock.json", None)
            return True
        return False


# ---------------------------------------------------------------------- minimal CDP client

async def debugger_url(port: int, timeout: float = 3) -> str | None:
    """Browser-level websocket URL of the Chromium on ``port``; None when it does not answer.

    The URL changes every time Chromium starts, so it doubles as the browser's identity.
    """
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as http:
            async with http.get(f"http://127.0.0.1:{port}/json/version") as r:
                return (await r.json(content_type=None)).get("webSocketDebuggerUrl")
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
        return None


class Cdp:
    """Short browser-level CDP connection: ``async with Cdp(port) as cdp: await cdp.call(...)``."""

    def __init__(self, port: int, timeout: float = 10):
        self.port, self.timeout = port, timeout
        self._ids = itertools.count(1)
        self._http: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None

    async def __aenter__(self) -> "Cdp":
        url = await debugger_url(self.port)
        if not url:
            raise BoxError("browser_down", f"Chromium does not answer on CDP port {self.port}.")
        self._http = aiohttp.ClientSession()
        try:
            self._ws = await self._http.ws_connect(url, max_msg_size=0, timeout=aiohttp.ClientWSTimeout(ws_close=2))
        except (aiohttp.ClientError, OSError) as e:
            await self._http.close()
            raise BoxError("browser_down", f"Could not connect to Chromium: {e}") from e
        return self

    async def __aexit__(self, *exc) -> None:
        if self._ws is not None:
            await self._ws.close()
        if self._http is not None:
            await self._http.close()

    async def call(self, method: str, params: dict | None = None, session_id: str | None = None) -> dict:
        assert self._ws is not None
        i = next(self._ids)
        msg: dict = {"id": i, "method": method, "params": params or {}}
        if session_id:
            msg["sessionId"] = session_id
        await self._ws.send_str(json.dumps(msg))

        async def _reply() -> dict:
            async for frame in self._ws:
                if frame.type != aiohttp.WSMsgType.TEXT:
                    continue
                r = json.loads(frame.data)
                if r.get("id") == i:
                    if "error" in r:
                        raise BoxError("cdp_error", f"{method}: {r['error'].get('message')}")
                    return r.get("result", {})
            raise BoxError("browser_down", "Chromium closed the connection.")

        try:
            return await asyncio.wait_for(_reply(), self.timeout)
        except asyncio.TimeoutError as e:
            raise BoxError("browser_down", f"Chromium did not answer {method}.") from e

    async def pages(self) -> list[dict]:
        infos = (await self.call("Target.getTargets"))["targetInfos"]
        return [t for t in infos if t.get("type") == "page"]


async def live_targets(port: int) -> set[str]:
    async with Cdp(port, timeout=5) as cdp:
        return {t["targetId"] for t in await cdp.pages()}


_closing: dict[int, asyncio.Lock] = {}


async def close_targets(port: int, target_ids: Iterable[str]) -> int:
    """Close those tabs without leaving Chromium with none (that would close the whole browser)."""
    wanted = set(target_ids)
    if not wanted:
        return 0
    # One at a time per browser: two sessions closing at once would each count the other's windows as
    # "what is left" and together close them all.
    async with _closing.setdefault(port, asyncio.Lock()), Cdp(port) as cdp:
        everything = {t["targetId"] for t in await cdp.pages()}
        closing = wanted & everything
        if closing and not (everything - closing):
            await cdp.call("Target.createTarget", {"url": "about:blank", "newWindow": True})
        for t in closing:
            try:
                await cdp.call("Target.closeTarget", {"targetId": t})
            except BoxError as e:
                if e.code != "cdp_error":
                    raise
        return len(closing)


async def window_of(port: int, target_id: str) -> tuple[tuple, tuple]:
    """Where the window of that tab is on the screen (left, top, width, height), and the page inside it
    (width and height in CSS pixels, device pixels per CSS pixel). Raises BoxError."""
    async with Cdp(port, timeout=3) as cdp:
        b = (await cdp.call("Browser.getWindowForTarget", {"targetId": target_id}))["bounds"]
        sid = (await cdp.call("Target.attachToTarget", {"targetId": target_id, "flatten": True}))["sessionId"]
        m = await cdp.call("Page.getLayoutMetrics", session_id=sid)
    css, device = m["cssLayoutViewport"], m["layoutViewport"]
    return ((b["left"], b["top"], b["width"], b["height"]),
            (css["clientWidth"], css["clientHeight"], device["clientWidth"] / css["clientWidth"]))


async def raise_window(port: int, target_id: str | None) -> bool:
    """Bring the window of that tab to the front (and make the tab active in its window)."""
    if not target_id:
        return False
    try:
        async with Cdp(port, timeout=5) as cdp:
            await cdp.call("Target.activateTarget", {"targetId": target_id})
        return True
    except BoxError:
        return False


async def capture(port: int, target_id: str, region: tuple | None = None, edge: int | None = None,
                  jpeg: int | None = None) -> tuple[bytes, dict]:
    """A screenshot of a tab's viewport, or of ``region`` (x, y, width, height in viewport CSS pixels, clipped to
    the viewport), scaled down so its long edge is at most ``edge`` pixels, as JPEG (``jpeg`` quality) or PNG.
    The page is not resized or re-laid out: what a person watching sees does not change. Returns the image and
    ``{"width", "height", "css_width", "css_height", "scale"}``. Raises BoxError."""
    async with Cdp(port, timeout=15) as cdp:
        sid = (await cdp.call("Target.attachToTarget", {"targetId": target_id, "flatten": True}))["sessionId"]
        try:
            m = await cdp.call("Page.getLayoutMetrics", session_id=sid)
            vv, device = m["cssVisualViewport"], m.get("visualViewport") or m["cssVisualViewport"]
            vw, vh = vv["clientWidth"], vv["clientHeight"]
            dpr = (device.get("clientWidth") or vw) / vw if vw else 1.0
            x, y, w, h = region if region else (0, 0, vw, vh)
            x0, y0 = max(0.0, float(x)), max(0.0, float(y))
            x1, y1 = min(float(vw), float(x) + float(w)), min(float(vh), float(y) + float(h))
            if x1 - x0 < 1 or y1 - y0 < 1:
                raise BoxError("invalid_arguments", "That region is outside the visible page: scroll it into view, "
                                                    f"or pick one inside 0,0 to {vw:.0f},{vh:.0f}.")
            w, h = x1 - x0, y1 - y0
            scale = min(1.0, edge / max(w, h)) if edge else 1.0
            params: dict = {"format": "jpeg" if jpeg else "png", "fromSurface": True,
                            "clip": {"x": vv["pageX"] + x0, "y": vv["pageY"] + y0, "width": w, "height": h,
                                     "scale": scale / (dpr or 1.0)}}
            if jpeg:
                params["quality"] = int(jpeg)
            data = base64.b64decode((await cdp.call("Page.captureScreenshot", params, session_id=sid))["data"])
        finally:
            with contextlib.suppress(BoxError):
                await cdp.call("Target.detachFromTarget", {"sessionId": sid})
    return data, {"css_width": round(w), "css_height": round(h), "scale": round(scale, 3)}


# ---------------------------------------------------------------------- box secrets: typing and password fields

_PASSWORD_VALUES_JS = """(() => {
  const out = [];
  const walk = (root, depth) => {
    if (depth > 4) return;
    try {
      for (const el of root.querySelectorAll('input[type=password]')) if (el.value) out.push(el.value);
      for (const host of root.querySelectorAll('*')) if (host.shadowRoot) walk(host.shadowRoot, depth + 1);
      for (const f of root.querySelectorAll('iframe, frame')) {
        try { if (f.contentDocument) walk(f.contentDocument, depth + 1); } catch (e) {}
      }
    } catch (e) {}
  };
  walk(document, 0);
  return out;
})()"""


async def password_values(port: int, target_id: str) -> list[str]:
    """The values of the password fields of a tab (its document, open shadow roots and same-origin frames),
    so they can be taken out of what an agent reads. They never leave TrumanBox."""
    async with Cdp(port, timeout=3) as cdp:
        sid = (await cdp.call("Target.attachToTarget", {"targetId": target_id, "flatten": True}))["sessionId"]
        try:
            r = await cdp.call("Runtime.evaluate", {"expression": _PASSWORD_VALUES_JS, "returnByValue": True},
                               session_id=sid)
        finally:
            with contextlib.suppress(BoxError):
                await cdp.call("Target.detachFromTarget", {"sessionId": sid})
    value = (r.get("result") or {}).get("value")
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


_ACTIVE_JS = """((nonce, take) => {
  let a = document.activeElement;
  while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
  if (a && a.__trumanboxFill === nonce) {
    if (!take) return {state: 'ok'};
    delete a.__trumanboxFill;
    return {state: 'ok', value: ('value' in a) ? String(a.value) : String(a.innerText || '')};
  }
  if (a && (a.tagName === 'IFRAME' || a.tagName === 'FRAME')) return {state: 'frame'};
  return {state: 'lost'};
})(%s, %s)"""

# Windows virtual key codes and DOM codes of the characters a page's key handlers most often look at.
_KEYS = {"-": (189, "Minus"), ".": (190, "Period"), " ": (32, "Space"), "/": (191, "Slash"),
         "_": (189, "Minus"), "@": (50, "Digit2"), ",": (188, "Comma")}


def _key(ch: str) -> dict:
    if ch.isascii() and ch.isdigit():
        vk, code = ord(ch), f"Digit{ch}"
    elif ch.isascii() and ch.isalpha():
        vk, code = ord(ch.upper()), f"Key{ch.upper()}"
    elif ch in _KEYS:
        vk, code = _KEYS[ch]
    else:
        return {"key": ch}
    return {"key": ch, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}


# Which documents the keyboard focus goes through, from the tab's top document down to the focused element:
# their origins, read in an isolated world. The page's own scripts can replace JSON, Object.assign or anything
# else in its main world, so what a main-world script reports (the fill probe) could name any origin; here
# they can change nothing. A cross-origin frame cannot be entered from its parent: the frame element is left
# in this world's global for the caller, which goes on inside that frame.
_FOCUS_WORLD = "trumanbox-focus"
_FOCUS_CHAIN_JS = """(() => {
  const origins = []; let doc = document;
  for (let depth = 0; depth < 16; depth++) {
    origins.push(doc.defaultView ? String(doc.defaultView.origin) : 'null');
    let a = doc.activeElement;
    while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
    if (a && (a.tagName === 'IFRAME' || a.tagName === 'FRAME')) {
      let inner = null;
      try { inner = a.contentDocument; } catch (e) {}
      if (inner) { doc = inner; continue; }
      globalThis.__trumanboxFrame = a;
      return JSON.stringify({origins, frame: true});
    }
    return JSON.stringify({origins, frame: false});
  }
  return JSON.stringify({origins, frame: false});
})()"""
_FOCUS_HOPS = 8


class _FocusChain:
    """Reads where the keyboard focus of a tab is, frame by frame, without trusting the page (see above).
    Worlds and the sessions of out-of-process frames are kept for the life of one fill."""

    def __init__(self, cdp: "Cdp", session_id: str):
        self.cdp, self.top = cdp, session_id
        self.worlds: dict[tuple[str, str], int] = {}
        self.sessions: dict[str, str] = {}  # frame id of an out-of-process frame -> its session

    async def _world(self, sid: str, frame_id: str) -> int:
        key = (sid, frame_id)
        if key not in self.worlds:
            r = await self.cdp.call("Page.createIsolatedWorld", {"frameId": frame_id, "worldName": _FOCUS_WORLD},
                                    session_id=sid)
            self.worlds[key] = r["executionContextId"]
        return self.worlds[key]

    async def _eval(self, sid: str, ctx: int, expression: str, by_value: bool = True) -> dict:
        r = await self.cdp.call("Runtime.evaluate", {"expression": expression, "contextId": ctx,
                                                     "returnByValue": by_value}, session_id=sid)
        if r.get("exceptionDetails"):
            raise BoxError("fill_failed", "Could not tell where the keyboard focus is. Nothing more was typed.")
        return r.get("result") or {}

    async def origins(self) -> list[str]:
        """The origins from the top document to the one that holds the focus. Raises BoxError when that
        cannot be told (fail closed)."""
        sid = self.top
        frame_id = (await self.cdp.call("Page.getFrameTree", session_id=sid))["frameTree"]["frame"]["id"]
        chain: list[str] = []
        for _ in range(_FOCUS_HOPS):
            ctx = await self._world(sid, frame_id)
            info = json.loads((await self._eval(sid, ctx, _FOCUS_CHAIN_JS)).get("value") or "{}")
            chain += [str(o) for o in info.get("origins") or []]
            if not info.get("frame"):
                return chain
            handle = await self._eval(sid, ctx, "globalThis.__trumanboxFrame", by_value=False)
            if not handle.get("objectId"):
                break
            node = (await self.cdp.call("DOM.describeNode", {"objectId": handle["objectId"]}, session_id=sid))["node"]
            with contextlib.suppress(BoxError):
                await self.cdp.call("Runtime.releaseObject", {"objectId": handle["objectId"]}, session_id=sid)
            child = node.get("frameId")
            if not child:
                break
            try:  # a frame of another origin rendered by the same process
                await self._world(sid, child)
                frame_id = child
                continue
            except BoxError:
                pass
            if child not in self.sessions:  # rendered by its own process: its own target, same id as the frame
                self.sessions[child] = (await self.cdp.call("Target.attachToTarget",
                                                            {"targetId": child, "flatten": True}))["sessionId"]
            sid, frame_id = self.sessions[child], child
        raise BoxError("fill_failed", "Could not tell which page the keyboard focus is in. Nothing more was typed.")

    async def close(self) -> None:
        for sid in self.sessions.values():
            with contextlib.suppress(BoxError):
                await self.cdp.call("Target.detachFromTarget", {"sessionId": sid})


async def type_into_focused(port: int, target_id: str, nonce: str, text: str, allow: Callable[[str], bool],
                            delay_ms: int = 0, expected_origin: str | None = None) -> dict:
    """Type ``text`` key by key into the element of tab ``target_id`` that was focused and marked with
    ``nonce``. Returns ``{"state": "ok" | "frame", "value": what the field holds afterwards (None when the
    field is inside a frame), "origin": the origin of the document that holds the focus}``.

    ``allow(origin)`` decides where the text may go. Before the first key and again before every key, the
    origins of every document between the tab and the focused element are read in an isolated world (the
    page cannot fake them) and each must be allowed: a page of another site can neither pass itself off as an
    allowed one nor frame an allowed page and move the focus to a field of its own. Raises BoxError
    ``site_not_allowed`` (nothing typed), ``fill_lost_focus`` when the focus is gone or moved (typing stops
    there). ``expected_origin`` is the origin of the field that was focused: when the focus is now in a document
    of another origin, nothing is typed. The text and the value are for the caller only: never log or return
    them."""
    async with Cdp(port, timeout=10) as cdp:
        sid = (await cdp.call("Target.attachToTarget", {"targetId": target_id, "flatten": True}))["sessionId"]
        focus = _FocusChain(cdp, sid)
        try:
            with contextlib.suppress(BoxError):  # the page believes it has focus even if its window is behind
                await cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True}, session_id=sid)
            probe = _ACTIVE_JS % (json.dumps(nonce), "false")
            state = ((await cdp.call("Runtime.evaluate", {"expression": probe, "returnByValue": True},
                                     session_id=sid)).get("result") or {}).get("value") or {}
            if state.get("state") not in ("ok", "frame"):
                raise BoxError("fill_lost_focus", "The field lost the keyboard focus before typing began (the "
                                                  "page moved it). Nothing was typed. Look with browser_snapshot "
                                                  "and try again.")
            chain = await focus.origins()
            refused = next((o for o in chain if not allow(o)), None)
            if refused is not None:
                raise BoxError("site_not_allowed", "", origin=refused, chain=chain)
            if expected_origin is not None and chain[-1] != expected_origin:
                raise BoxError("fill_lost_focus", "The keyboard focus moved out of the field, to a page of another "
                                                  "origin, before typing began. Nothing was typed. Look with "
                                                  "browser_snapshot and try again.")
            for i, ch in enumerate(text):
                if i and await focus.origins() != chain:
                    raise BoxError("fill_lost_focus", "The keyboard focus moved to another page or frame while "
                                                      "typing, so typing stopped part way. Look with "
                                                      "browser_snapshot before trying again.")
                key = _key(ch)
                await cdp.call("Input.dispatchKeyEvent", {"type": "keyDown", "text": ch, "unmodifiedText": ch, **key},
                               session_id=sid)
                await cdp.call("Input.dispatchKeyEvent", {"type": "keyUp", **key}, session_id=sid)
                if delay_ms:
                    await asyncio.sleep(delay_ms / 1000)
            if state.get("state") == "frame":
                return {"state": "frame", "value": None, "origin": chain[-1]}
            done = ((await cdp.call("Runtime.evaluate", {"expression": _ACTIVE_JS % (json.dumps(nonce), "true"),
                                                         "returnByValue": True}, session_id=sid))
                    .get("result") or {}).get("value") or {}
            return {"state": done.get("state", "lost"), "value": done.get("value"), "origin": chain[-1]}
        finally:
            await focus.close()
            with contextlib.suppress(BoxError):
                await cdp.call("Target.detachFromTarget", {"sessionId": sid})
