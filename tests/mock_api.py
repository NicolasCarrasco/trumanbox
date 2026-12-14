"""Mock of the TrumanBox HTTP API, to develop and screenshot the web panel without a container.

It follows the "HTTP surface" table of docs/ARCHITECTURE.md with fake boxes and generated
thumbnails, and mirrors the response shapes of trumanbox/api.py. Nothing here starts a browser.

    .venv/bin/python tests/mock_api.py                # first run: setup wizard
    .venv/bin/python tests/mock_api.py --ready        # already set up (password: trumanbox-dev)
    .venv/bin/python tests/mock_api.py --port 16971

The fake bay (--ready) has one box in each state the panel draws: an agent working (work), a person
on the screen (personal), an agent waiting for a person (ads), a box that needs attention (research),
a sleeping box (social) and a stopped one (qa).

Test helpers (mock only):
    POST /mock/reset   {"ready": bool, "empty": bool, "legacy": bool, "commands": {key: text},
                        "generated": bool, "onboarding": bool}
                       restart the fake state. "legacy" answers like a daemon without memory, autonomy,
                       sleep, PATCH, the single MCP server or the newer clients; "commands" adds keys to
                       every box's commands; "generated" marks the admin password as made up by an
                       installer; "onboarding" starts with the first-steps checklist untouched
    POST /mock/onboarding  {"viewer": bool, "agent": bool, "task": bool, "dismissed": bool}
    POST /mock/down    {"down": bool}                   make /api/* answer 503
    POST /mock/box     {"name", "asleep": bool, "focus": "person" | "agent" | "need" | null}
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import secrets
import struct
import time
import zlib
from pathlib import Path

from aiohttp import web

WEB_DIR = Path(__file__).resolve().parent.parent / "trumanbox" / "web"
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,23}$")
COOKIE = "trumanbox_session"
DEV_PASSWORD = "trumanbox-dev"

# Stand-in for the vendored noVNC: same events and methods the viewer uses, no real VNC.
FAKE_RFB_JS = r"""
export default class RFB extends EventTarget {
  constructor(target, url, options) {
    super();
    this._target = target;
    this.scaleViewport = false;
    this.clipViewport = false;
    this.resizeSession = false;
    this.focusOnClick = true;
    this.background = "";
    this._canvas = document.createElement("canvas");
    this._canvas.width = 1600;
    this._canvas.height = 1000;
    this._canvas.tabIndex = -1;
    target.append(this._canvas);
    this._needPassword = new URLSearchParams(location.search).has("vncpw");
    this._timer = setTimeout(() => {
      if (this._needPassword) this.dispatchEvent(new CustomEvent("credentialsrequired", { detail: { types: ["password"] } }));
      else this._open();
    }, 300);
  }
  _open() {
    this._paint("mock screen " + new URL(location.href).pathname);
    this._fit = setInterval(() => this._layout(), 200);
    this._layout();
    this.dispatchEvent(new CustomEvent("connect"));
  }
  _layout() {
    const c = this._canvas, t = this._target;
    if (this.scaleViewport) {
      const k = Math.min(t.clientWidth / c.width, t.clientHeight / c.height);
      c.style.width = c.width * k + "px"; c.style.height = c.height * k + "px";
      c.style.margin = "0 auto"; c.style.display = "block";
    } else { c.style.width = c.width + "px"; c.style.height = c.height + "px"; c.style.margin = "0"; }
  }
  _paint(text) {
    const g = this._canvas.getContext("2d");
    g.fillStyle = "#20262b"; g.fillRect(0, 0, 1600, 1000);
    g.fillStyle = "#f6f7f4"; g.fillRect(60, 50, 1480, 900);
    g.fillStyle = "#dfe3dc"; g.fillRect(60, 50, 1480, 70);
    g.fillStyle = "#ffffff"; g.fillRect(200, 66, 900, 38);
    g.fillStyle = "#23302a"; g.font = "28px monospace"; g.fillText(text, 110, 220);
  }
  sendCredentials(creds) {
    if (creds && creds.password) this._open();
    else this.dispatchEvent(new CustomEvent("securityfailure", { detail: { status: 1 } }));
  }
  clipboardPasteFrom(text) { this._paint("pasted: " + text.slice(0, 60)); }
  sendKey() {}
  focus() { this._canvas.focus(); }
  disconnect() {
    clearTimeout(this._timer); clearInterval(this._fit);
    this._canvas.remove();
    this.dispatchEvent(new CustomEvent("disconnect", { detail: { clean: true } }));
  }
}
"""


class State:
    def __init__(self) -> None:
        self.reset(ready=False, empty=False)
        self.down = False

    def reset(self, ready: bool, empty: bool, legacy: bool = False, commands: dict | None = None,
              generated: bool = False, onboarding: bool = False) -> None:
        self.legacy = legacy
        self.password_generated = generated and ready
        done = ready and not onboarding  # the fake bay has been in use: nothing left to explain
        self.onboarding = {"viewer": done, "agent": done, "task": done, "dismissed": done}
        self.extra_commands = {str(k): str(v) for k, v in (commands or {}).items()}
        self.idle_sleep_minutes = 30
        self.admin_password: str | None = DEV_PASSWORD if ready else None
        self.agent_token = "tb_" + secrets.token_urlsafe(24)
        self.sessions: set[str] = set()
        self.boxes: dict[str, dict] = {}
        if ready and not empty:
            self.add("work", "Work accounts")
            self.add("personal", "Personal accounts")
            self.add("ads", "Ad accounts and billing", autonomy="full")
            self.add("research", "Long-running research agent")
            self.add("social", "Social media scheduling")
            self.add("qa", "Clean browser for testing")
            now = time.time()
            for box in self.boxes.values():
                box["ready_at"] = 0.0
            self.boxes["work"]["sessions"] = [
                {"id": "a1f3c9d2", "client": "claude-code 2.1", "windows": 2, "last_used": now, "has_focus": True,
                 "active": True},
                {"id": "9c2e77b0", "client": "cursor", "windows": 1, "last_used": now - 400, "has_focus": False},
            ]
            self.set_focus(self.boxes["work"], "agent")
            self.set_focus(self.boxes["personal"], "person")
            self.boxes["ads"]["sessions"] = [
                {"id": "5be0a411", "client": "codex", "windows": 1, "last_used": now - 95, "has_focus": True},
            ]
            self.set_focus(self.boxes["ads"], "need")
            self.boxes["research"]["status"]["rdp"] = False
            self.boxes["research"]["aspect"] = (16, 9)
            self.boxes["research"]["idle_sleep_minutes"] = 0
            self.boxes["research"]["sessions"] = [
                {"id": "77aa0f31", "client": "claude-code 2.1", "windows": 4, "last_used": now - 7300,
                 "has_focus": False},
            ]
            self.boxes["social"]["asleep"] = True
            self.boxes["qa"]["stopped"] = True

    def set_focus(self, box: dict, kind: str | None) -> None:
        """kind: "person" (somebody in the viewer), "agent", "need" (an agent called box_view) or None."""
        now = time.time()
        first = box["sessions"][0] if box["sessions"] else None
        for sess in box["sessions"]:
            sess["has_focus"] = kind in ("agent", "need") and sess is first
        if kind == "person":
            box["focus"] = {"who": "viewer", "kind": "person", "reason": "a person is using the viewer",
                            "until": now + 300, "session": None}
        elif kind in ("agent", "need") and first:
            reason = "a person is looking through the viewer" if kind == "need" else "requested by the session"
            box["focus"] = {"who": f"{first['client']} (session {first['id']})", "kind": "agent", "reason": reason,
                            "until": now + 500, "session": first["id"]}
        else:
            box["focus"] = None

    def add(self, name: str, purpose: str, autonomy: str = "ask") -> dict:
        index = 1
        while index in {s["index"] for s in self.boxes.values()}:
            index += 1
        box = {
            "name": name,
            "purpose": purpose,
            "index": index,
            "rdp_port": 3389 + index,
            "status": {"display": True, "browser": True, "rdp": True},
            "sessions": [],
            "focus": None,
            "password": secrets.token_urlsafe(6)[:8],
            "stopped": False,
            "asleep": False,  # browser stopped after idle_sleep_minutes without use; screen and RDP stay up
            "autonomy": autonomy,
            "idle_sleep_minutes": None,  # None: the installation's default
            "aspect": (16, 10),
            "ready_at": time.time() + 4,  # a new box takes a moment to come up
        }
        self.boxes[name] = box
        return box

    def status(self, box: dict) -> dict:
        booting = time.time() < box["ready_at"]
        st = {k: (v and not booting and not box["stopped"]) for k, v in box["status"].items()}
        asleep = box["asleep"] and not box["stopped"]
        if asleep:
            st["browser"] = False
        out = {**st, "up": st["display"] and st["browser"], "stopped": box["stopped"]}
        return out if self.legacy else {**out, "asleep": asleep}

    def memory_mb(self, box: dict) -> float | None:
        st = self.status(box)
        if not st["display"]:
            return None
        if not st["browser"]:
            return 38.0  # a sleeping box keeps only its screen
        windows = sum(s["windows"] for s in box["sessions"])
        return round(290 + 135 * windows + 17 * box["index"] + (time.time() // 5 % 7) * 3.1, 1)

    def public(self, box: dict) -> dict:
        now = time.time()
        sessions = [{k: (now - 1 if k == "last_used" and s.get("active") else v) for k, v in s.items() if k != "active"}
                    for s in box["sessions"]]
        live = not box["stopped"] and not box["asleep"]
        out = {"name": box["name"], "purpose": box["purpose"], "index": box["index"],
               "rdp_port": 3389 + box["index"], "status": self.status(box),
               "sessions": sessions if live else [], "focus": box["focus"] if live else None}
        if self.legacy:
            return out
        own = box["idle_sleep_minutes"]
        return {**out, "autonomy": box["autonomy"],
                "idle_sleep_minutes": self.idle_sleep_minutes if own is None else own,
                "idle_sleep_default": own is None, "memory_mb": self.memory_mb(box)}


STATE = State()


def err(status: int, message: str, **extra) -> web.Response:
    return web.json_response({"error": message, **extra}, status=status)


def authed(request: web.Request) -> bool:
    if request.cookies.get(COOKIE) in STATE.sessions:
        return True
    return request.headers.get("Authorization") == f"Bearer {STATE.agent_token}"


def open_session(response: web.Response) -> web.Response:
    sid = secrets.token_urlsafe(24)
    STATE.sessions.add(sid)
    response.set_cookie(COOKIE, sid, httponly=True, samesite="Strict", path="/")
    return response


@web.middleware
async def guard(request: web.Request, handler):
    path = request.path
    if path.startswith("/api/"):
        if STATE.down:
            return err(503, "mock: daemon down")
        origin = request.headers.get("Origin")
        if request.method != "GET" and origin and origin != f"{request.scheme}://{request.host}":
            return err(403, "bad origin")
        public = path in ("/api/health", "/api/setup", "/api/login", "/api/logout")
        if path == "/api/state" and STATE.admin_password is None:
            public = True
        if not public and not authed(request):
            return err(401, "sign in first", version="0.1.0", setup_done=STATE.admin_password is not None,
                       min_admin_password=8, max_boxes=10, authenticated=False)
    response = await handler(request)
    response.headers.setdefault("Cache-Control", "no-store")
    return response


async def viewer(request: web.Request) -> web.StreamResponse:
    name = request.match_info["box"]
    if request.cookies.get(COOKIE) not in STATE.sessions:
        raise web.HTTPFound(f"/?next=/viewer/{name}")
    return web.FileResponse(WEB_DIR / "viewer.html")


async def web_file(request: web.Request) -> web.StreamResponse:
    root = WEB_DIR.resolve()
    target = (root / (request.match_info["path"] or "index.html")).resolve()
    if root not in target.parents or not target.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(target, headers={"Cache-Control": "no-cache"})


async def fake_rfb(request: web.Request) -> web.Response:
    return web.Response(text=FAKE_RFB_JS, content_type="text/javascript")


async def state(request: web.Request) -> web.Response:
    done = STATE.admin_password is not None
    base = {"version": "0.1.0", "setup_done": done, "min_admin_password": 8, "max_boxes": 10}
    if not done:
        return web.json_response({**base, "authenticated": False, "boxes": []})
    boxes = [STATE.public(s) for s in STATE.boxes.values()]
    host, _, port = request.host.partition(":")
    extra = {} if STATE.legacy else {
        "idle_sleep_minutes": STATE.idle_sleep_minutes,
        "people_url": f"{request.scheme}://{request.host}",
        "password_generated": STATE.password_generated,
        "onboarding": dict(STATE.onboarding),
        # One open secret request, two days old, so the card's "when and where" line shows.
        "secret_requests": [{"box": "research", "name": "bank-account", "site": "https://connect.stripe.com",
                             "note": "Account number for the payout form", "created": int(time.time()) - 2 * 86400}]
        if "research" in STATE.boxes else [],
    }
    return web.json_response({**base, "authenticated": True, "sandbox": False, "public_host": host,
                              "public_port": int(port or 80), "public_rdp_base": 3389, **extra, "boxes": boxes})


PLUGIN = "claude plugin marketplace add example/trumanbox\nclaude plugin install trumanbox@trumanbox"  # mock data


async def agent(request: web.Request) -> web.Response:
    base = f"{request.scheme}://{request.host}"
    if STATE.legacy:  # a daemon from before the single server: one MCP address per box, only the plugin here
        return web.json_response({"agent_token": STATE.agent_token, "mcp_url": f"{base}/mcp/<box>",
                                  "commands": {"plugin": PLUGIN}})
    commands = {key: value for key, value in commands_of("trumanbox", f"{base}/mcp", STATE.agent_token, "", 0, "", "").items()
                if not key.startswith("rdp_")}
    return web.json_response({"agent_token": STATE.agent_token, "mcp_url": f"{base}/mcp", "server": "trumanbox",
                              "box_mcp_url": f"{base}/mcp/<box>", "commands": commands})


async def change_password(request: web.Request) -> web.Response:
    body = await request.json()
    if body.get("current") != STATE.admin_password:
        return err(403, "the current password is wrong")
    password = body.get("password")
    if not isinstance(password, str) or len(password) < 8:
        return err(400, "the admin password needs at least 8 characters")
    STATE.admin_password = password
    STATE.password_generated = False
    STATE.sessions.clear()  # everyone else is signed out; this browser gets a fresh cookie
    return open_session(web.json_response({"ok": True}))


async def keep_password(request: web.Request) -> web.Response:
    STATE.password_generated = False
    return web.json_response({"ok": True})


async def dismiss_onboarding(request: web.Request) -> web.Response:
    STATE.onboarding["dismissed"] = True
    return web.json_response({"ok": True})


async def health(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "version": "0.1.0"})


async def setup(request: web.Request) -> web.Response:
    if STATE.admin_password is not None:
        return err(409, "already set up")
    body = await request.json()
    password = str(body.get("admin_password") or "")
    if len(password) < 8:
        return err(400, "admin_password must have at least 8 characters")
    wanted = body.get("boxes") or []
    for item in wanted:
        if not NAME_RE.match(str(item.get("name", ""))):
            return err(400, f"invalid box name: {item.get('name')!r}")
    STATE.admin_password = password
    created = [STATE.add(str(i["name"]), str(i.get("purpose", ""))) for i in wanted]
    return open_session(web.json_response(
        {"ok": True, "agent_token": STATE.agent_token, "boxes": [secrets_of(request, s) for s in created]}))


async def login(request: web.Request) -> web.Response:
    body = await request.json()
    if STATE.admin_password is None or body.get("password") != STATE.admin_password:
        return err(401, "wrong password")
    return open_session(web.json_response({"ok": True}))


async def logout(request: web.Request) -> web.Response:
    STATE.sessions.discard(request.cookies.get(COOKIE, ""))
    response = web.json_response({"ok": True})
    response.del_cookie(COOKIE, path="/")
    return response


async def create_box(request: web.Request) -> web.Response:
    body = await request.json()
    name = str(body.get("name") or "")
    if not NAME_RE.match(name):
        return err(400, "invalid box name")
    if name in STATE.boxes:
        return err(409, "box exists")
    box = STATE.add(name, str(body.get("purpose") or ""))
    return web.json_response({"ok": True, "name": name, "index": box["index"], **secrets_of(request, box)}, status=201)


def find(request: web.Request) -> dict:
    box = STATE.boxes.get(request.match_info["box"])
    if box is None:
        raise web.HTTPNotFound(text='{"error": "no such box"}', content_type="application/json")
    return box


async def update_box(request: web.Request) -> web.Response:
    """PATCH: any of purpose, autonomy ("ask" | "full"), idle_sleep_minutes (0 never; null the default)."""
    if STATE.legacy:
        return err(405, "method not allowed")
    box = find(request)
    body = await request.json()
    allowed = {"purpose", "autonomy", "idle_sleep_minutes"}
    if not isinstance(body, dict) or not body or set(body) - allowed:
        return err(400, f"send any of {', '.join(sorted(allowed))}")
    if "autonomy" in body and body["autonomy"] not in ("ask", "full"):
        return err(400, 'autonomy is "ask" or "full"')
    idle = body.get("idle_sleep_minutes")
    if idle is not None and (isinstance(idle, bool) or not isinstance(idle, int) or not 0 <= idle <= 10080):
        return err(400, "idle_sleep_minutes is a whole number of minutes from 0 (never) to 10080, or null for the default")
    if "purpose" in body:
        if not isinstance(body["purpose"], str):
            return err(400, "purpose is a text")
        box["purpose"] = body["purpose"].strip()[:200]
    if "autonomy" in body:
        box["autonomy"] = body["autonomy"]
    if "idle_sleep_minutes" in body:
        box["idle_sleep_minutes"] = idle
    return web.json_response({"ok": True, "box": STATE.public(box)})


async def delete_box(request: web.Request) -> web.Response:
    box = find(request)
    del STATE.boxes[box["name"]]
    return web.json_response({"ok": True, "purged": request.query.get("purge") == "1"})


async def lifecycle(request: web.Request) -> web.Response:
    box = find(request)
    action = request.match_info["action"]
    await asyncio.sleep(0.8)
    actions: list[str] = []
    if action == "stop":
        box["stopped"] = True
        box["sessions"], box["focus"] = [], None
    else:
        actions = [f"started {k}" for k, up in STATE.status(box).items() if k in box["status"] and not up]
        box["stopped"], box["asleep"], box["ready_at"] = False, False, 0.0  # start also wakes a sleeping box
        box["status"] = {"display": True, "browser": True, "rdp": True}
    return web.json_response({"ok": True, "actions": actions, "status": STATE.status(box)})


def secrets_of(request: web.Request, box: dict) -> dict:
    name, password, token = box["name"], box["password"], STATE.agent_token
    host = request.host.split(":")[0]
    rdp_port = 3389 + box["index"]
    base = f"{request.scheme}://{request.host}"
    mcp_url = f"{base}/mcp/{name}"
    server = f"trumanbox-{name}"
    return {
        "box": name,
        "password": password,
        "rdp": {"host": host, "port": rdp_port, "address": f"{host}:{rdp_port}", "username": name, "password": password},
        "viewer_url": f"{base}/viewer/{name}",
        "mcp_url": mcp_url,
        "agent_token": token,
        "commands": commands_of(server, mcp_url, token, host, rdp_port, name, password),
    }


def commands_of(server: str, mcp_url: str, token: str, host: str, rdp_port: int, name: str, password: str) -> dict:
    """Same keys and kinds of text as trumanbox/api.py: shell, TOML or a JSON document per client."""
    bearer = {"Authorization": f"Bearer {token}"}

    def doc(value: dict) -> str:
        return json.dumps(value, indent=2)

    base = {
        "claude": (f'claude mcp add --transport http -s user {server} {mcp_url} '
                   f'--header "Authorization: Bearer {token}"'),
        "mcp_json": doc({"mcpServers": {server: {"type": "http", "url": mcp_url, "headers": bearer}}}),
        "rdp_windows": f"mstsc /v:{host}:{rdp_port}",
        "rdp_freerdp": f"xfreerdp /v:{host}:{rdp_port} /u:{name} /p:{password} /cert:tofu",
        "plugin": PLUGIN,
    }
    if STATE.legacy:
        return base
    return {
        **base,
        "codex": f'[mcp_servers.{server}]\nurl = "{mcp_url}"\nbearer_token_env_var = "TRUMANBOX_TOKEN"',
        "codex_env": f"export TRUMANBOX_TOKEN={token}",
        "claude_headless": f'--allowedTools "mcp__{server}"',
        "codex_headless": 'default_tools_approval_mode = "approve"',
        "gemini": doc({"mcpServers": {server: {"httpUrl": mcp_url, "headers": bearer}}}),
        "cursor": doc({"mcpServers": {server: {"url": mcp_url, "headers": bearer}}}),
        "vscode": doc({"servers": {server: {"type": "http", "url": mcp_url, "headers": bearer}}}),
        "mcp_remote": (f'npx -y mcp-remote {mcp_url} --transport http-only '
                       f'--header "Authorization: Bearer {token}"'),
        **STATE.extra_commands,
    }


async def box_secrets(request: web.Request) -> web.Response:
    return web.json_response(secrets_of(request, find(request)))


# ----- fake thumbnails: a tiny RGB rasterizer, no imaging library -----

PALETTE = [(88, 130, 255), (255, 138, 76), (140, 92, 246), (46, 184, 134), (236, 72, 120)]


def png(width: int, height: int, rows: list[bytearray]) -> bytes:
    raw = b"".join(b"\x00" + bytes(r) for r in rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def thumbnail(box: dict, width: int) -> bytes:
    width = max(120, min(width, 1600))
    aw, ah = box["aspect"]
    height = width * ah // aw
    u = width / 480  # design unit
    accent = PALETTE[(box["index"] - 1) % len(PALETTE)]
    rows = [bytearray(bytes((36, 42, 48)) * width) for _ in range(height)]

    def rect(x: float, y: float, w: float, h: float, color: tuple[int, int, int]) -> None:
        x0, x1 = max(0, int(x * u)), min(width, int((x + w) * u))
        y0, y1 = max(0, int(y * u)), min(height, int((y + h) * u))
        if x1 <= x0:
            return
        span = bytes(color) * (x1 - x0)
        for yy in range(y0, y1):
            rows[yy][x0 * 3 : x1 * 3] = span

    tick = int(time.time() / 2)
    rect(0, 0, 480, 26, (222, 226, 220))  # tab strip
    rect(8, 6, 120, 20, (248, 249, 246))  # active tab
    rect(16, 13, 8, 8, accent)
    rect(30, 14, 70, 5, (150, 158, 150))
    rect(0, 26, 480, 24, (248, 249, 246))  # toolbar
    rect(70, 31, 300, 14, (232, 235, 229))  # address bar
    rect(78, 36, 90 + (tick * 13) % 120, 4, (150, 158, 150))
    rect(0, 50, 480, 250, (252, 252, 250))  # page
    for x in range(140, 480, 2):  # hairlines: a blurry thumbnail shows here first
        rect(x, 100, 1 / u, 6, (120, 126, 120))
    rect(0, 50, 480, 46, accent)  # page header
    rect(24, 66, 110, 12, (255, 255, 255))
    rect(24, 116, 200, 14, (40, 48, 44))
    for i in range(5):
        rect(24, 144 + i * 16, 150 + ((i * 53 + box["index"] * 31) % 110), 6, (196, 202, 196))
    rect(280, 116, 176, 110, (236, 239, 233))
    rect(292, 128, 152, 60, tuple(min(255, c + 90) for c in accent))
    rect(292, 198, 60 + (tick * 29) % 90, 8, accent)  # moves every 2 s: shows the feed is live
    rect(24, 240, 88, 24, accent)
    cx, cy = 200 + (tick * 37) % 180, 150 + (tick * 23) % 90  # the "mouse"
    rect(cx, cy, 7, 10, (20, 24, 22))
    return png(width, height, rows)


async def screenshot(request: web.Request) -> web.Response:
    box = find(request)
    status = STATE.status(box)
    if not status["display"] or box["asleep"]:
        return err(409, "display is down" if not status["display"] else "the box is asleep")
    try:
        width = int(request.query.get("w", "480"))
    except ValueError:
        width = 480
    return web.Response(body=thumbnail(box, width), content_type="image/png")


async def mock_reset(request: web.Request) -> web.Response:
    body = await request.json() if request.can_read_body else {}
    STATE.reset(ready=bool(body.get("ready")), empty=bool(body.get("empty")), legacy=bool(body.get("legacy")),
                commands=body.get("commands"), generated=bool(body.get("generated")),
                onboarding=bool(body.get("onboarding")))
    STATE.down = False
    return web.json_response({"ok": True})


async def mock_onboarding(request: web.Request) -> web.Response:
    body = await request.json()
    for key in STATE.onboarding:
        if key in body:
            STATE.onboarding[key] = bool(body[key])
    return web.json_response({"ok": True, "onboarding": STATE.onboarding})


async def mock_down(request: web.Request) -> web.Response:
    body = await request.json() if request.can_read_body else {}
    STATE.down = bool(body.get("down", True))
    return web.json_response({"ok": True, "down": STATE.down})


async def mock_box(request: web.Request) -> web.Response:
    body = await request.json()
    box = STATE.boxes.get(str(body.get("name")))
    if box is None:
        return err(404, "no such box")
    if "asleep" in body:
        box["asleep"] = bool(body["asleep"])
    if "focus" in body:
        STATE.set_focus(box, body["focus"])
    return web.json_response({"ok": True, "box": STATE.public(box)})


def build() -> web.Application:
    app = web.Application(middlewares=[guard])
    r = app.router
    r.add_get("/viewer/{box}", viewer)
    r.add_get("/novnc/core/rfb.js", fake_rfb)
    r.add_get("/api/health", health)
    r.add_get("/api/state", state)
    r.add_get("/api/agent", agent)
    r.add_post("/api/setup", setup)
    r.add_post("/api/login", login)
    r.add_post("/api/logout", logout)
    r.add_post("/api/password", change_password)
    r.add_post("/api/password/keep", keep_password)
    r.add_post("/api/onboarding/dismiss", dismiss_onboarding)
    r.add_post("/api/boxes", create_box)
    r.add_delete("/api/boxes/{box}", delete_box)
    r.add_patch("/api/boxes/{box}", update_box)
    r.add_post("/api/boxes/{box}/{action:start|stop|revive}", lifecycle)
    r.add_get("/api/boxes/{box}/screenshot.png", screenshot)
    r.add_get("/api/boxes/{box}/secrets", box_secrets)
    r.add_post("/mock/reset", mock_reset)
    r.add_post("/mock/down", mock_down)
    r.add_post("/mock/box", mock_box)
    r.add_post("/mock/onboarding", mock_onboarding)
    r.add_get("/{path:.*}", web_file)  # last: the panel's files at /, like the daemon
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", type=int, default=16971)
    parser.add_argument("--ready", action="store_true", help="start already set up, with fake boxes")
    parser.add_argument("--empty", action="store_true", help="with --ready: no boxes")
    parser.add_argument("--legacy", action="store_true", help="answer like a daemon without the newer fields")
    parser.add_argument("--generated", action="store_true", help="with --ready: the admin password was generated")
    parser.add_argument("--onboarding", action="store_true", help="with --ready: the first-steps checklist is untouched")
    args = parser.parse_args()
    STATE.reset(ready=args.ready, empty=args.empty, legacy=args.legacy, generated=args.generated,
                onboarding=args.onboarding)
    web.run_app(build(), host="127.0.0.1", port=args.port, print=lambda *_: None)


if __name__ == "__main__":
    main()
