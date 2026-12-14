"""CDP filter: each session's Playwright sees ONLY its own tabs of the shared Chromium.

Playwright MCP is started with ``--cdp-endpoint ws://127.0.0.1:<port>/devtools/browser/<secret>``.
For every Playwright connection the filter opens one to the box's Chromium and relays messages,
except:

- **foreign tabs**: browser-level news about tabs that are not this session's (``targetCreated``,
  ``attachedToTarget``, ``targetInfoChanged``, ``getTargets``) never reach Playwright. If Chromium
  left one of them waiting for the debugger, the filter resumes it and detaches. Tab lists, tab
  indexes, the "current tab" and snapshots therefore only know the session's own tabs.
- **own tabs**: the ones the session creates (``Target.createTarget``, always as a NEW WINDOW) and
  everything born from them (popups, ``target=_blank``, even ``noopener``: Chromium sets ``openerId``).
- **focus**: while somebody else holds the screen, this session's ``Page.bringToFront`` and
  ``Target.activateTarget`` are answered "ok" without being sent, and if the session opens a window
  the focus holder's window is raised again.
- **Chrome profile**: before a new tab, the box's pinned profile is brought to the front (Chrome opens new
  tabs in the profile of the window used last; trumanbox/profiles.py).
- ``Browser.close`` never passes: the browser belongs to everybody.
- **credential pages** (``guard.agent_may_open``): navigations and new tabs to the browser's password manager,
  its settings and its other internal pages are refused; an own tab that gets there anyway (history, a
  redirect, keys typed on the screen) is closed, and until it is, nothing on it is read or clicked.

While the session has a ``createTarget`` in flight, news about unknown tabs is held back until the
reply arrives (Chromium announces the attach BEFORE answering with the target id).

The listener binds to loopback only and each session's endpoint carries an unguessable path, so the
raw CDP never leaves the machine.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import secrets as _secrets
from typing import Awaitable, Callable

import aiohttp
from aiohttp import web

from . import guard, windows
from .windows import BoxState, debugger_url

log = logging.getLogger("trumanbox.mcp.cdp")

INTERNAL_ID = 10 ** 9  # ids of the filter's own requests (Playwright's are small)
TARGET_EVENTS = ("Target.targetCreated", "Target.targetInfoChanged", "Target.attachedToTarget")
# What Playwright may not do in a tab that shows a page agents may not open: read it, script it, or give it input.
_READ_DOMAINS = ("DOM.", "DOMSnapshot.", "Accessibility.", "Input.", "CSS.", "Debugger.", "IndexedDB.",
                 "DOMStorage.", "Storage.", "CacheStorage.")
_READ_METHODS = {"Runtime.evaluate", "Runtime.callFunctionOn", "Runtime.compileScript", "Runtime.runScript",
                 "Runtime.getProperties", "Runtime.queryObjects", "Runtime.globalLexicalScopeNames",
                 "Page.captureScreenshot", "Page.captureSnapshot", "Page.printToPDF", "Page.getResourceContent",
                 "Page.searchInResource", "Network.getResponseBody", "Network.getCookies", "IO.read"}


def _reads(method: str | None) -> bool:
    return bool(method) and (method in _READ_METHODS or method.startswith(_READ_DOMAINS))


class CdpFilter:
    """One per MCP session. Ownership lives in ``BoxState``, so it survives Playwright restarts."""

    def __init__(self, state: BoxState, session_id: str, cdp_port: int):
        self.state = state
        self.session_id = session_id
        self.cdp_port = cdp_port
        self.last_target: str | None = None  # last own tab Playwright did something in
        self.connections: set[_Connection] = set()
        self.blocked_count = 0  # how many times one of the session's tabs reached a page agents may not open
        self.on_blocked: Callable[[], Awaitable[None]] | None = None  # after such a tab is closed
        # before a new tab of this session: bring the box's pinned Chrome profile to the front (runtime.keep_profile)
        self.before_create: Callable[[], Awaitable[object]] | None = None

    # ownership --------------------------------------------------------

    def is_mine(self, target_id: str | None) -> bool:
        return bool(target_id) and self.state.owns(self.session_id, target_id)

    def adopt(self, target_id: str, why: str) -> None:
        if not self.is_mine(target_id):
            log.info("%s: tab %s belongs to session %s (%s)", self.state.name, target_id[:8],
                     self.session_id, why)
            self.state.register(target_id, self.session_id)

    def forget(self, target_id: str) -> None:
        if self.is_mine(target_id):
            self.state.forget([target_id])
        if self.last_target == target_id:
            self.last_target = None

    def use(self, target_id: str | None) -> None:
        if target_id:
            self.last_target = target_id

    def focus_of_other(self) -> dict | None:
        return self.state.focus_of_other(self.session_id)

    def front_target(self) -> str | None:
        """The own tab worth raising: the last one used, or any own tab."""
        if self.last_target and self.is_mine(self.last_target):
            return self.last_target
        mine = sorted(self.state.owned_by(self.session_id))
        return mine[0] if mine else None

    # one Playwright connection ----------------------------------------

    async def serve(self, request: web.Request) -> web.WebSocketResponse:
        down = web.WebSocketResponse(max_msg_size=0, compress=False)
        await down.prepare(request)
        url = await debugger_url(self.cdp_port, timeout=5)
        if not url:
            log.warning("%s: filter could not reach Chromium", self.state.name)
            await down.close(code=1011, message=b"browser down")
            return down
        async with aiohttp.ClientSession() as http:
            try:
                up = await http.ws_connect(url, max_msg_size=0, compress=0)
            except (aiohttp.ClientError, OSError) as e:
                log.warning("%s: filter could not connect to Chromium (%r)", self.state.name, e)
                await down.close(code=1011, message=b"browser down")
                return down
            conn = _Connection(self, down, up)
            self.connections.add(conn)
            try:
                await conn.run()
            finally:
                self.connections.discard(conn)
        return down

    async def close(self) -> None:
        for conn in list(self.connections):
            await conn.close()


class _Connection:
    def __init__(self, f: CdpFilter, down: web.WebSocketResponse, up: aiohttp.ClientWebSocketResponse):
        self.f, self.down, self.up = f, down, up
        self.visible: set[str] = set()          # tabs Playwright knows about
        self.hidden: set[str] = set()           # foreign tabs, already decided
        self.hidden_sessions: set[str] = set()  # CDP sessionIds attached to foreign tabs
        self.session_target: dict[str, str] = {}  # CDP sessionId -> target id (own tabs)
        self.pending: dict[object, str] = {}    # Playwright request id -> what to do with the reply
        self.creating = 0
        self.held: list[dict] = []
        self.ids = itertools.count(INTERNAL_ID)
        self.blocked: set[str] = set()          # own tabs that show a page agents may not open
        self.closing: set[asyncio.Task] = set()

    async def run(self) -> None:
        pump = asyncio.create_task(self._from_browser_loop())
        try:
            async for frame in self.down:
                if frame.type == aiohttp.WSMsgType.TEXT:
                    await self._from_client(json.loads(frame.data))
        except (ConnectionError, aiohttp.ClientError) as e:
            log.info("%s: Playwright connection dropped (%r)", self.f.state.name, e)
        finally:
            pump.cancel()
            await self.close()

    async def close(self) -> None:
        for ws in (self.up, self.down):
            try:
                await ws.close()
            except Exception:  # noqa: BLE001 - closing a dead socket must never raise
                pass

    async def _to_browser(self, msg: dict) -> None:
        await self.up.send_str(json.dumps(msg))

    async def _to_client(self, msg: dict) -> None:
        await self.down.send_str(json.dumps(msg))

    async def _internal(self, method: str, params: dict, session_id: str | None = None) -> None:
        msg: dict = {"id": next(self.ids), "method": method, "params": params}
        if session_id:
            msg["sessionId"] = session_id
        await self._to_browser(msg)

    # Playwright -> Chromium -------------------------------------------

    async def _from_client(self, msg: dict) -> None:
        method, sid, id_ = msg.get("method"), msg.get("sessionId"), msg.get("id")
        params = msg.setdefault("params", {})
        if sid in self.session_target:
            self.f.use(self.session_target[sid])
        if method == "Browser.close":
            await self._to_client({"id": id_, "result": {}})
            return
        url = params.get("url") if method in ("Page.navigate", "Target.createTarget") else None
        if isinstance(url, str) and not guard.agent_may_open(url):
            log.warning("%s: session %s tried to open %s; refused", self.f.state.name, self.f.session_id, url[:120])
            await self._refuse(id_, sid, guard.refusal(url))
            return
        if sid and self.session_target.get(sid) in self.blocked and _reads(method):
            await self._refuse(id_, sid, "TrumanBox: this tab shows a page agents may not open (saved "
                                         "credentials); it is being closed.")
            return
        if method in ("Page.bringToFront", "Target.activateTarget") and self.f.focus_of_other():
            await self._to_client({"id": id_, "sessionId": sid, "result": {}} if sid
                                  else {"id": id_, "result": {}})
            return
        if method == "Target.createTarget" and not sid:
            if self.f.before_create is not None and not params.get("browserContextId"):
                try:  # Chrome opens it in the profile of the window used last, which a person may have changed
                    await self.f.before_create()
                except Exception as e:  # noqa: BLE001 - the tab is still opened
                    log.warning("%s: could not bring the pinned Chrome profile forward: %r", self.f.state.name, e)
            if not (params.get("forTab") or params.get("hidden") or params.get("background")):
                params["newWindow"] = True  # every new tab of a session is a window of its own
            self.pending[id_] = "create"
            self.creating += 1
        elif method == "Target.getTargets" and not sid:
            self.pending[id_] = "list"
        await self._to_browser(msg)

    async def _refuse(self, id_, sid: str | None, message: str) -> None:
        reply: dict = {"id": id_, "error": {"code": -32000, "message": message}}
        if sid:
            reply["sessionId"] = sid
        await self._to_client(reply)

    def _watch_url(self, info: dict) -> None:
        """An own tab that now shows a page agents may not open is closed (see guard.py)."""
        target, url = info.get("targetId"), info.get("url") or ""
        if not target:
            return
        if guard.agent_may_open(url):
            self.blocked.discard(target)
            return
        if target in self.blocked:
            return
        self.blocked.add(target)
        self.f.blocked_count += 1
        log.warning("%s: a tab of session %s reached %s; closing it", self.f.state.name, self.f.session_id,
                    url[:120])
        task = asyncio.create_task(self._close_blocked(target))
        self.closing.add(task)
        task.add_done_callback(self.closing.discard)

    async def _close_blocked(self, target: str) -> None:
        try:
            await windows.close_targets(self.f.cdp_port, [target])
        except Exception as e:  # noqa: BLE001 - the tab stays blocked for reading either way
            log.warning("%s: could not close tab %s: %s", self.f.state.name, target[:8], e)
        if self.f.on_blocked is not None:
            await self.f.on_blocked()

    # Chromium -> Playwright -------------------------------------------

    async def _from_browser_loop(self) -> None:
        try:
            async for frame in self.up:
                if frame.type == aiohttp.WSMsgType.TEXT:
                    await self._process(json.loads(frame.data))
        except (ConnectionError, aiohttp.ClientError) as e:
            log.info("%s: Chromium connection dropped (%r)", self.f.state.name, e)
        finally:
            # Chromium went away: drop Playwright too so it notices and the gateway can heal.
            await self.close()

    async def _process(self, msg: dict) -> None:
        id_, sid, method = msg.get("id"), msg.get("sessionId"), msg.get("method")
        if id_ is not None:
            if isinstance(id_, int) and id_ >= INTERNAL_ID:
                return
            what = self.pending.pop(id_, None) if not sid else None
            if what == "create":
                self.creating -= 1
                target = (msg.get("result") or {}).get("targetId")
                if target:
                    self.f.adopt(target, "created it")
                    self.f.use(target)
                    focus = self.f.focus_of_other()
                    if focus and focus.get("target"):
                        await self._internal("Target.activateTarget", {"targetId": focus["target"]})
                if not self.creating:
                    await self._release_held()  # in Chromium's order: before the reply
                await self._to_client(msg)
                return
            if what == "list" and "result" in msg:
                infos = msg["result"].get("targetInfos", [])
                msg["result"]["targetInfos"] = [t for t in infos if t.get("type") != "page"
                                                or self._decide(t) is True]
                for t in msg["result"]["targetInfos"]:
                    if t.get("type") == "page":
                        self._watch_url(t)
            await self._to_client(msg)
            return
        if sid:
            if sid in self.hidden_sessions:
                return
            target = self.session_target.get(sid)
            if target and method in ("Page.frameNavigated", "Page.navigatedWithinDocument"):
                params = msg.get("params") or {}
                frame = params.get("frame") or {}
                if method == "Page.frameNavigated" and not frame.get("parentId"):
                    self._watch_url({"targetId": target, "url": frame.get("url", "")})
                elif method == "Page.navigatedWithinDocument" and params.get("frameId") == target:
                    self._watch_url({"targetId": target, "url": params.get("url", "")})
            await self._to_client(msg)
            return
        # browser-level event (no sessionId)
        params = msg.get("params") or {}
        if method in TARGET_EVENTS:
            info = params.get("targetInfo") or {}
            if info.get("type") != "page":
                await self._to_client(msg)
                return
            mine = self._decide(info)
            if mine is None:
                self.held.append(msg)
            elif mine:
                self._watch_url(info)
                if method == "Target.attachedToTarget":
                    self.session_target[params["sessionId"]] = info["targetId"]
                await self._to_client(msg)
            elif method == "Target.attachedToTarget":
                s = params["sessionId"]
                self.hidden_sessions.add(s)
                if params.get("waitingForDebugger"):
                    await self._internal("Runtime.runIfWaitingForDebugger", {}, s)
                await self._internal("Target.detachFromTarget", {"sessionId": s})
            return
        if method in ("Target.targetDestroyed", "Target.targetCrashed"):
            target = params.get("targetId")
            self.blocked.discard(target)
            if target in self.visible:
                if method == "Target.targetDestroyed":
                    self.visible.discard(target)
                    self.f.forget(target)
                await self._to_client(msg)
            else:
                self.hidden.discard(target)
                self.held = [h for h in self.held
                             if ((h.get("params") or {}).get("targetInfo") or {}).get("targetId") != target]
            return
        if method == "Target.detachedFromTarget":
            s = params.get("sessionId")
            if s in self.hidden_sessions:
                self.hidden_sessions.discard(s)
                return
            self.session_target.pop(s, None)
        await self._to_client(msg)

    def _decide(self, info: dict) -> bool | None:
        """True: this session's tab. False: foreign. None: unknown yet (a createTarget is in flight)."""
        target = info.get("targetId")
        if target in self.visible or self.f.is_mine(target):
            self.visible.add(target)
            return True
        if target in self.hidden:
            return False
        opener = info.get("openerId")
        if opener and (opener in self.visible or self.f.is_mine(opener)):
            self.f.adopt(target, f"opened by {opener[:8]}")
            self.visible.add(target)
            return True
        if self.creating and not self.f.state.owner(target):
            return None
        self.hidden.add(target)
        return False

    async def _release_held(self) -> None:
        held, self.held = self.held, []
        for msg in held:
            await self._process(msg)


class FilterHub:
    """Loopback websocket listener shared by all sessions; one secret path per session."""

    def __init__(self) -> None:
        self._filters: dict[str, CdpFilter] = {}
        self._runner: web.AppRunner | None = None
        self._port: int | None = None
        self._starting = asyncio.Lock()

    async def _start(self) -> None:
        async with self._starting:
            if self._runner is not None:
                return
            app = web.Application()
            app.router.add_get("/devtools/browser/{secret}", self._handle)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            self._port = runner.addresses[0][1]
            self._runner = runner

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        f = self._filters.get(request.match_info["secret"])
        if f is None:
            return web.Response(status=404)
        return await f.serve(request)

    async def register(self, f: CdpFilter) -> tuple[str, Callable[[], None]]:
        """Return the endpoint URL for this filter and a function that withdraws it."""
        await self._start()
        secret = _secrets.token_urlsafe(24)
        self._filters[secret] = f
        return (f"ws://127.0.0.1:{self._port}/devtools/browser/{secret}",
                lambda: self._filters.pop(secret, None))

    async def close(self) -> None:
        for f in list(self._filters.values()):
            await f.close()
        self._filters.clear()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
