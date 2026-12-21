"""Shared pieces of the MCP gateway tests: a fake runtime, a tiny MCP client and the fixtures.

The fake runtime stands in for ``trumanbox.runtime``: it runs one real Chrome on an Xvfb display and
"revives" it when it is killed. Everything it starts is killed by PID at the end.

Environment (all optional):
    TRUMANBOX_TEST_DISPLAY   X display number for the test browser (default 61)
    TRUMANBOX_TEST_CDP_PORT  CDP port of the test browser (default 9461); the box index is port - 9200
    TRUMANBOX_TEST_PORT      port of the test HTTP server (default 16961)
    TRUMANBOX_TEST_DIR       scratch directory (default: a temp dir, removed when the run ends)
    TRUMANBOX_TEST_BROWSER   browser binary (default: google-chrome, chromium, chromium-browser)
"""
from __future__ import annotations

import asyncio
import atexit
import json
import os
import shutil
import signal
import struct
import subprocess
import tempfile
import time
import zlib
from pathlib import Path

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web

DISPLAY = ":" + os.environ.get("TRUMANBOX_TEST_DISPLAY", "61")
CDP_PORT = int(os.environ.get("TRUMANBOX_TEST_CDP_PORT", "9461"))
HTTP_PORT = int(os.environ.get("TRUMANBOX_TEST_PORT", "16961"))
TOKEN = "test-agent-token"
BOX = "work"
ROOT = Path(__file__).resolve().parent.parent
SCRATCH = Path(os.environ.get("TRUMANBOX_TEST_DIR") or tempfile.mkdtemp(prefix="trumanbox-mcp-test-"))
if not os.environ.get("TRUMANBOX_TEST_DIR"):
    # A browser profile per run: left behind, they piled up to gigabytes in /tmp.
    atexit.register(shutil.rmtree, SCRATCH, ignore_errors=True)

os.environ["TRUMANBOX_DATA"] = str(SCRATCH / "data")
# Natural pace would add seconds of pauses to every browser test; tests/test_pace.py turns it back on.
os.environ.setdefault("TRUMANBOX_PACE", "fast")
from trumanbox import config  # noqa: E402  (after TRUMANBOX_DATA is set)
from trumanbox import mcp  # noqa: E402
from trumanbox.mcp import windows  # noqa: E402


SCREEN_TOOLS = ("Xvfb", "xdotool", "xwd", "xwininfo")  # what the fake runtime runs besides the browser


def browser_binary() -> str | None:
    for name in (os.environ.get("TRUMANBOX_TEST_BROWSER"), "google-chrome", "chromium", "chromium-browser"):
        if name and shutil.which(name):
            return shutil.which(name)
    return None


def write_config() -> config.Box:
    cfg = config.Config()
    cfg.boxes[BOX] = config.Box(name=BOX, index=CDP_PORT - config.CDP_BASE, purpose="tests")
    cfg.public_port = HTTP_PORT
    config.save(cfg)
    return cfg.boxes[BOX]


# ---------------------------------------------------------------------- fake runtime

def _xwd_to_png(xwd: bytes) -> bytes:
    """Convert an ``xwd -root`` dump (32 bpp ZPixmap) to PNG, so no image tool is needed."""
    header_size, _, _, _, width, height = struct.unpack(">6I", xwd[:24])
    byte_order, bits_per_pixel, bytes_per_line = struct.unpack(">I", xwd[28:32])[0], \
        struct.unpack(">I", xwd[44:48])[0], struct.unpack(">I", xwd[48:52])[0]
    ncolors = struct.unpack(">I", xwd[76:80])[0]
    assert bits_per_pixel == 32, f"unexpected xwd depth {bits_per_pixel}"
    data = xwd[header_size + ncolors * 12:]
    order = (2, 1, 0) if byte_order == 0 else (1, 2, 3)  # LSBFirst: B G R X
    rows = bytearray()
    for y in range(height):
        line = data[y * bytes_per_line: y * bytes_per_line + width * 4]
        rows.append(0)
        rgb = bytearray(width * 3)
        for i, o in enumerate(order):
            rgb[i::3] = line[o::4]
        rows += rgb

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 3)) + chunk(b"IEND", b""))


class FakeRuntime:
    """The part of ``trumanbox.runtime`` the gateway uses, for one box, without containers."""

    def __init__(self) -> None:
        self.xvfb: subprocess.Popen | None = None
        self.browser: subprocess.Popen | None = None
        self.started: list[int] = []
        self.revive_calls = 0
        self.type_delays: list = []  # delay_ms of each screen_type call (the box's pace)
        self.fail_revive = False
        self.env = {**os.environ, "DISPLAY": DISPLAY}

    async def _run(self, *argv: str, stdin: bytes | None = None) -> bytes:
        proc = await asyncio.create_subprocess_exec(
            *argv, env=self.env, stdin=asyncio.subprocess.PIPE if stdin is not None else None,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate(stdin)
        if proc.returncode:
            raise RuntimeError(f"{argv[0]} failed: {err.decode(errors='replace')}")
        return out

    async def _start_missing(self, box: config.Box) -> list[str]:
        actions = []
        if self.xvfb is None or self.xvfb.poll() is not None:
            self.xvfb = subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.started.append(self.xvfb.pid)
            actions.append("display: started")
            await asyncio.sleep(0.7)
        if await windows.debugger_url(box.cdp_port) is None:
            if self.browser is not None and self.browser.poll() is None:
                self.browser.kill()
            profile = SCRATCH / "profile"
            profile.mkdir(parents=True, exist_ok=True)
            self.browser = subprocess.Popen(
                [browser_binary(), f"--remote-debugging-port={box.cdp_port}", f"--user-data-dir={profile}",
                 "--no-first-run", "--no-default-browser-check", "--password-store=basic",
                 "--disable-background-networking", "--disable-session-crashed-bubble", "--hide-crash-restore-bubble",
                 # Windows of several sessions overlap on one screen. Without these two flags a covered
                 # window stops rendering and Playwright clicks on it time out ("waiting for stable").
                 "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                 "--window-position=0,0", "--window-size=1000,700", "about:blank"],
                env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.started.append(self.browser.pid)
            actions.append("browser: started")
            for _ in range(100):
                if await windows.debugger_url(box.cdp_port) is not None:
                    break
                await asyncio.sleep(0.2)
            else:
                raise RuntimeError("the test browser did not start")
        return actions

    async def ensure_up(self, box: config.Box) -> None:
        await self._start_missing(box)

    async def revive(self, box: config.Box) -> list[str]:
        self.revive_calls += 1
        if self.fail_revive:
            raise RuntimeError("revive disabled by the test")
        return await self._start_missing(box)

    async def screenshot(self, box: config.Box, max_width: int | None = None) -> bytes:
        return _xwd_to_png(await self._run("xwd", "-root", "-silent"))

    async def screen_click(self, box, x, y, button="left", double=False) -> None:
        number = {"left": "1", "middle": "2", "right": "3"}[button]
        await self._run("xdotool", "mousemove", str(x), str(y), "click", *(["--repeat", "2"] if double else []), number)

    async def screen_type(self, box, text, delay_ms=None) -> None:
        self.type_delays.append(delay_ms)
        await self._run("xdotool", "type", "--delay", "20", "--", text)

    async def screen_key(self, box, keys) -> None:
        await self._run("xdotool", "key", "--", keys)

    async def screen_scroll(self, box, direction, amount=3) -> None:
        number = {"up": "4", "down": "5", "left": "6", "right": "7"}[direction]
        await self._run("xdotool", "click", "--repeat", str(amount), number)

    # helpers for the tests ---------------------------------------------

    def kill_browser(self) -> None:
        assert self.browser is not None
        self.browser.kill()
        self.browser.wait(10)

    def top_window(self) -> str | None:
        """Title of the browser window that is on top of the screen (no window manager: stacking order)."""
        out = subprocess.run(["xwininfo", "-root", "-children"], capture_output=True, text=True, env=self.env).stdout
        for line in out.splitlines():
            for suffix in (" - Google Chrome", " - Chromium"):
                if suffix + '"' in line:
                    return line.split('"', 1)[1].rsplit(suffix, 1)[0]
        return None

    def stop(self) -> None:
        for pid in reversed(self.started):
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for proc in (self.browser, self.xvfb):
            if proc is not None:
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()


class FakeSecrets:
    @staticmethod
    def check_agent_token(token: str) -> bool:
        return token == TOKEN


# ---------------------------------------------------------------------- MCP client

class McpClient:
    """Minimal session-era MCP client over Streamable HTTP."""

    def __init__(self, http: aiohttp.ClientSession, name: str = "test", url: str | None = None):
        self.http, self.name = http, name
        self.url = url or f"http://127.0.0.1:{HTTP_PORT}/mcp/{BOX}"
        self.session_id: str | None = None
        self._ids = 0

    def headers(self, extra: dict | None = None) -> dict:
        h = {"Authorization": f"Bearer {TOKEN}", "Accept": "application/json, text/event-stream",
             "Content-Type": "application/json"}
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
            h["MCP-Protocol-Version"] = "2025-11-25"
        h.update(extra or {})
        return h

    @staticmethod
    async def read(response: aiohttp.ClientResponse) -> dict | None:
        """The JSON-RPC message of a response, whether it came as JSON or as an SSE stream."""
        if response.content_type == "text/event-stream":
            async for raw in response.content:
                line = raw.decode().rstrip("\n")
                if line.startswith("data: "):
                    return json.loads(line[6:])
            return None
        text = await response.text()
        return json.loads(text) if text else None

    async def post(self, method: str, params: dict | None = None, notification: bool = False,
                   headers: dict | None = None) -> tuple[int, dict | None]:
        msg: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notification:
            self._ids += 1
            msg["id"] = self._ids
        async with self.http.post(self.url, json=msg, headers=self.headers(headers),
                                  timeout=aiohttp.ClientTimeout(total=180)) as r:
            if method == "initialize" and r.headers.get("Mcp-Session-Id"):
                self.session_id = r.headers["Mcp-Session-Id"]
            return r.status, await self.read(r)

    async def initialize(self) -> dict:
        status, reply = await self.post("initialize", {
            "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": self.name, "version": "1"}})
        assert status == 200 and self.session_id, (status, reply)
        await self.post("notifications/initialized", notification=True)
        return reply["result"]

    async def tool(self, name: str, args: dict | None = None) -> dict:
        """Call a tool and return its result with two extras: ``text`` and ``code`` (error code)."""
        status, reply = await self.post("tools/call", {"name": name, "arguments": args or {}})
        assert status == 200 and reply and "result" in reply, (status, reply)
        result = reply["result"]
        result.setdefault("isError", False)
        result["text"] = " ".join(c.get("text", "") for c in result["content"] if c.get("type") == "text")
        result["code"] = None
        if result.get("isError"):
            try:
                result["code"] = json.loads(result["content"][0]["text"]).get("code")
            except ValueError:
                pass
        return result

    async def delete(self) -> int:
        async with self.http.delete(self.url, headers=self.headers()) as r:
            return r.status

    def public_id(self) -> str:
        import hashlib
        return hashlib.sha256(self.session_id.encode()).hexdigest()[:8]


# ---------------------------------------------------------------------- pages and browser helpers

def page(name: str) -> str:
    """A page with a button that counts in the title and a link that opens a popup."""
    return ("data:text/html,<meta charset=utf-8><title>" + name + ":0</title>"
            "<button onclick=\"let n=+document.title.split(':')[1]+1;document.title='" + name + ":'+n\">"
            "add " + name + "</button> <a href='about:blank%23popup-" + name + "' target=_blank>popup "
            + name + "</a>")


def ref(snapshot: str, text: str) -> str | None:
    import re
    m = re.search(r'"' + re.escape(text) + r'"[^\n]*\[ref=(e\d+)\]', snapshot)
    return m.group(1) if m else None


async def browser_pages() -> dict[str, dict]:
    """target id -> {"title", "url", "window"} of every page of the test browser."""
    async with windows.Cdp(CDP_PORT) as cdp:
        out = {}
        for t in await cdp.pages():
            w = (await cdp.call("Browser.getWindowForTarget", {"targetId": t["targetId"]}))["windowId"]
            out[t["targetId"]] = {"title": t["title"], "url": t["url"], "window": w}
        return out


def child_pids() -> list[int]:
    """PIDs of the Playwright MCP children of this test process."""
    if shutil.which("pgrep"):
        out = subprocess.run(["pgrep", "-P", str(os.getpid()), "-f", "@playwright/mcp"], capture_output=True, text=True)
        return [int(p) for p in out.stdout.split()]
    found = []  # a minimal image has no procps: read /proc instead
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            parent = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
            command = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except (OSError, ValueError, IndexError):
            continue
        if parent == os.getpid() and "@playwright/mcp" in command:
            found.append(int(entry.name))
    return found


async def until(predicate, timeout: float = 5, step: float = 0.1):
    """Wait for ``predicate()`` (sync or async) to be truthy; return its last value."""
    end = time.time() + timeout
    while True:
        value = predicate()
        if asyncio.iscoroutine(value):
            value = await value
        if value or time.time() > end:
            return value
        await asyncio.sleep(step)


# ---------------------------------------------------------------------- fixtures

class Rig:
    def __init__(self, gateway, runtime: FakeRuntime, box: config.Box, http: aiohttp.ClientSession):
        self.gateway, self.runtime, self.box, self.http = gateway, runtime, box, http
        self.state = gateway.state(box)
        self.pages: dict[str, str] = {}
        self.requests: list[dict] = []  # every request made to /mcp (see the fixture)
        self._clients: list[McpClient] = []

    async def client(self, name: str = "test") -> McpClient:
        c = McpClient(self.http, name)
        await c.initialize()
        self._clients.append(c)
        return c

    def session(self, client: McpClient):
        return self.gateway.sessions[client.session_id]

    def owned(self, client: McpClient) -> set[str]:
        return self.state.owned_by(client.public_id())

    async def close_clients(self) -> None:
        for c in self._clients:
            if c.session_id in self.gateway.sessions:
                await c.delete()
        self._clients.clear()
        self.state.release_focus(force=True)
        self.state.release_exclusive(force=True)


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def rig():
    """The gateway on a real HTTP port, with the fake runtime. The browser starts on first use."""
    box = write_config()
    if await windows.debugger_url(CDP_PORT) is not None:
        # The tests would drive that browser instead of their own, and fail far from the cause.
        pytest.fail(f"another browser already listens on CDP port {CDP_PORT} (left by a test run that did not "
                    "finish?): stop it, or set TRUMANBOX_TEST_CDP_PORT and TRUMANBOX_TEST_DISPLAY")
    runtime = FakeRuntime()
    seen: list[dict] = []

    @web.middleware
    async def record(request: web.Request, handler):
        """Keep what clients send to /mcp, so tests can assert on the protocol actually spoken."""
        entry = None
        if request.path.startswith("/mcp"):
            entry = {"http": request.method, "path": request.path, "version": request.headers.get("MCP-Protocol-Version"),
                     "session": "Mcp-Session-Id" in request.headers, "agent": request.headers.get("User-Agent", "")}
            if request.method == "POST":
                try:
                    body = await request.json()
                    entry["method"] = body.get("method")
                    entry["tool"] = (body.get("params") or {}).get("name")
                    entry["stateless"] = "io.modelcontextprotocol/protocolVersion" in ((body.get("params") or {}).get("_meta") or {})
                except (ValueError, AttributeError):
                    pass
            seen.append(entry)
        response = await handler(request)
        if entry is not None:
            entry["status"] = response.status
            entry["type"] = response.content_type
        return response

    app = web.Application(middlewares=[record])
    gateway = mcp.setup(app, runtime=runtime, secrets=FakeSecrets())
    pages: dict[str, str] = {}

    async def serve_page(request: web.Request) -> web.Response:
        return web.Response(text=pages.get(request.match_info["name"], ""), content_type="text/html")

    app.router.add_get("/pages/{name}", serve_page)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", HTTP_PORT).start()
    http = aiohttp.ClientSession()
    r = Rig(gateway, runtime, box, http)
    r.pages = pages
    r.requests = seen
    try:
        yield r
    finally:
        await http.close()
        await runner.cleanup()
        runtime.stop()


@pytest_asyncio.fixture(loop_scope="module")
async def browser_rig(rig: Rig):
    """``rig`` with the test browser up; sessions opened through ``rig.client()`` are closed after."""
    missing = [tool for tool in SCREEN_TOOLS if not shutil.which(tool)]
    if browser_binary() is None or missing:
        pytest.skip("needs a Chromium-based browser and " + ", ".join(missing or SCREEN_TOOLS))
    await rig.runtime.ensure_up(rig.box)
    try:
        yield rig
    finally:
        await rig.close_clients()
