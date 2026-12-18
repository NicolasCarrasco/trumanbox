"""MCP sessions and the Playwright MCP child behind each one.

A session is what one MCP client holds on one box. It owns windows (through the CDP filter), may
hold the focus or the exclusive lock, and lazily gets one ``@playwright/mcp`` child process (stdio)
connected to its own filtered CDP endpoint. ``initialize`` and ``tools/list`` never start a child:
they are answered from a catalog cached per ``@playwright/mcp`` version.

A client of the single ``/mcp`` endpoint holds a ``HubSession`` instead: it owns nothing itself and
lazily opens one ordinary session in each box it touches, so everything above holds per box.

Self-healing, as in the private original: before each browser call the child is relaunched if
Chromium changed; if the child dies or loses the browser mid-call the box is revived and the call
is retried ONCE, and only if it is read-only or idempotent. A call over the timeout is cut.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib
import inspect
import json
import logging
import os
import re
import secrets as _secrets
import shutil
import time
from pathlib import Path
from typing import Any

from .. import config, handoff, vault
from . import pace as _pace, windows
from .cdp_filter import CdpFilter, FilterHub
from .windows import BoxError, BoxState

log = logging.getLogger("trumanbox.mcp")

CALL_TIMEOUT_S = float(os.environ.get("TRUMANBOX_CALL_TIMEOUT_S", "300"))
REAP_EVERY_S = float(os.environ.get("TRUMANBOX_MCP_REAP_SECONDS", "30"))
CHILD_IDLE_S = float(os.environ.get("TRUMANBOX_PLAYWRIGHT_IDLE_S", "600"))
# A session with no windows and no Playwright process holds nothing worth keeping: it ends sooner.
EMPTY_SESSION_IDLE_S = float(os.environ.get("TRUMANBOX_EMPTY_SESSION_IDLE_S", "900"))
MAX_SESSIONS_PER_BOX = int(os.environ.get("TRUMANBOX_MAX_SESSIONS_PER_BOX", "64"))
MAX_HUB_SESSIONS = int(os.environ.get("TRUMANBOX_MAX_HUB_SESSIONS", "256"))  # sessions of the single /mcp endpoint
# A client that starts a new session while its older ones sit unused has left those behind (`claude -p`
# never says goodbye). A session is "quiet" after QUIET_SESSION_S without a call; the same client keeps
# at most KEEP_QUIET_SESSIONS of them per box, the most recently used.
# The page tools act through the page's structure and the screen's pointer never moves. For whoever is
# watching, it is glided to the element first (per box: show_pointer; 0 here turns it off everywhere).
SHOW_POINTER = os.environ.get("TRUMANBOX_SHOW_POINTER", "1") != "0"
POINTER_TOOLS = {"browser_click": "target", "browser_hover": "target", "browser_type": "target",
                 "browser_drag": "startTarget"}
_POINTER_BOX = re.compile(r"\[box=(-?[\d.]+),(-?[\d.]+),([\d.]+),([\d.]+)\]")
QUIET_SESSION_S = float(os.environ.get("TRUMANBOX_QUIET_SESSION_S", "120"))
KEEP_QUIET_SESSIONS = int(os.environ.get("TRUMANBOX_KEEP_QUIET_SESSIONS", "2"))
# Lanes: subagents of one client share its MCP session, so each can name a lane to get windows and an active
# tab of its own (``Session.lane_session``). A lane is a session of its own under the client's.
MAX_LANES = int(os.environ.get("TRUMANBOX_MAX_LANES", "16"))
LANE_MAX_CHARS = 64
PLAYWRIGHT_CAPS = os.environ.get("TRUMANBOX_PLAYWRIGHT_CAPS", "vision,pdf")
# Playwright tools agents do not get. browser_run_code_unsafe runs its code in the Playwright MCP process, not in
# the page: a few lines reach Node's own modules from there, and with them every file the TrumanBox service can
# read (other boxes' profiles, the vault's key). TRUMANBOX_ALLOW_RUN_CODE=1 lists it again, for trusted agents.
HIDDEN_TOOLS = frozenset({"browser_run_code_unsafe"})  # offered only with the setting allow_run_code


def hidden_tools() -> frozenset:
    """Playwright tools agents are not offered now (settings.json ``allow_run_code``, TRUMANBOX_ALLOW_RUN_CODE)."""
    from .. import settings
    return frozenset() if settings.get("allow_run_code") else HIDDEN_TOOLS
CHILD_INIT = {"protocolVersion": "2025-06-18", "capabilities": {},
              "clientInfo": {"name": "trumanbox", "version": "1"}}

# Playwright errors that mean "the connection to Chromium broke", not "the page said no".
CONNECTION_ERROR = re.compile(
    r"has been closed|Target closed|ECONNREFUSED|ECONNRESET|connectOverCDP|WebSocket (error|is not open)"
    r"|Session closed|Browser closed|socket hang up|browser has disconnected|Connection closed", re.I)
ALWAYS_RETRYABLE = {"browser_navigate", "browser_snapshot", "browser_take_screenshot"}


# ---------------------------------------------------------------------- Playwright MCP child

def playwright_command() -> tuple[list[str], str]:
    """(argv prefix that runs ``@playwright/mcp``, its version)."""
    candidates = []
    if os.environ.get("TRUMANBOX_PLAYWRIGHT_MCP"):
        candidates.append(Path(os.environ["TRUMANBOX_PLAYWRIGHT_MCP"]))
    here = Path(__file__).resolve()
    for base in (*here.parents[2:5], Path.cwd(), Path("/opt/trumanbox"), Path("/usr/local/lib"),
                 Path("/usr/lib")):
        candidates.append(base / "node_modules" / "@playwright" / "mcp" / "cli.js")
    for cli in candidates:
        if cli.is_file():
            cli = cli.resolve()
            try:
                version = json.loads((cli.parent / "package.json").read_text())["version"]
            except (OSError, ValueError, KeyError):
                version = "unknown"
            node = os.environ.get("TRUMANBOX_NODE") or shutil.which("node") or "node"
            return [node, str(cli)], version
    raise BoxError("playwright_missing",
                    "@playwright/mcp is not installed. Run `npm install` in the TrumanBox directory or "
                    "point TRUMANBOX_PLAYWRIGHT_MCP at its cli.js.")


class ChildGone(Exception):
    pass


class Child:
    """One ``@playwright/mcp`` process speaking MCP over stdio."""

    def __init__(self, proc: asyncio.subprocess.Process):
        self.proc = proc
        self._pending: dict[int, asyncio.Future] = {}
        self._next = 0
        self._reader = asyncio.create_task(self._read())

    @classmethod
    async def start(cls, argv: list[str], cwd: Path | None = None, stderr_path: Path | None = None) -> "Child":
        stderr: Any = asyncio.subprocess.DEVNULL
        if stderr_path is not None:
            try:
                stderr_path.parent.mkdir(parents=True, exist_ok=True)
                stderr = open(stderr_path, "ab")
            except OSError:
                pass
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=stderr,
                cwd=str(cwd) if cwd and cwd.is_dir() else None, limit=256 * 1024 * 1024)
        finally:
            if hasattr(stderr, "close"):
                stderr.close()
        child = cls(proc)
        try:
            reply = await child.request("initialize", CHILD_INIT, timeout=60)
            if "result" not in reply:
                raise ChildGone("Playwright MCP rejected initialize")
            child.notify("notifications/initialized")
        except BaseException:
            await child.kill()
            raise
        child.init_result = reply["result"]
        return child

    @property
    def alive(self) -> bool:
        return self.proc.returncode is None

    async def _read(self) -> None:
        assert self.proc.stdout is not None
        try:
            while line := await self.proc.stdout.readline():
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if "method" in msg:
                    if "id" in msg:  # we declare no client capabilities; refuse server requests
                        self._write({"jsonrpc": "2.0", "id": msg["id"],
                                     "error": {"code": -32601, "message": "Method not found"}})
                    continue
                fut = self._pending.pop(msg.get("id"), None)
                if fut is not None and not fut.done():
                    fut.set_result(msg)
        except (OSError, ValueError) as e:
            log.warning("reading Playwright MCP failed: %r", e)
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ChildGone("Playwright MCP exited"))
            self._pending.clear()

    def _write(self, msg: dict) -> None:
        if not self.alive or self.proc.stdin is None or self.proc.stdin.is_closing():
            raise ChildGone("Playwright MCP is not running")
        try:
            self.proc.stdin.write(json.dumps(msg).encode() + b"\n")
        except (OSError, RuntimeError) as e:
            raise ChildGone(str(e)) from e

    def notify(self, method: str, params: dict | None = None) -> None:
        msg: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)

    async def request(self, method: str, params: dict | None = None, timeout: float | None = None) -> dict:
        """Send a request and return the whole JSON-RPC reply. Raises ChildGone or TimeoutError."""
        self._next += 1
        id_ = self._next
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[id_] = fut
        try:
            self._write({"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})
            return await asyncio.wait_for(fut, timeout)
        except asyncio.CancelledError:
            try:
                self.notify("notifications/cancelled", {"requestId": id_, "reason": "client went away"})
            except ChildGone:
                pass
            raise
        finally:
            self._pending.pop(id_, None)

    async def kill(self) -> None:
        if self.alive:
            try:
                self.proc.terminate()
                await asyncio.wait_for(self.proc.wait(), 5)
            except (asyncio.TimeoutError, ProcessLookupError):
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
        try:
            await asyncio.wait_for(self._reader, 5)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            self._reader.cancel()


class Catalog:
    """What ``@playwright/mcp`` answers to ``tools/list``, cached per version (memory and disk)."""

    def __init__(self) -> None:
        self._data: dict | None = None
        self._lock = asyncio.Lock()

    @staticmethod
    def _path(version: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", f"{version}-{PLAYWRIGHT_CAPS}")
        return config.data_dir() / "cache" / f"playwright-mcp-{safe}.json"

    async def get(self) -> dict:
        """``{"version", "tools"}``. Starts a throwaway child (no browser) only on a cache miss."""
        argv, version = playwright_command()
        if not (self._data and self._data.get("version") == version):
            async with self._lock:
                await self._load(argv, version)
        hidden = hidden_tools()
        return {**self._data, "tools": [t for t in self._data["tools"] if t.get("name") not in hidden]}

    async def _load(self, argv: list, version: str) -> None:
        if self._data and self._data.get("version") == version:
            return
        path = self._path(version)
        try:
            data = json.loads(path.read_text())
            if data.get("version") != version or not data.get("tools"):
                raise ValueError
        except (OSError, ValueError):
            log.info("listing the tools of @playwright/mcp %s (first use)", version)
            child = await Child.start([*argv, "--caps", PLAYWRIGHT_CAPS])
            try:
                reply = await child.request("tools/list", {}, timeout=60)
            finally:
                await child.kill()
            data = {"version": version, "tools": reply["result"]["tools"]}
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(data))
                tmp.replace(path)
            except OSError:
                pass
        self._data = data

    async def tool(self, name: str) -> dict | None:
        for t in (await self.get())["tools"]:
            if t.get("name") == name:
                return t
        return None


def is_connection_error(reply: dict) -> bool:
    result = reply.get("result") or {}
    if "error" in reply:
        text = json.dumps(reply["error"])
    elif result.get("isError"):
        text = " ".join(c.get("text", "") for c in result.get("content", []) if isinstance(c, dict))
    else:
        return False
    return bool(CONNECTION_ERROR.search(text))


def pointer_spot(reply: dict, ref: str, window: tuple, viewport: tuple) -> tuple[int, int, str] | None:
    """Where on the screen the element ``ref`` is, from a ``browser_snapshot`` taken with ``boxes``: its
    centre in screen pixels and the page title. ``window`` is the browser window on the screen (left,
    top, width, height) and ``viewport`` the page inside it (width, height in CSS pixels, device pixels
    per CSS pixel). None when there is nothing to point at: an error, an element the snapshot does not
    have, or one outside the visible part of the page."""
    try:
        result = reply["result"]
        if result.get("isError"):
            return None
        text = "".join(c.get("text", "") for c in result["content"] if c.get("type") == "text")
        line = next(line for line in text.splitlines() if f"[ref={ref}]" in line)
        bx, by, bw, bh = map(float, _POINTER_BOX.search(line).groups())
        (left, top, _, height), (vw, vh, scale) = window, viewport
        cx, cy = bx + bw / 2, by + bh / 2
        if not (0 <= cx < vw and 0 <= cy < vh):
            return None
        title = re.search(r"^- Page Title: (.*)$", text, re.M)
        # The page sits at the bottom of its window, under the tabs and the address bar.
        return (round(left + cx * scale), round(top + height - vh * scale + cy * scale),
                title.group(1).strip() if title else "")
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, StopIteration):
        return None


# ---------------------------------------------------------------------- session

class Session:
    def __init__(self, gateway: "Gateway", box: config.Box, client: str, handle: str | None = None,
                 identity: tuple[str, str] | None = None, parent: "Session | None" = None,
                 lane: str | None = None):
        self.gateway = gateway
        self.box = box
        # A lane (``lane_session``): its own windows, active tab and Playwright, under the client's session
        # (``parent``), which holds the screen focus, the exclusive lock and the handoffs for all its lanes.
        self.parent = parent
        self.lane = lane
        self.lanes: dict[str, Session] = {}  # lane name -> the lane's session (only on a session without parent)
        # (clientInfo name, remote address[, box token id]): who opened it, when it is known
        self.identity = identity
        self.grant_id = "global"  # the agent token that opened it: only that token is served this session
        self.scope: frozenset | None = None  # the boxes that token reaches (None: every box)
        self.tabs_warned = 0  # tab count of the last "too many tabs" note (tools._after_browser)
        self.last_snap: dict | None = None  # {"url", "plain"}: the last whole snapshot, for diffs (tools._lean)
        self.site_notes_shown: set = set()  # (site, note) already shown to this session (tools._site_notes)
        self.screen_scale: float | None = None  # screen pixels per pixel of the last screen_capture image
        self.secret = _secrets.token_urlsafe(32)  # the Mcp-Session-Id; never shown to anybody else
        self.id = hashlib.sha256(self.secret.encode()).hexdigest()[:8]  # public id: panel, logs, state
        self.client = client
        self.handle = handle  # stateless clients: the Trumanbox-Session value this session stands for
        self.protocol = ""
        self.created = self.last_used = time.time()
        self.busy = 0
        self.closed = False
        self.state: BoxState = gateway.state(box)
        self.filter = CdpFilter(self.state, self.id, box.cdp_port)
        self.filter.on_blocked = self._clear_clipboard
        self.filter.before_create = self._keep_profile
        self._endpoint: str | None = None
        self._withdraw = lambda: None
        self._child: Child | None = None
        self._browser_id: str | None = None
        self._lifecycle = asyncio.Lock()
        self.calls: dict[Any, asyncio.Task] = {}  # client request id -> running tools/call

    @property
    def spool(self) -> Path:
        """Where this session's Playwright writes its files: private to the daemon (inside the vault directory,
        out of the box user's reach). After each call TrumanBox publishes them to the box's output folder,
        scrubbed of secrets (tools._publish_outputs); console logs never leave it. Deleted when the session ends."""
        return vault.vault_dir() / "spool" / f"{self.box.name}-{self.id}"

    @property
    def who(self) -> str:
        return f"{self.client} (session {self.id})"

    def touch(self) -> None:
        self.last_used = time.time()
        if self.parent is not None:
            self.parent.touch()  # a lane at work keeps its client's session alive

    @property
    def owner_id(self) -> str:
        """The id the box's focus and exclusive lock know: the client's session, for a lane as for itself."""
        return self.parent.id if self.parent is not None else self.id

    def live_lanes(self) -> dict[str, "Session"]:
        self.lanes = {name: s for name, s in self.lanes.items() if not s.closed}
        return self.lanes

    def lane_session(self, lane: str | None) -> "Session":
        """The session that serves ``lane``: this one without a lane, else the lane's own (opened now if needed).

        Two subagents of one client send their calls through the same MCP session; with one Playwright and one
        set of windows they would share the active tab and navigate each other's pages. A lane gets its own."""
        if not lane:
            return self
        if self.parent is not None:
            return self.parent.lane_session(lane)
        s = self.live_lanes().get(lane)
        if s is None or s.box.index != self.box.index:
            if len(self.lanes) >= MAX_LANES:
                raise BoxError("too_many_lanes", f"This session already has {MAX_LANES} lanes in box "
                                                 f"'{self.box.name}'. Release one (box_release with its lane) "
                                                 f"or reuse a lane name.", lanes=sorted(self.lanes))
            s = self.lanes[lane] = self.gateway.open_lane(self, lane)
        return s

    async def _clear_clipboard(self) -> None:
        """One of this session's tabs reached a credential page: "Copy password" may have been pressed."""
        clear = getattr(self.gateway.runtime, "clear_clipboard", None)
        if clear is not None:
            try:
                await clear(self.box)
            except Exception as e:  # noqa: BLE001 - closing the tab is what matters
                log.warning("%s: could not clear the clipboard: %s", self.box.name, e)

    async def _keep_profile(self) -> None:
        """Before a new tab: the box's pinned Chrome profile in front (runtime.keep_profile)."""
        keep = getattr(self.gateway.runtime, "keep_profile", None)
        if keep is not None and inspect.iscoroutinefunction(keep):
            await keep(self.box)

    def windows(self) -> set[str]:
        return self.state.owned_by(self.id)

    # ------------------------------------------------------------------ child lifecycle

    async def _kill_child(self) -> None:
        child, self._child = self._child, None
        if child is not None:
            await child.kill()

    async def _spawn(self) -> Child:
        argv, _ = playwright_command()
        if self._endpoint is None:
            self._endpoint, self._withdraw = await self.gateway.hub.register(self.filter)
        spool = self.spool
        spool.mkdir(parents=True, exist_ok=True)
        os.chmod(vault.vault_dir(), 0o700)
        # --snapshot-mode none: no page snapshot is written to disk after every action (they held whatever the
        # page showed, typed secrets included); browser_snapshot still returns one inline when asked.
        args = [*argv, "--cdp-endpoint", self._endpoint, "--caps", PLAYWRIGHT_CAPS,
                "--output-dir", str(spool), "--file-paths", "absolute", "--snapshot-mode", "none",
                # --codegen none: no "Ran Playwright code" section in every answer (tokens the agent never needs)
                "--codegen", "none",
                "--timeout-navigation", "60000",
                *os.environ.get("TRUMANBOX_PLAYWRIGHT_ARGS", "").split()]
        child = await Child.start(args, cwd=self.box.dir,
                                  stderr_path=self.box.state_dir / "logs" / "playwright-mcp.log")
        # Freshly connected over CDP, Playwright does not know the existing tabs yet and the first
        # call could answer "No open pages". Listing tabs brings it up to date.
        try:
            await child.request("tools/call", {"name": "browser_tabs", "arguments": {"action": "list"}},
                                timeout=30)
        except asyncio.TimeoutError:
            pass
        except ChildGone:
            await child.kill()
            raise
        log.info("%s: Playwright MCP up for session %s", self.box.name, self.id)
        return child

    async def _prepare(self) -> Child:
        """Box healthy and a child connected to the Chromium that is running now."""
        async with self._lifecycle:
            port = self.box.cdp_port
            current = await windows.debugger_url(port)
            if current is None:
                try:
                    await self.gateway.runtime.ensure_up(self.box)
                except Exception as e:  # noqa: BLE001 - whatever the runtime raises is the answer
                    raise BoxError("box_down", f"Could not start box '{self.box.name}': {e}") from e
                current = await windows.debugger_url(port)
                if current is None:
                    raise BoxError("box_down", f"Could not start box '{self.box.name}'. Try box_revive.")
            if self._child is not None and (not self._child.alive or self._browser_id != current):
                log.info("%s: Chromium changed or Playwright died; relaunching for session %s",
                         self.box.name, self.id)
                await self._kill_child()
            await self.gateway.close_orphans(self.box)
            if self._child is None:
                self._child = await self._spawn()
                self._browser_id = current
            return self._child

    async def _recover(self, used: Child | None) -> list[str]:
        async with self._lifecycle:
            if used is not None and self._child is used:
                await self._kill_child()
            try:
                return list(await self.gateway.runtime.revive(self.box) or [])
            except Exception as e:  # noqa: BLE001 - whatever the runtime raises is the answer
                raise BoxError("revive_failed", f"Could not revive box '{self.box.name}': {e}") from e

    # ------------------------------------------------------------------ browser tools

    async def retryable(self, name: str, args: dict) -> bool:
        """Tools that can be repeated without risk of doing something twice."""
        if name in ALWAYS_RETRYABLE:
            return True
        if name == "browser_tabs":
            return args.get("action") == "list"
        tool = await self.gateway.catalog.tool(name)
        return bool(tool and (tool.get("annotations") or {}).get("readOnlyHint"))

    async def show_pointer(self, name: str, args: dict) -> bool:
        """Before a page tool acts on an element, glide the screen's pointer there. Only for show: any
        doubt (the setting is off, another session holds the screen, no element, any error) skips it."""
        target = args.get(POINTER_TOOLS.get(name, "")) or (name in POINTER_TOOLS and args.get("ref"))
        glide = getattr(self.gateway.runtime, "glide_pointer", None)
        if not SHOW_POINTER or not isinstance(target, str) or not re.fullmatch(r"e\d+", target) or glide is None:
            return False
        try:
            box = config.load().boxes.get(self.box.name)
            holder = self.state.focus_of_other(self.id)
            if box is None or not box.show_pointer or (holder and holder.get("session")):
                return False
            tab = self.filter.front_target()
            if not tab:
                return False
            window, viewport = await windows.window_of(self.box.cdp_port, tab)
            # A whole snapshot, as the agent takes them: it keeps every reference the agent holds valid.
            child = await self._prepare()
            spot = pointer_spot(await child.request("tools/call", {"name": "browser_snapshot", "arguments": {
                "boxes": True}}, timeout=3), target, window, viewport)
            if spot is None:
                return False
            return bool(await glide(self.box, spot[0], spot[1], tuple(round(v) for v in window), title=spot[2],
                                    person=bool(holder)))
        except Exception as e:  # noqa: BLE001 - the pointer is decoration: the action goes on without it
            log.debug("%s: no pointer for %s: %s", self.box.name, name, e)
            return False

    async def call_browser(self, name: str, args: dict) -> dict:
        """Forward a ``browser_*`` call to this session's Playwright MCP. Returns a tool result."""
        self.state.check_exclusive(self.owner_id)
        await self.show_pointer(name, args)
        retried = False
        while True:
            child = None
            try:
                child = await self._prepare()
                reply = await child.request("tools/call", {"name": name, "arguments": args},
                                            timeout=CALL_TIMEOUT_S)
            except asyncio.TimeoutError:
                async with self._lifecycle:
                    if self._child is child:
                        await self._kill_child()
                raise BoxError(
                    "call_timeout",
                    f"{name} did not answer in {CALL_TIMEOUT_S:.0f} s and was cut. Playwright restarts on "
                    f"the next call. Look with browser_snapshot or screen_capture before repeating it.",
                    tool=name) from None
            except ChildGone:
                reason = "playwright_exited"
            else:
                if not is_connection_error(reply):
                    self._restore_focus_holder()
                    if "result" in reply:
                        return reply["result"]
                    err = reply.get("error") or {}
                    raise BoxError("playwright_error", str(err.get("message", "Playwright MCP error")),
                                    tool=name)
                reason = "browser_disconnected"
            log.info("%s: %s failed for session %s (%s)", self.box.name, name, self.id, reason)
            actions = await self._recover(child)
            if retried:
                raise BoxError(
                    "still_failing",
                    f"{name} lost the browser again right after reviving box '{self.box.name}'. Use "
                    f"screen_capture and the other screen_* tools, or ask the person to look (box_view).",
                    tool=name, reason=reason, revived=actions)
            if not await self.retryable(name, args):
                raise BoxError(
                    "not_retried",
                    f"The connection broke in the middle of {name}. Box '{self.box.name}' was revived "
                    f"(profile and cookies intact), but {name} performs an action and is never repeated "
                    f"blindly: the browser may have restarted and the page may be gone. Look with "
                    f"browser_snapshot or browser_tabs, then repeat it if still needed.",
                    tool=name, reason=reason, revived=actions)
            retried = True

    def _restore_focus_holder(self) -> None:
        """If somebody else holds the screen, put their window back on top in case ours covered it."""
        focus = self.state.focus_of_other(self.id)
        if focus and focus.get("target"):
            self.gateway.spawn(windows.raise_window(self.box.cdp_port, focus["target"]))

    # ------------------------------------------------------------------ windows, focus

    def front(self) -> str | None:
        """The window to put on the screen for this session: the one of the lane the call names
        (``windows.VIEW_LANE``); without a lane its own, or, when it has none, the one of the lane used last
        (a client that works only in lanes still has something to show)."""
        lane = windows.VIEW_LANE.get()
        if lane is not None and lane is not self and lane.parent is self and not lane.closed:
            return lane.filter.front_target()
        own = self.filter.front_target()
        if own or self.parent is not None:
            return own
        for s in sorted(self.live_lanes().values(), key=lambda x: x.last_used, reverse=True):
            target = s.filter.front_target()
            if target:
                return target
        return None

    async def take_focus(self, seconds: float, reason: str, implicit: bool = False,
                         needs_person: bool = False) -> dict:
        """Take the screen and put this session's window on top.

        The hold of another session's screen_* call lasts seconds, so it is waited for; a person in the
        viewer or an explicit box_focus is not (``focus_held`` at once).
        """
        target = self.front()
        deadline = time.monotonic() + windows.SCREEN_WAIT_SECONDS
        while True:
            try:
                focus = self.state.take_focus(self.id, self.who, target, seconds, reason, implicit=implicit,
                                              needs_person=needs_person)
                break
            except BoxError as e:
                other = self.state.focus_of_other(self.id)
                if e.code != "focus_held" or not (other and other.get("implicit")) or time.monotonic() >= deadline:
                    raise
                await asyncio.sleep(0.2)
        if target:
            await windows.raise_window(self.box.cdp_port, target)
        return focus

    async def show_to_person(self) -> dict | None:
        """``box_view`` while a person holds the screen (viewer, RDP): the screen stays theirs, and this session's
        window is put and kept on top for them. None when the screen is not a person's (take_focus decides)."""
        target = self.front()
        focus = self.state.show_to_person(self.id, target)
        if focus is not None and target:
            await windows.raise_window(self.box.cdp_port, target)
        return focus

    async def close_windows(self) -> int:
        mine = self.windows()
        closed = 0
        if mine:
            try:
                closed = await windows.close_targets(self.box.cdp_port, mine)
            except BoxError as e:
                log.info("%s: could not close windows of session %s: %s", self.box.name, self.id, e)
        self.state.forget(mine)
        self.filter.last_target = None
        return closed

    async def refresh_child(self) -> bool:
        """After a revive: drop the child if it points at a Chromium that no longer exists."""
        async with self._lifecycle:
            if self._child is not None and self._browser_id != await windows.debugger_url(self.box.cdp_port):
                await self._kill_child()
                return True
            return False

    def empty(self) -> bool:
        """Nothing to lose by ending it: no Playwright process, no windows, no call running (lanes included)."""
        return (self._child is None and not self.busy and not self.windows()
                and all(s.empty() for s in self.live_lanes().values()))

    def lanes_busy(self) -> bool:
        return any(s.busy for s in self.live_lanes().values())

    async def stop_idle_child(self) -> bool:
        """Stop the Playwright child of a quiet session (it costs memory); windows stay open."""
        async with self._lifecycle:
            if self._child is None or self.busy:
                return False
            await self._kill_child()
            return True

    async def close(self) -> int:
        """End the session: stop its Playwright and close its windows (never the browser's last one)."""
        if self.closed:
            return 0
        self.closed = True
        for task in list(self.calls.values()):
            task.cancel()
        async with self._lifecycle:
            await self._kill_child()
        await self.filter.close()
        self._withdraw()
        closed = await self.close_windows()
        self.state.drop_session(self.id)
        shutil.rmtree(self.spool, ignore_errors=True)
        log.info("%s: session %s closed (%d window(s))", self.box.name, self.id, closed)
        return closed


# ---------------------------------------------------------------------- hub session (/mcp)

class HubSession:
    """What one MCP client holds on ``/mcp``, the endpoint that reaches every box.

    It has no windows of its own. The first call that needs a box opens an ordinary ``Session`` there
    (``inner``), with the same client label and identity, so isolation, focus, idle expiry and the
    panel's list of sessions work exactly as for a client of ``/mcp/<box>``. An inner session that
    expired or was released is simply opened again on the next call.
    """

    def __init__(self, gateway: "Gateway", client: str, handle: str | None = None,
                 identity: tuple[str, str] | None = None):
        self.gateway = gateway
        self.client = client
        self.handle = handle
        self.identity = identity
        self.grant_id = "global"  # the agent token that opened it (secrets.Grant.id)
        self.scope: frozenset | None = None  # the boxes that token reaches; None: every box
        self.secret = _secrets.token_urlsafe(32)  # the Mcp-Session-Id
        self.id = hashlib.sha256(self.secret.encode()).hexdigest()[:8]
        self.protocol = ""
        self.created = self.last_used = time.time()
        self.busy = 0
        self.closed = False
        self.inner: dict[str, Session] = {}  # box name -> this client's session in that box
        self.calls: dict[Any, asyncio.Task] = {}
        self.tools_full: bool | None = None  # whether the last tools/list had the per-box tools

    def touch(self) -> None:
        self.last_used = time.time()

    def existing(self, box: config.Box) -> Session | None:
        """This client's session in that box, if it has one that is still alive."""
        s = self.inner.get(box.name)
        if s is None:
            return None
        if s.closed or s.box.index != box.index:  # expired, released, or the box was made again
            self.inner.pop(box.name, None)
            if not s.closed:
                self.gateway.spawn(self.gateway.close(s))
            return None
        return s

    def session(self, box: config.Box) -> Session:
        """This client's session in that box, opened now if there is none."""
        s = self.existing(box)
        if s is None:
            s = self.inner[box.name] = self.gateway.open(box, self.client, identity=self.identity)
            s.scope = self.scope
        return s

    def live(self) -> dict[str, Session]:
        self.inner = {name: s for name, s in self.inner.items() if not s.closed}
        return self.inner

    async def release(self, box_name: str | None = None, lane: str | None = None) -> dict[str, int]:
        """End this client's session in one box, or in all of them (with ``lane``: only that lane's session
        there). ``{box: windows closed}``."""
        done: dict[str, int] = {}
        for name, s in list(self.live().items()):
            if lane and box_name in (None, name):
                mine = s.live_lanes().get(lane)
                if mine is not None:
                    done[name] = await self.gateway.close(mine)
            elif box_name in (None, name):
                self.inner.pop(name, None)
                done[name] = await self.gateway.close(s)
        return done

    def empty(self) -> bool:
        return not self.busy and all(s.empty() for s in self.live().values())

    async def close(self) -> int:
        if self.closed:
            return 0
        self.closed = True
        for task in list(self.calls.values()):
            task.cancel()
        return sum((await self.release()).values())


# ---------------------------------------------------------------------- gateway

class Gateway:
    """All sessions of all boxes. One per daemon."""

    def __init__(self, runtime: Any = None, secrets: Any = None, manager: Any = None):
        self._runtime, self._secrets, self._manager = runtime, secrets, manager
        self.sessions: dict[str, Session] = {}  # secret -> session
        self.hubs: dict[str, HubSession] = {}   # secret -> session of the single /mcp endpoint
        self.hub_handles: dict[str, HubSession] = {}
        self.by_id: dict[str, Session] = {}     # public id -> session
        self.by_handle: dict[tuple[str, str], Session] = {}
        self.states: dict[str, BoxState] = {}
        self.pacers: dict[str, "_pace.Pacer"] = {}  # box name -> its natural pace (pace.py)
        self.hub = FilterHub()
        self.catalog = Catalog()
        self.idle_seconds: float | None = None  # None: cfg.session_idle_minutes
        self._orphans_checked: dict[str, float] = {}
        self._tasks: set[asyncio.Task] = set()
        self._reaper: asyncio.Task | None = None

    @property
    def runtime(self) -> Any:
        if self._runtime is None:
            self._runtime = importlib.import_module("trumanbox.runtime")
        return self._runtime

    @property
    def secrets(self) -> Any:
        if self._secrets is None:
            self._secrets = importlib.import_module("trumanbox.secrets")
        return self._secrets

    @property
    def manager(self) -> Any:
        """Creates and changes boxes for the management tools: ``trumanbox.api`` unless a test replaced it."""
        if self._manager is None:
            self._manager = importlib.import_module("trumanbox.api")
        return self._manager

    def spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------------ boxes and state

    def box(self, name: str) -> config.Box | None:
        return config.load().boxes.get(name)

    def state(self, box: config.Box) -> BoxState:
        st = self.states.get(box.name)
        if st is None or st.dir != box.state_dir:
            st = self.states[box.name] = BoxState(box.name, box.state_dir, lambda sid: sid in self.by_id,
                                                  lambda sid: self._waits(box.name, sid))
        return st

    def pacer(self, box: config.Box) -> "_pace.Pacer":
        p = self.pacers.get(box.name)
        if p is None:
            p = self.pacers[box.name] = _pace.Pacer()
        return p

    async def close_orphans(self, box: config.Box) -> None:
        """Close windows whose session no longer exists (at most once a minute per box)."""
        if time.time() - self._orphans_checked.get(box.name, 0) < 60:
            return
        self._orphans_checked[box.name] = time.time()
        try:
            dead = self.state(box).orphans(await windows.live_targets(box.cdp_port))
            if dead:
                n = await windows.close_targets(box.cdp_port, dead)
                log.info("%s: closed %d window(s) of sessions that no longer exist", box.name, n)
        except BoxError as e:
            log.info("%s: orphan cleanup failed: %s", box.name, e)

    # ------------------------------------------------------------------ sessions

    def open_lane(self, parent: Session, lane: str) -> Session:
        """A lane of ``parent`` (``Session.lane_session``): a session of its own, never counted as left behind."""
        session = Session(self, parent.box, parent.client, identity=parent.identity, parent=parent, lane=lane)
        session.grant_id, session.scope = parent.grant_id, parent.scope
        self.sessions[session.secret] = session
        self.by_id[session.id] = session
        log.info("%s: session %s opened lane %r (session %s)", parent.box.name, parent.id, lane, session.id)
        return session

    def open(self, box: config.Box, client: str, handle: str | None = None,
             identity: tuple[str, str] | None = None) -> Session:
        """A new session. ``identity`` is (clientInfo name, remote address): when the same client already
        holds quiet sessions on this box, the ones it left behind are ended (see ``left_behind``)."""
        mine = [s for s in self.sessions.values() if s.box.name == box.name]
        if len(mine) >= MAX_SESSIONS_PER_BOX:
            idle = sorted((s for s in mine if not s.busy), key=lambda s: (bool(self.keep_open(s)), s.last_used))
            if not idle:
                raise BoxError("too_many_sessions", f"Box '{box.name}' has too many open sessions.")
            self.spawn(self.close(idle[0]))
        for old in self.left_behind(box, identity):
            log.info("%s: session %s was left behind by %s (quiet for %d s), closing", box.name, old.id,
                     old.client, time.time() - old.last_used)
            self.spawn(self.close(old))
        session = Session(self, box, client, handle, identity)
        self.sessions[session.secret] = session
        self.by_id[session.id] = session
        if handle:
            self.by_handle[(box.name, handle)] = session
        return session

    def left_behind(self, box: config.Box, identity: tuple[str, str] | None,
                    now: float | None = None) -> list[Session]:
        """Sessions of that client on that box that it most likely abandoned.

        Claude Code in ``-p`` mode (and others) exits without ``DELETE`` or ``box_release``, so each run
        leaves a session with its windows open until the idle limit. When the same client (same
        ``clientInfo`` name from the same address) comes back, its sessions that have been quiet for
        ``QUIET_SESSION_S`` are candidates: the ``KEEP_QUIET_SESSIONS`` most recent stay (a person may
        have two conversations open and be reading), the older ones go. A session with a call running
        or used in the last two minutes is never touched, nor one a stateless client named itself, nor one
        that is waiting for the person (``keep_open``).
        """
        if identity is None or not identity[0]:
            return []
        now = now or time.time()
        quiet = sorted((s for s in self.sessions.values()
                        if s.box.name == box.name and s.identity == identity and not s.handle
                        and s.parent is None and not s.busy and not s.lanes_busy() and not s.closed and now - s.last_used >= QUIET_SESSION_S
                        and not self.keep_open(s)),
                       key=lambda s: s.last_used, reverse=True)
        return quiet[KEEP_QUIET_SESSIONS:] if len(quiet) > KEEP_QUIET_SESSIONS else []

    def find(self, secret: str | None, box_name: str) -> Session | None:
        s = self.sessions.get(secret or "")
        return s if s and s.box.name == box_name and not s.closed else None

    def for_handle(self, box: config.Box, handle: str, client: str) -> Session:
        s = self.by_handle.get((box.name, handle))
        if s is None or s.closed:
            s = self.open(box, client, handle)
        return s

    async def close(self, session: Session) -> int:
        closed = 0
        for lane in list(session.lanes.values()):  # a session's lanes end with it
            closed += await self.close(lane)
        session.lanes.clear()
        if session.parent is not None and session.parent.lanes.get(session.lane or "") is session:
            session.parent.lanes.pop(session.lane or "")
        pending = self._handoff(session)
        if pending is not None and pending.get("status") == "pending" and not session.closed:
            log.warning("%s: session %s is closing while its handoff %s (%s) still waits for the person; the "
                        "windows the person may be working in close with it", session.box.name, session.id,
                        pending.get("id"), pending.get("kind"))
        self.sessions.pop(session.secret, None)
        if session.handle and self.by_handle.get((session.box.name, session.handle)) is session:
            self.by_handle.pop((session.box.name, session.handle))
        try:
            return closed + await session.close()
        finally:
            self.by_id.pop(session.id, None)
            p = self.pacers.get(session.box.name)
            if p is not None:
                p.forget(session.id)

    # ------------------------------------------------------------------ hub sessions (/mcp)

    def open_hub(self, client: str, handle: str | None = None,
                 identity: tuple[str, str] | None = None) -> HubSession:
        """A new session of the single endpoint. As in ``open``, the quiet ones the same client left
        behind are ended, beyond the ``KEEP_QUIET_SESSIONS`` most recent."""
        now = time.time()
        if len(self.hubs) >= MAX_HUB_SESSIONS:
            idle = sorted((h for h in self.hubs.values() if not h.busy),
                          key=lambda h: (bool(self.hub_keep_open(h)), h.last_used))
            if not idle:
                raise BoxError("too_many_sessions", "TrumanBox has too many open MCP sessions.")
            self.spawn(self.close_hub(idle[0]))
        if identity and identity[0]:
            quiet = sorted((h for h in self.hubs.values()
                            if h.identity == identity and not h.handle and not h.busy and not h.closed
                            and now - h.last_used >= QUIET_SESSION_S and not self.hub_keep_open(h)),
                           key=lambda h: h.last_used, reverse=True)
            for old in quiet[KEEP_QUIET_SESSIONS:]:
                log.info("session %s was left behind by %s (quiet for %d s), closing", old.id, old.client,
                         now - old.last_used)
                self.spawn(self.close_hub(old))
        hub = HubSession(self, client, handle, identity)
        self.hubs[hub.secret] = hub
        if handle:
            self.hub_handles[handle] = hub
        return hub

    def find_hub(self, secret: str | None) -> HubSession | None:
        h = self.hubs.get(secret or "")
        return h if h and not h.closed else None

    def hub_for_handle(self, handle: str, client: str) -> HubSession:
        h = self.hub_handles.get(handle)
        if h is None or h.closed:
            h = self.open_hub(client, handle)
        return h

    async def close_hub(self, hub: HubSession) -> int:
        self.hubs.pop(hub.secret, None)
        if hub.handle and self.hub_handles.get(hub.handle) is hub:
            self.hub_handles.pop(hub.handle)
        return await hub.close()

    async def reap(self, now: float | None = None) -> int:
        """Close sessions idle for longer than ``session_idle_minutes``. Returns how many.

        Many clients never send DELETE when they exit, so this is how most sessions end. Well before
        that, a quiet session loses its Playwright child (not its windows); the next call restarts it.
        A session left with no child and no windows ends after ``EMPTY_SESSION_IDLE_S`` (15 min): its
        client, if it is still there, gets ``404`` and initializes again, losing nothing. A session waiting
        for the person is never ended here (``keep_open``), and its clock counts from ``idle_since``.
        """
        now = now or time.time()
        limit = self.idle_seconds if self.idle_seconds is not None else config.load().session_idle_minutes * 60
        expired = [s for s in self.sessions.values() if not s.busy and not s.lanes_busy() and not self.keep_open(s)
                   and now - self.idle_since(s) > (min(limit, EMPTY_SESSION_IDLE_S) if s.empty() else limit)]
        for s in list(self.sessions.values()):
            if s not in expired and now - s.last_used > CHILD_IDLE_S and await s.stop_idle_child():
                log.info("%s: session %s is quiet, Playwright stopped until its next call", s.box.name, s.id)
        for s in expired:
            if s.closed:  # a lane that ended with its session, earlier in this loop
                continue
            log.info("%s: session %s idle for %d min, closing%s", s.box.name, s.id,
                     (now - self.idle_since(s)) // 60, self._handoff_note(s))
            await self.close(s)
        # A session of the single endpoint outlives the sessions it opened in the boxes (those end by
        # the rules above); once it holds none it ends like any session with nothing open.
        for h in [h for h in self.hubs.values() if not h.busy and not self.hub_keep_open(h)
                  and now - self.hub_idle_since(h) > (min(limit, EMPTY_SESSION_IDLE_S) if h.empty() else limit)]:
            await self.close_hub(h)
        return len(expired)

    # What keeps a session open past its idle limit. The person may be working in the session's windows
    # long after the agent's last call: signing in from a phone through a handoff, a 2FA step. Closing
    # them then throws away the page under their fingers.

    @staticmethod
    def _waits(box_name: str, session_id: str) -> bool:
        """Does this session have a request to the person still unanswered? (``BoxState.waits``)"""
        h = handoff.of_session(box_name, session_id)
        return h is not None and h.get("status") == "pending"

    @staticmethod
    def _handoff(s: Session) -> dict | None:
        try:
            return handoff.of_session(s.box.name, s.id)
        except Exception:  # noqa: BLE001 - bookkeeping must never stop the reaper
            log.exception("%s: could not read the handoffs of session %s", s.box.name, s.id)
            return None

    def keep_open(self, s: Session) -> str | None:
        """Why this session must not be ended for being idle right now, or None: a handoff of it still
        waits for the person, or a person holds the box's screen (viewer or RDP, renewed by their input)."""
        # A lane's windows are its client's: the request the client made may be about a page of the lane.
        h = self._handoff(s.parent if s.parent is not None else s)
        if h is not None and h.get("status") == "pending":
            return f"its handoff {h.get('id')} waits for the person"
        focus = s.state.focus()
        if focus and not focus.get("session"):
            return f"a person is on the screen ({focus.get('who') or 'viewer'})"
        return None

    def idle_since(self, s: Session) -> float:
        """Since when the session counts as idle: its last call, the end of its last handoff (answered or
        expired) or the last input of a person on the box's screen, whichever came last."""
        seen = s.last_used
        h = self._handoff(s)
        if h is not None and h.get("status") != "pending":
            seen = max(seen, handoff.ended_at(h))
        person_seen = getattr(self.runtime, "person_seen", None)
        if person_seen is not None:
            try:
                seen = max(seen, person_seen(s.box) or 0)
            except Exception:  # noqa: BLE001
                pass
        return seen

    def _handoff_note(self, s: Session) -> str:
        h = self._handoff(s)
        if h is None:
            return ""
        status = h.get("status")
        when = time.strftime("%H:%M", time.localtime(handoff.ended_at(h)))
        return (f" (its handoff {h.get('id')} ({h.get('kind')}) "
                + ("expired unanswered" if status == "expired" else f"was answered: {status}") + f" at {when})")

    def hub_keep_open(self, h: HubSession) -> str | None:
        """A session of the single endpoint stays while one of its sessions in the boxes must."""
        for s in h.live().values():
            why = self.keep_open(s)
            if why:
                return why
        return None

    def hub_idle_since(self, h: HubSession) -> float:
        return max([h.last_used, *(self.idle_since(s) for s in h.live().values())])

    async def _reap_forever(self) -> None:
        while True:
            await asyncio.sleep(REAP_EVERY_S)
            try:
                await self.reap()
            except Exception:  # noqa: BLE001 - the reaper must survive anything
                log.exception("session reaper failed")

    async def start(self) -> None:
        # Playwright output left by sessions of an earlier run (tools._publish_outputs): nobody will publish it.
        shutil.rmtree(vault.vault_dir() / "spool", ignore_errors=True)
        if self._reaper is None:
            self._reaper = asyncio.create_task(self._reap_forever())

    async def stop(self) -> None:
        if self._reaper is not None:
            self._reaper.cancel()
            self._reaper = None
        self.hubs.clear()
        self.hub_handles.clear()
        for s in list(self.sessions.values()):
            if s.closed:  # a lane, closed with its session
                continue
            try:
                await asyncio.wait_for(self.close(s), 15)
            except (asyncio.TimeoutError, Exception):  # noqa: BLE001
                log.warning("session %s did not close cleanly", s.id)
        for task in list(self._tasks):
            task.cancel()
        await self.hub.close()

    # ------------------------------------------------------------------ for the rest of TrumanBox

    def list_sessions(self, box_name: str) -> list[dict]:
        out = []
        for s in self.sessions.values():
            if s.box.name != box_name:
                continue
            focus = s.state.focus()
            out.append({"id": s.id, "client": s.client, "windows": len(s.windows()), "busy": bool(s.busy),
                        "last_used": s.last_used, "has_focus": bool(focus and focus.get("session") == s.id),
                        "lane": s.lane, "parent": s.parent.id if s.parent is not None else None})
        return sorted(out, key=lambda d: d["last_used"], reverse=True)

    def session_tab(self, box_name: str, session_id: str) -> str | None:
        """The tab a session of that box worked in last (or any of its own): what the panel shows of it.
        None for a session that is closed, belongs to another box or has no tab."""
        for s in self.sessions.values():
            if s.id == session_id and s.box.name == box_name and not s.closed:
                return s.filter.front_target()
        return None

    async def box_reset(self, box_name: str) -> int:
        """The box is about to be wiped: end every session in it (their windows close) and forget its
        focus and lock. Hub sessions stay; their next call there opens a fresh session. Returns how many."""
        ended = 0
        for s in list(self.sessions.values()):
            if s.box.name == box_name and not s.closed:
                await self.close(s)
                ended += 1
        for hub in self.hubs.values():
            hub.inner.pop(box_name, None)
        self.states.pop(box_name, None)
        self._orphans_checked.pop(box_name, None)
        return ended

    async def box_slept(self, box_name: str) -> int:
        """The box's browser was stopped to save memory: stop the Playwright processes that pointed at
        it too. Sessions stay; their next call wakes the box and starts a fresh one."""
        stopped = 0
        for s in list(self.sessions.values()):
            if s.box.name == box_name and await s.stop_idle_child():
                stopped += 1
        return stopped

    async def retire_idle(self, min_idle_s: float = 120) -> int:
        """Memory is short: stop the Playwright process of every session that has not made a call for
        ``min_idle_s``. Windows and sessions stay; the next call starts a new one. Returns how many."""
        now, stopped = time.time(), 0
        for s in list(self.sessions.values()):
            if now - s.last_used >= min_idle_s and await s.stop_idle_child():
                stopped += 1
        return stopped

    async def take_focus(self, box_name: str, who: str, minutes: float) -> dict | None:
        """A person entered the viewer: the screen is theirs. ``minutes <= 0`` gives it back."""
        box = self.box(box_name)
        if box is None:
            raise BoxError("unknown_box", f"There is no box named '{box_name}'.")
        state = self.state(box)
        if minutes <= 0:
            state.release_focus(None)
            return None
        return state.take_focus(None, who, None, minutes * 60, "person in the viewer", force=True)
