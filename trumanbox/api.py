"""HTTP API of the daemon: ``/api/*``, the viewer page and its VNC websocket, static files.

Who may call what (docs/ARCHITECTURE.md, "HTTP surface"):

- cookie   the panel session, set by ``/api/login`` or ``/api/setup`` (``HttpOnly``, ``SameSite=Strict``)
- bearer   an agent token, ``Authorization: Bearer tb_...``. A box token (``secrets.new_box_token``) only
           sees its boxes: the state document lists those, and any other box answers ``404``
- Every state-changing route and the websocket reject a request whose ``Origin`` is not the daemon itself.

How the web viewer reaches the screen: the browser opens ``WS /api/boxes/<s>/vnc`` with the panel cookie.
The daemon connects to the box's Xvnc, does the VNC password authentication itself, and tells the
browser that no authentication is needed. The box password never reaches the page.
"""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import os
import time
import weakref
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import WSMsgType, web

from . import (__version__, activity, alerts, config, handoff, logins, memory, onboarding, profiles, runtime, secrets,
               settings, updates, vault)
from .config import Config, Box

log = logging.getLogger("trumanbox.api")

VERSION = __version__
COOKIE = "trumanbox_session"
VIEWER_UP_TIMEOUT_S = 60  # the longest a viewer waits for its box to wake before it is told it failed
WEB_DIR = Path(__file__).parent / "web"
MAX_BOXES = int(os.environ.get("TRUMANBOX_MAX_BOXES", "10"))  # the image publishes RDP ports 3390-3399
# Where the project is published: github.com/<REPO>, and the image at ghcr.io/<lowercase REPO>.
REPO = "NicolasCarrasco/trumanbox"
HUB_SERVER = "trumanbox"  # the name the single MCP server is registered under: tools read mcp__trumanbox__*
IMAGE = f"ghcr.io/{REPO.lower()}"

TASKS: web.AppKey[set] = web.AppKey("trumanbox_tasks", set)
VIEWERS: web.AppKey[weakref.WeakSet] = web.AppKey("trumanbox_viewers", weakref.WeakSet)

_config_lock = asyncio.Lock()
_login_failures: list[float] = []
_unlock_failures: list[float] = []
_shots: dict[tuple[str, int], tuple[float, bytes]] = {}
ws_box: "weakref.WeakKeyDictionary[web.WebSocketResponse, str]" = weakref.WeakKeyDictionary()  # open viewers


def novnc_dir() -> Path:
    return Path(os.environ.get("TRUMANBOX_NOVNC_DIR", "/opt/novnc"))


# ---------------------------------------------------------------- helpers

def _json(data, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})


def _error(status: int, message: str, **extra) -> web.Response:
    return _json({"error": message, **extra}, status)


def has_cookie(request: web.Request) -> bool:
    return secrets.check_session(request.cookies.get(COOKIE, ""))


def bearer_grant(request: web.Request) -> secrets.Grant | None:
    """What the request's bearer token reaches (``secrets.grant``), or None without a valid one."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return secrets.grant(token.strip()) if scheme.lower() == "bearer" else None


def has_bearer(request: web.Request) -> bool:
    return bearer_grant(request) is not None


def _scope(request: web.Request) -> frozenset | None:
    """The boxes this request may see: None (all of them) with the panel cookie or the installation's
    token; a box token's boxes otherwise; none at all without either (deny by default, should a route ever
    call this before checking who is asking)."""
    if has_cookie(request):
        return None
    grant = bearer_grant(request)
    return grant.boxes if grant is not None else frozenset()


def origin_ok(request: web.Request, cfg: Config | None = None) -> bool:
    """True when there is no ``Origin`` header (not a browser) or it names this daemon."""
    origin = request.headers.get("Origin")
    if origin is None:
        return True
    cfg = cfg or config.load()
    netloc = urlsplit(origin).netloc.lower()
    allowed = {request.headers.get("Host", "").lower(), f"{cfg.public_host}:{cfg.public_port}".lower(),
               urlsplit(cfg.public_url).netloc.lower(), urlsplit(cfg.people_url).netloc.lower()}
    return bool(netloc) and netloc in allowed


def _setup_host_ok(request: web.Request, cfg: Config) -> bool:
    """First-run setup has no password to protect it, so it only answers to a host name it knows.

    That closes DNS rebinding (a web page that points its own domain at 127.0.0.1) during the
    minutes between ``docker run`` and the wizard. IP addresses and ``localhost`` are always fine.
    """
    host = urlsplit("//" + request.headers.get("Host", "")).hostname or ""
    if host in ("localhost", config.FRIENDLY_HOST, cfg.public_host.lower()):
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _box(request: web.Request, cfg: Config, scope: frozenset | None = None) -> Box:
    """The box the route names. A box out of a box token's reach (``scope``) does not exist for it."""
    box = cfg.boxes.get(request.match_info["box"])
    if box is None or (scope is not None and box.name not in scope):
        raise web.HTTPNotFound(text=json.dumps({"error": "no such box"}), content_type="application/json")
    return box


def _mcp():
    """The MCP gateway, if that part is installed."""
    try:
        from . import mcp
        return mcp
    except Exception:  # noqa: BLE001 - a broken gateway must not take the panel down
        return None


def sessions(name: str) -> list:
    mcp = _mcp()
    if mcp is None or not hasattr(mcp, "sessions"):
        return []
    try:
        return list(mcp.sessions(name))
    except Exception:  # noqa: BLE001
        log.exception("mcp.sessions(%s) failed", name)
        return []


def _tokens(name: str) -> dict | None:
    """What agents spent in tokens on this box today, estimated (``mcp.usage``); None without the gateway."""
    mcp = _mcp()
    try:
        return mcp.usage(name) if mcp is not None and hasattr(mcp, "usage") else None
    except Exception:  # noqa: BLE001
        log.exception("mcp.usage(%s) failed", name)
        return None


def _focus(box: Box) -> dict | None:
    """Who holds the screen: ``mcp.focus(box)``, the one shape every client reads."""
    mcp = _mcp()
    if mcp is None or not hasattr(mcp, "focus"):
        return None
    try:
        return mcp.focus(box.name)
    except Exception:  # noqa: BLE001
        log.exception("mcp.focus(%s) failed", box.name)
        return None


def in_use(box: Box) -> str | None:
    """Why the box should not go to sleep right now (a person on its screen, a session at work), or None."""
    if box.name in ws_box.values():
        return "a person is in the viewer"
    if runtime.screen_clients(box):
        return "a client is connected to the screen"
    waiting = handoff.pending(box.name)
    if waiting:  # the person may be mid sign-in on its screen (and back in a moment, from a phone)
        return f"handoff {waiting[0].get('id')} waits for the person"
    for session in sessions(box.name):
        if session.get("busy") or session.get("windows"):
            return f"session {session.get('id')} has work open"
    return None



def viewers(name: str) -> int:
    """How many web viewers are connected to that box right now."""
    return sum(1 for box_name in ws_box.values() if box_name == name)


async def person_focus(name: str, who: str, minutes: float) -> None:
    """The screen is a person's while they are on it (``who`` is "viewer" or "rdp"); ``minutes <= 0``
    gives it back to the agents."""
    mcp = _mcp()
    if mcp is None or not hasattr(mcp, "take_focus"):
        return
    try:
        await mcp.take_focus(name, who, minutes)
    except Exception:  # noqa: BLE001
        log.exception("mcp.take_focus failed")


async def retire_idle(min_idle_s: float = 120) -> int:
    """Memory is short: let the gateway stop the Playwright processes of quiet sessions. How many."""
    mcp = _mcp()
    if mcp is None or not hasattr(mcp, "retire_idle"):
        return 0
    try:
        return await mcp.retire_idle(min_idle_s)
    except Exception:  # noqa: BLE001
        log.exception("mcp.retire_idle failed")
        return 0


async def box_slept(name: str) -> None:
    """The box went to sleep: let the gateway stop the Playwright processes that pointed at its browser."""
    mcp = _mcp()
    if mcp is not None and hasattr(mcp, "box_slept"):
        try:
            await mcp.box_slept(name)
        except Exception:  # noqa: BLE001
            log.exception("mcp.box_slept(%s) failed", name)


def background(app: web.Application, coro) -> asyncio.Task:
    """Run a coroutine without waiting for it; errors are logged, the task is kept until it ends."""
    async def guarded():
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.error("background task failed: %s", exc)
    task = asyncio.get_running_loop().create_task(guarded())
    app[TASKS].add(task)
    task.add_done_callback(app[TASKS].discard)
    return task


def _need(request: web.Request, *, cookie: bool = True, bearer: bool = False, mutate: bool = False):
    """Authorize or raise. ``mutate`` adds the Origin check."""
    if mutate and not origin_ok(request):
        raise web.HTTPForbidden(text=json.dumps({"error": "cross-origin request refused"}),
                                content_type="application/json")
    if (cookie and has_cookie(request)) or (bearer and has_bearer(request)):
        return
    raise web.HTTPUnauthorized(text=json.dumps({"error": "sign in first", "setup_done": secrets.setup_done()}),
                               content_type="application/json")


async def _body(request: web.Request) -> dict:
    try:
        data = await request.json()
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text=json.dumps({"error": "send a JSON object"}), content_type="application/json")
    return data


def _base_url(cfg: Config) -> str:
    return cfg.public_url


def plugin_command() -> str:
    """The lines that install the Claude Code plugin from this project's marketplace."""
    return (f"claude plugin marketplace add {REPO}\n"
            "claude plugin install trumanbox@trumanbox")


def connect_commands(server: str, mcp_url: str, token: str) -> dict:
    """What to paste into an MCP client to connect it. Every value is ready to copy.

    ``claude`` and ``codex_env`` are shell commands; ``codex`` is TOML for ``~/.codex/config.toml``;
    ``mcp_json`` is the JSON document most other clients read. ``<client>_headless`` is what an
    unattended run of that client (``claude -p``, ``codex exec``) needs to call the tools without
    stopping to ask: a flag for Claude Code, a line of the TOML table for Codex.
    """
    bearer = {"Authorization": f"Bearer {token}"}
    return {
        "claude": (f'claude mcp add --transport http -s user {server} {mcp_url} '
                   f'--header "Authorization: Bearer {token}"'),
        "codex": f'[mcp_servers.{server}]\nurl = "{mcp_url}"\nbearer_token_env_var = "TRUMANBOX_TOKEN"',
        "codex_env": f"export TRUMANBOX_TOKEN={token}",
        "mcp_json": json.dumps({"mcpServers": {server: {"type": "http", "url": mcp_url, "headers": bearer}}},
                               indent=2),
        "claude_headless": f'--allowedTools "mcp__{server}"',
        "codex_headless": 'default_tools_approval_mode = "approve"',
    }


def box_secrets(cfg: Config, box: Box) -> dict:
    """Everything a person needs to reach a box's screen: password, viewer link, RDP address."""
    password = secrets.box_password(box.name)
    rdp_port = cfg.public_rdp_base + box.index
    return {
        "box": box.name,
        "password": password,
        "rdp": {"host": cfg.public_host, "port": rdp_port, "address": f"{cfg.public_host}:{rdp_port}",
                "username": box.name, "password": password},
        "viewer_url": f"{cfg.people_url}/viewer/{box.name}",
        "commands": {
            "rdp_windows": f"mstsc /v:{cfg.public_host}:{rdp_port}",
            "rdp_freerdp": f"xfreerdp /v:{cfg.public_host}:{rdp_port} /u:{box.name} /p:{password} /cert:tofu",
        },
    }


def hub_url(cfg: Config) -> str:
    """The single MCP endpoint, which reaches every box (docs/MCP.md)."""
    return f"{_base_url(cfg)}/mcp"


def hub_commands(cfg: Config) -> dict:
    """What to paste into an MCP client to connect the one server ``trumanbox`` (every box, and the
    tools to create and manage them), plus the lines that install the Claude Code plugin."""
    return {**connect_commands(HUB_SERVER, hub_url(cfg), secrets.agent_token()), "plugin": plugin_command()}


def connect_info(cfg: Config) -> dict:
    """Everything needed to reach this installation, in one document: what ``trumanbox connect-info``
    and ``trumanbox setup`` print. It holds the agent token and every box's password.

    ``mcp_url`` and ``commands`` are the single MCP server; each box carries what a person needs."""
    boxes = []
    for box in sorted(cfg.boxes.values(), key=lambda b: b.index):
        sec = box_secrets(cfg, box)
        boxes.append({"name": box.name, "purpose": box.purpose, "autonomy": box.autonomy,
                      "viewer_url": sec["viewer_url"], "rdp": sec["rdp"]})
    return {
        "setup_done": secrets.setup_done(),
        "panel_url": cfg.people_url,
        "agent_token": secrets.agent_token(),
        "mcp_url": hub_url(cfg),
        "commands": hub_commands(cfg),
        "boxes": boxes,
    }


async def _box_state(cfg: Config, box: Box) -> dict:
    status, memory_used = await asyncio.gather(runtime.status(box), runtime.memory_mb(box))
    asleep = runtime.asleep(box) and not status["browser"]
    info = runtime.sleep_info(box) if asleep else {}
    open_sessions = sessions(box.name)
    mem = memory.load(box)  # the sign-in check is never waited for here: see state()
    return {
        "name": box.name,
        "purpose": box.purpose,
        "notes": mem["notes"],
        "sites": mem["sites"],
        "seen_sites": memory.seen_sites(mem),
        "logins": logins.report(mem),
        "logins_checked": logins.checked_at(mem),
        "index": box.index,
        "rdp_port": cfg.public_rdp_base + box.index,
        "autonomy": box.autonomy,
        "idle_sleep_minutes": cfg.idle_sleep(box),
        "idle_sleep_default": box.idle_sleep_minutes is None,
        "show_pointer": box.show_pointer,
        "pace": box.pace,
        "image_quality": box.image_quality,
        "chrome_profile": profiles.summary(box),  # the profile agents use (trumanbox/profiles.py)
        "chrome_profiles": profiles.listing(box),
        "chrome_sync": box.chrome_sync,
        "site_notes": mem["site_notes"],
        "tokens": _tokens(box.name),
        "memory_mb": memory_used,
        "freed_mb": info.get("freed_mb") if asleep else None,
        "status": {**status, "up": status["display"] and status["browser"], "stopped": not runtime.wanted(box),
                   "asleep": asleep, "fresh": asleep and info.get("why") == "new"},
        "sessions": open_sessions,
        "focus": _focus(box),
        "alerts": alerts.recent(box.name, 5),  # sensitive actions (alerts.py): names and sites, never values
    }


def _add_box(cfg: Config, item: dict) -> Box:
    """A new box from ``{name, purpose?, autonomy?, idle_sleep_minutes?}`` (validated; the caller saves)."""
    name = item.get("name")
    if not isinstance(name, str):
        raise ValueError("a box needs a name")
    box = config.add_box(cfg, config.slug(name), str(item.get("purpose") or "").strip()[:200])
    try:
        if box.index > MAX_BOXES:
            raise ValueError(f"this installation is limited to {MAX_BOXES} boxes")
        pins = settings.pinned(box.name)  # what settings.json fixes for this name wins over the request
        given = {key: item[key] for key in ("autonomy", "idle_sleep_minutes", "show_pointer", "pace", "image_quality")
                 if key in item and key not in pins}
        if given:
            box = config.update_box(cfg, box.name, **given)
    except ValueError:
        del cfg.boxes[box.name]
        raise
    return box


def _session_cookie(request: web.Request, response: web.Response) -> None:
    secure = request.secure or request.headers.get("X-Forwarded-Proto", "") == "https"
    response.set_cookie(COOKIE, secrets.new_session(), max_age=secrets.SESSION_TTL, path="/",
                        httponly=True, samesite="Strict", secure=secure)


# ---------------------------------------------------------------- middleware

@web.middleware
async def middleware(request: web.Request, handler):
    if request.path.startswith("/mcp"):
        return await handler(request)
    try:
        response = await handler(request)
    except web.HTTPException as exc:
        if request.path.startswith("/api/") and exc.content_type != "application/json":
            return _error(exc.status, exc.reason or "error")
        raise
    except (runtime.BoxError, ValueError) as exc:
        status = 503 if isinstance(exc, runtime.BoxError) else 409 if isinstance(exc, config.Pinned) else 400
        return _error(status, str(exc))
    except Exception:  # noqa: BLE001
        log.exception("%s %s failed", request.method, request.path)
        return _error(500, "internal error; see the daemon log")
    if not response.prepared:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return response


# ---------------------------------------------------------------- setup, login

async def health(request: web.Request) -> web.Response:
    return _json({"ok": True, "version": VERSION})


async def setup_first_run(request: web.Request) -> web.Response:
    """``{admin_password, boxes: [{name, purpose}]}``. Works once: while there is no admin password."""
    cfg = config.load()
    if not origin_ok(request, cfg):
        return _error(403, "cross-origin request refused")
    if not _setup_host_ok(request, cfg):
        return _error(403, "open the panel by IP address or as localhost to run the setup, "
                           "or set TRUMANBOX_PUBLIC_HOST to the name you use")
    body = await _body(request)
    async with _config_lock:
        if secrets.setup_done():
            return _error(409, "setup was already done; sign in instead")
        cfg = config.load()
        wanted = body.get("boxes") or []
        if not isinstance(wanted, list):
            return _error(400, "boxes must be a list")
        password = body.get("admin_password")
        if not isinstance(password, str) or len(password) < secrets.MIN_ADMIN_PASSWORD:
            return _error(400, f"the admin password needs at least {secrets.MIN_ADMIN_PASSWORD} characters")
        created = []
        for item in wanted:  # validate everything before anything is written
            if not isinstance(item, dict):
                return _error(400, "each box is an object with name and purpose")
            created.append(_add_box(cfg, item))
        secrets.set_admin_password(password, generated=body.get("generated") is True)
        config.save(cfg)
    for box in created:
        secrets.box_password(box.name)
    background(request.app, _start_all(created))
    response = _json({"ok": True, "agent_token": secrets.agent_token(),
                      "mcp_url": hub_url(cfg), "commands": hub_commands(cfg),
                      "boxes": [box_secrets(cfg, box) for box in created]})
    _session_cookie(request, response)
    return response


async def _start_all(boxes: list[Box]) -> None:
    """Bring new boxes up. Their browsers wait for the first use (a browser nobody has used yet is some
    300 MB for nothing), unless the box is set never to sleep: that one starts whole."""
    cfg = config.load()
    for box in boxes:  # one at a time
        try:
            if cfg.idle_sleep(box) > 0:
                await runtime.start_asleep(box)
            else:
                await runtime.ensure_up(box)
        except Exception as exc:  # noqa: BLE001
            log.error("box %s did not start: %s", box.name, exc)


async def login(request: web.Request) -> web.Response:
    if not origin_ok(request):
        return _error(403, "cross-origin request refused")
    now = time.time()
    _login_failures[:] = [t for t in _login_failures if now - t < 300]
    if len(_login_failures) >= 10:
        return _error(429, "too many wrong passwords; wait a few minutes")
    body = await _body(request)
    if not secrets.setup_done():
        return _error(409, "setup has not been done yet", setup_done=False)
    ok = await asyncio.get_running_loop().run_in_executor(
        None, secrets.check_admin_password, body.get("password"))
    if not ok:
        _login_failures.append(now)
        await asyncio.sleep(0.5)
        return _error(401, "wrong password")
    response = _json({"ok": True})
    _session_cookie(request, response)
    return response


async def logout(request: web.Request) -> web.Response:
    if not origin_ok(request):
        return _error(403, "cross-origin request refused")
    secrets.end_session(request.cookies.get(COOKIE, ""))  # the cookie stops working, here and in any copy
    response = _json({"ok": True})
    response.del_cookie(COOKIE, path="/")
    return response


async def change_password(request: web.Request) -> web.Response:
    """``{current, password}``: the person sets a password of their own. Everybody else is signed out;
    the caller gets a fresh cookie."""
    _need(request, mutate=True)
    body = await _body(request)
    ok = await asyncio.get_running_loop().run_in_executor(
        None, secrets.check_admin_password, body.get("current"))
    if not ok:
        await asyncio.sleep(0.5)
        return _error(403, "the current password is wrong")
    secrets.set_admin_password(body.get("password"))  # ValueError (too short) becomes a 400
    response = _json({"ok": True})
    _session_cookie(request, response)
    return response


async def keep_password(request: web.Request) -> web.Response:
    """The person keeps the password the installer generated: the panel stops offering to change it."""
    _need(request, mutate=True)
    secrets.keep_generated_password()
    return _json({"ok": True})


async def dismiss_onboarding(request: web.Request) -> web.Response:
    _need(request, mutate=True)
    onboarding.mark("dismissed")
    return _json({"ok": True})


# ---------------------------------------------------------------- state and boxes

async def state(request: web.Request) -> web.Response:
    """The one document every client polls.

    Before setup anyone gets ``200`` with ``setup_done: false`` and no boxes, so the panel can show the
    wizard. After setup it needs the cookie or the bearer token; without them it is ``401`` with the same
    top-level fields, so a client can tell "sign in" from "run the setup".
    """
    done = secrets.setup_done()
    base = {"version": VERSION, "setup_done": done, "min_admin_password": secrets.MIN_ADMIN_PASSWORD,
            "max_boxes": MAX_BOXES}
    authed = has_cookie(request) or has_bearer(request)
    if not done and not authed:
        return _json({**base, "authenticated": False, "boxes": []})
    if not authed:
        return _error(401, "sign in first", **base, authenticated=False)
    cfg = config.load()
    scope = _scope(request)
    ordered = sorted((b for b in cfg.boxes.values() if scope is None or b.name in scope), key=lambda s: s.index)
    for box in ordered:  # an out-of-date sign-in check is taken again in the background, for the next poll
        logins.refresh_soon(box, lambda coro: background(request.app, coro))
    boxes = await asyncio.gather(*(_box_state(cfg, box) for box in ordered))
    used = [b["memory_mb"] for b in boxes if b["memory_mb"] is not None]
    return _json({**base, "authenticated": True, "sandbox": runtime.sandbox_enabled(),
                  "public_scheme": cfg.public_scheme, "public_host": cfg.public_host,
                  "public_port": cfg.public_port, "public_url": cfg.public_url, "people_url": cfg.people_url,
                  "password_generated": secrets.password_generated(), "onboarding": onboarding.state(),
                  "public_rdp_base": cfg.public_rdp_base, "idle_sleep_minutes": cfg.idle_sleep_minutes,
                  "locale": settings.get("locale"), "update_check": settings.get("update_check"),
                  "memory_mb": round(sum(used), 1) if used else None,
                  "memory": {**runtime.container_memory(), "pressure_percent": cfg.memory_pressure_percent},
                  # what agents asked the person to store (box_request_secret): for the panel only
                  **({"secret_requests": [r for r in vault.requests() if r.get("box") in cfg.boxes],
                      # what agents asked the person to do (box_view {ask}): for the panel only
                      "handoffs": [handoff.public(r) for r in handoff.pending() if r.get("box") in cfg.boxes],
                      "vault": vault.status()}
                     if has_cookie(request) else {}),
                  "boxes": list(boxes)})


async def agent(request: web.Request) -> web.Response:
    """How to connect an agent to the whole installation: the single server. Works with zero boxes."""
    _need(request)
    cfg = config.load()
    return _json({"agent_token": secrets.agent_token(), "mcp_url": hub_url(cfg), "server": HUB_SERVER,
                  "commands": hub_commands(cfg)})


class BoxExists(ValueError):
    pass


# The four operations below are what the panel's routes and the MCP management tools (box_create,
# box_update, box_sleep, box_wake: trumanbox/mcp/tools.py) both do.

async def new_box(item: dict) -> tuple[Config, Box]:
    """Create a box from ``{name, purpose?, autonomy?, idle_sleep_minutes?}`` and save it. Not started
    yet: see ``start_new``. ``ValueError`` when the request is not valid, ``BoxExists`` for a taken name."""
    async with _config_lock:
        cfg = config.load()
        if isinstance(item.get("name"), str) and config.slug(item["name"]) in cfg.boxes:
            raise BoxExists(f"box {config.slug(item['name'])!r} already exists")
        box = _add_box(cfg, item)
        config.save(cfg)
    secrets.box_password(box.name)
    return cfg, box


async def start_new(boxes: list[Box]) -> None:
    await _start_all(boxes)


MEMORY_KEYS = ("notes", "sites", "site_notes")  # kept in the box's memory.json, not in config.toml
CHROME_KEYS = ("chrome_profile", "chrome_sync")  # the panel's only: a change restarts the box's browser


async def change_box(name: str, changes: dict) -> tuple[Config, Box]:
    """Change ``purpose``, ``autonomy``, ``idle_sleep_minutes``, ``show_pointer``, ``pace``, ``image_quality``,
    and the box memory's ``notes``, ``sites`` and ``site_notes``. ``KeyError`` when there is no such box, ``ValueError`` for a value that
    is not valid (nothing is written then)."""
    fields = {k: v for k, v in changes.items() if k not in MEMORY_KEYS}
    remembered = {k: v for k, v in changes.items() if k in MEMORY_KEYS}
    async with _config_lock:
        cfg = config.load()
        if name not in cfg.boxes:
            raise KeyError(name)
        if remembered:  # validated before anything is written
            if "notes" in remembered:
                memory.clean_notes(remembered["notes"])
            if "sites" in remembered:
                memory.clean_sites(remembered["sites"])
            if "site_notes" in remembered:
                memory.clean_site_notes(remembered["site_notes"])
        box = config.update_box(cfg, name, **fields) if fields else cfg.boxes[name]
        if fields:
            config.save(cfg)
        if remembered:
            memory.update(box, **remembered)
    runtime.touch(box)  # a new idle limit counts from now
    return cfg, box


async def sleep_box(box: Box, force: bool = False) -> tuple[bool, str | None]:
    """Put a box to sleep. ``(went to sleep, why not)``: the reason is set when the box is in use and
    ``force`` is false; ``(False, None)`` when it was asleep or stopped already."""
    reason = in_use(box)
    if reason and not force:
        return False, reason
    if await runtime.sleep(box, "manual"):
        await box_slept(box.name)
        return True, None
    return False, None


async def wake_box(box: Box) -> None:
    await runtime.ensure_up(box)  # also wakes a sleeping box
    runtime.touch(box)


async def create_box(request: web.Request) -> web.Response:
    _need(request, mutate=True)
    body = await _body(request)
    try:
        cfg, box = await new_box(body)
    except BoxExists as exc:
        return _error(409, str(exc))
    background(request.app, _start_all([box]))
    made = {"ok": True, "name": box.name, "index": box.index, **box_secrets(cfg, box)}
    if box.name != body.get("name"):
        made["note"] = f"Stored as '{box.name}': box names are lowercase, with dashes for spaces."
    return _json(made, 201)


async def update_box(request: web.Request) -> web.Response:
    """``PATCH``: change ``purpose``, ``autonomy`` ("ask" or "full"), ``idle_sleep_minutes`` (a number;
    0 never sleeps; null goes back to the installation's default), ``show_pointer`` (true or false),
    ``pace`` ("natural" or "fast"), ``image_quality`` ("low", "normal" or "high"), ``notes`` (text), ``sites`` (list
    of domains) or ``site_notes`` ({domain: text}). Only the keys sent change.

    Panel only (agents never get these): ``chrome_profile`` (one of the box's ``chrome_profiles``) and
    ``chrome_sync`` (true or false). Changing either restarts the box's browser if it is running."""
    _need(request, mutate=True)
    body = await _body(request)
    allowed = {"purpose", "autonomy", "idle_sleep_minutes", "show_pointer", "pace", "image_quality", *MEMORY_KEYS,
               *CHROME_KEYS}
    unknown = sorted(set(body) - allowed)
    if unknown or not body:
        return _error(400, f"send any of {', '.join(sorted(allowed))}"
                           + (f"; unknown: {', '.join(unknown)}" if unknown else ""))
    before = _box(request, config.load())
    known = {p["dir"] for p in profiles.listing(before)} | {profiles.pinned(before)}
    if "chrome_profile" in body and body["chrome_profile"] not in known:
        return _error(400, f"box {before.name} has no Chrome profile {body['chrome_profile']!r}")
    cfg, box = await change_box(before.name, body)
    restarted = False
    if any(key in body and getattr(box, key) != getattr(before, key) for key in CHROME_KEYS):
        # Only the person (the panel) changes these: agents act in the profile they are given.
        log.info("%s: Chrome profile %r, sync %s (changed in the panel)", box.name, box.chrome_profile,
                 "allowed" if box.chrome_sync else "off")
        restarted = await runtime.restart_browser(box)
    return _json({"ok": True, "restarted": restarted, "box": await _box_state(cfg, box)})


async def delete_box(request: web.Request) -> web.Response:
    _need(request, mutate=True)
    async with _config_lock:
        cfg = config.load()
        box = _box(request, cfg)
        purge = request.query.get("purge", "") in ("1", "true", "yes")
        await runtime.remove(box, purge=purge)
        del cfg.boxes[box.name]
        config.save(cfg)
        secrets.forget_box(box.name)
        with contextlib.suppress(vault.VaultError, OSError):
            vault.backend().forget_box(box.name)  # a box made later with the same name starts with none
        alerts.forget(box.name)
        handoff.forget_box(box.name)
    return _json({"ok": True, "purged": purge})


async def reset_box(box: Box) -> list[str]:
    """Wipe a box and bring it back as new: same name, settings, password and ports; empty profile,
    downloads and output. Its MCP sessions end first (their windows close)."""
    mcp = _mcp()
    if mcp is not None and hasattr(mcp, "box_reset"):
        try:
            await mcp.box_reset(box.name)
        except Exception:  # noqa: BLE001 - the wipe must still happen
            log.exception("mcp.box_reset(%s) failed", box.name)
    for key in [k for k in _shots if k[0] == box.name]:
        _shots.pop(key, None)
    for key in [k for k in _session_shots if k[0] == box.name]:
        _session_shots.pop(key, None)
    kept = memory.load(box)  # the person's notes and sites say what the box is for: they survive the wipe
    await runtime.reset(box)
    memory.save(box, kept)
    memory.forget_learned(box)  # what was learned about its sign-ins went with the cookies
    return await runtime.start_asleep(box)


async def reset_route(request: web.Request) -> web.Response:
    """``POST /api/boxes/<box>/reset``: the panel's "Reset box" (cookie only: it destroys logins)."""
    _need(request, mutate=True)
    cfg = config.load()
    box = _box(request, cfg)
    actions = await reset_box(box)
    log.info("%s: reset (profile, downloads and output wiped)", box.name)
    return _json({"ok": True, "actions": ["profile, downloads and output: wiped", *actions],
                  "box": await _box_state(cfg, box)})


# ---------------------------------------------------------------- box tokens

def _token_doc(cfg: Config, made: dict) -> dict:
    """A newly made box token, with the commands that connect an agent with it."""
    return {**made, "mcp_url": hub_url(cfg), "server": HUB_SERVER,
            "commands": connect_commands(HUB_SERVER, hub_url(cfg), made["token"])}


async def list_tokens(request: web.Request) -> web.Response:
    _need(request)
    return _json({"tokens": secrets.box_tokens()})


async def create_token(request: web.Request) -> web.Response:
    """``{boxes: [name, ...], label?}`` -> ``201`` with the token, shown this once."""
    _need(request, mutate=True)
    body = await _body(request)
    boxes, label = body.get("boxes"), body.get("label", "")
    if not isinstance(boxes, list) or not boxes or not all(isinstance(b, str) for b in boxes):
        return _error(400, "boxes is a list of box names (at least one)")
    known = config.load().boxes
    missing = sorted({b for b in boxes if b not in known})
    if missing:
        return _error(400, f"no such box: {', '.join(missing)}")
    try:
        made = secrets.new_box_token(boxes, label if isinstance(label, str) else "")
    except ValueError as exc:
        return _error(400, str(exc))
    log.info("box token %s made for %s", made["id"], ", ".join(made["boxes"]))
    return _json({"ok": True, **_token_doc(config.load(), made)}, 201)


async def revoke_token(request: web.Request) -> web.Response:
    _need(request, mutate=True)
    if not secrets.revoke_box_token(request.match_info["id"]):
        return _error(404, "no such token")
    log.info("box token %s revoked", request.match_info["id"])
    return _json({"ok": True})


async def lifecycle(request: web.Request) -> web.Response:
    _need(request, bearer=True, mutate=True)
    cfg = config.load()
    box = _box(request, cfg, _scope(request))
    action = request.match_info["action"]
    actions: list[str] = []
    if action == "start":
        await wake_box(box)
    elif action == "stop":
        await runtime.stop(box)
    elif action == "sleep":
        slept, reason = await sleep_box(box, force=request.query.get("force", "") in ("1", "true", "yes"))
        if reason:
            return _error(409, f"box {box.name} is in use ({reason}); add ?force=1 to put it to sleep anyway")
        if slept:
            actions = ["browser: stopped, the box is asleep (it wakes on the next use)"]
    else:
        actions = await runtime.revive(box)
    status = await runtime.status(box)
    return _json({"ok": True, "actions": actions,
                  "status": {**status, "asleep": runtime.asleep(box) and not status["browser"]}})


async def screenshot(request: web.Request) -> web.Response:
    _need(request, bearer=True)
    box = _box(request, config.load(), _scope(request))
    try:
        width = int(request.query.get("w", "0") or 0)
    except ValueError:
        return _error(400, "w is a number of pixels")
    width = max(0, min(width, 8192))
    if not has_cookie(request):  # a token (an agent): the same rule as MCP screen_capture
        from .mcp import tools as mcp_tools
        open_now = await mcp_tools.credential_pages_open(box.cdp_port)
        if open_now:
            return _error(409, mcp_tools.credentials_open_message(box.name, open_now[0]),
                          code="credentials_page_open")
    cached = _shots.get((box.name, width))
    if cached and time.monotonic() - cached[0] < 1.0:  # several panels polling the same thumbnail
        png = cached[1]
    else:
        try:
            png = await runtime.screenshot(box, width or None)
        except runtime.BoxError as exc:
            return _error(409, str(exc))
        if len(_shots) > 32:
            _shots.clear()
        _shots[(box.name, width)] = (time.monotonic(), png)
    return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "no-store"})


_session_shots: dict[tuple[str, str, int], tuple[float, bytes]] = {}
SESSION_SHOT_TTL = 2.0  # seconds: several panels asking for the same session's thumbnail share one capture


async def session_screenshot(request: web.Request) -> web.Response:
    """A JPEG of the tab an MCP session worked in last, captured from Chromium and not from the screen: it
    works while another window (or a person) has the box's screen, and it raises nothing. The person only
    (panel cookie): it is how the panel shows every agent of a box, not only the one on top."""
    _need(request)
    box = _box(request, config.load())
    sid = request.match_info["sid"]
    try:
        width = int(request.query.get("w", "0") or 0)
    except ValueError:
        return _error(400, "w is a number of pixels")
    width = max(120, min(width or 480, 1600))
    key = (box.name, sid, width)
    cached = _session_shots.get(key)
    if cached and time.monotonic() - cached[0] < SESSION_SHOT_TTL:
        return web.Response(body=cached[1], content_type="image/jpeg", headers={"Cache-Control": "no-store"})
    mcp = _mcp()
    tab = mcp.session_tab(box.name, sid) if mcp is not None and hasattr(mcp, "session_tab") else None
    if not tab:
        return _error(404, f"session {sid} has no window in box {box.name}", code="no_window")
    from .mcp import windows
    try:
        jpeg, _ = await windows.capture(box.cdp_port, tab, edge=width, jpeg=70)
    except windows.BoxError as exc:
        return _error(409, exc.message, code=exc.code)
    if len(_session_shots) > 64:
        _session_shots.clear()
    _session_shots[key] = (time.monotonic(), jpeg)
    return web.Response(body=jpeg, content_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def box_secrets_route(request: web.Request) -> web.Response:
    _need(request)
    cfg = config.load()
    return _json(box_secrets(cfg, _box(request, cfg)))


# ---------------------------------------------------------------- box secrets (the vault)
#
# Only the person, signed in to the panel (cookie), lists and writes them. The agent token is refused even
# for the list: agents have box_info and box_secrets. No route ever answers with a value. Agents ask for a
# secret they need with box_request_secret: it lists here as a request, and storing it answers it.

async def list_vault(request: web.Request) -> web.Response:
    _need(request)
    box = _box(request, config.load())
    try:
        return _json({"box": box.name, "backend": vault.backend().name, "secrets": vault.backend().list(box.name),
                      "requests": vault.requests(box.name), "vault": vault.status()})
    except vault.VaultError as exc:
        return _error(500, str(exc))


async def put_vault(request: web.Request) -> web.Response:
    """``PUT /api/boxes/<box>/vault/<name>`` ``{value, sites?: [origin, ...]}``: store or replace a secret."""
    _need(request, mutate=True)
    box = _box(request, config.load())
    body = await _body(request)
    unknown = sorted(set(body) - {"value", "sites", "any_site"})
    if unknown:  # links (a command TrumanBox runs) are made only from the container's shell: trumanbox secret link
        return _error(400, f"send value and sites (or any_site); unknown: {', '.join(unknown)}"
                           + (". Linked secrets are made with `trumanbox secret link`" if "from" in unknown else ""))
    value, sites, any_site = body.get("value"), body.get("sites", []), body.get("any_site", False)
    if not isinstance(value, str):
        return _error(400, "value is the secret, as a text")
    if not isinstance(any_site, bool):
        return _error(400, "any_site is true or false")
    if isinstance(sites, str):
        sites = [x for x in sites.replace(",", " ").split() if x]
    if not isinstance(sites, list) or not all(isinstance(x, str) for x in sites):
        return _error(400, "sites is a list of origins, such as [\"https://app.example.com\"]")
    try:
        saved = vault.backend().put(box.name, request.match_info["name"], value, sites, any_site=any_site)
    except vault.VaultLocked as exc:
        return _error(423, str(exc), locked=True)
    except vault.VaultError as exc:
        return _error(400, str(exc))
    log.info("%s: secret %s stored (sites: %s)", box.name, saved["name"],
             ", ".join(saved["sites"]) or ("any https site" if saved["any_site"] else "none"))
    return _json({"ok": True, "box": box.name, "secret": saved})


async def delete_vault(request: web.Request) -> web.Response:
    _need(request, mutate=True)
    box = _box(request, config.load())
    try:
        gone = vault.backend().remove(box.name, request.match_info["name"])
    except vault.VaultError as exc:
        return _error(500, str(exc))
    if not gone:
        return _error(404, "no such secret")
    log.info("%s: secret %s removed", box.name, request.match_info["name"])
    return _json({"ok": True})


# The optional vault passphrase (vault.py, "optional passphrase"). It is not the panel's admin password: the
# person signs in to the panel and then unlocks the secrets with their own passphrase. A wrong passphrase is
# 403, never 401 (the panel reads 401 as "signed out").

async def vault_status(request: web.Request) -> web.Response:
    _need(request)
    return _json(vault.status())


async def vault_unlock(request: web.Request) -> web.Response:
    """``POST /api/vault/unlock`` ``{passphrase, auto_lock_minutes?}``."""
    _need(request, mutate=True)
    now = time.time()
    _unlock_failures[:] = [t for t in _unlock_failures if now - t < 300]
    if len(_unlock_failures) >= 10:
        return _error(429, "too many wrong passphrases; wait a few minutes")
    body = await _body(request)
    passphrase, minutes = body.get("passphrase"), body.get("auto_lock_minutes")
    if not isinstance(passphrase, str) or not passphrase:
        return _error(400, "send the passphrase")
    try:
        await asyncio.get_running_loop().run_in_executor(None, vault.unlock, passphrase)
    except vault.VaultError as exc:
        if str(exc) == "wrong passphrase":
            _unlock_failures.append(now)
            await asyncio.sleep(0.5)
            return _error(403, "wrong passphrase")
        return _error(409, str(exc))
    if minutes is not None:
        try:
            vault.set_auto_lock(minutes)
        except vault.VaultError as exc:
            return _error(400, str(exc), **vault.status())
    log.info("box secrets unlocked")
    return _json({"ok": True, **vault.status()})


async def vault_lock(request: web.Request) -> web.Response:
    _need(request, mutate=True)
    vault.lock()
    log.info("box secrets locked")
    return _json({"ok": True, **vault.status()})


# Session keys for linked secrets (vault.set_link_env): `trumanbox secret env set BW_SESSION --run "bw unlock --raw"`
# hands the daemon the key of the person's own password manager, kept in memory only. Panel session only; no
# route answers with a value, only names.

async def put_link_env(request: web.Request) -> web.Response:
    """``PUT /api/vault/env/<NAME>`` ``{value}``."""
    _need(request, mutate=True)
    value = (await _body(request)).get("value")
    try:
        vault.set_link_env(request.match_info["name"], value)
    except vault.VaultError as exc:
        return _error(400, str(exc))
    log.info("session key %s held in memory for linked secrets", request.match_info["name"])
    return _json({"ok": True, "link_env": vault.link_env_names()})


async def delete_link_env(request: web.Request) -> web.Response:
    """``DELETE /api/vault/env/<NAME>``, or ``DELETE /api/vault/env`` for all of them."""
    _need(request, mutate=True)
    gone = vault.clear_link_env(request.match_info.get("name"))
    if gone:
        log.info("session key(s) %s forgotten", ", ".join(gone))
    return _json({"ok": True, "removed": gone, "link_env": vault.link_env_names()})


async def check_link(request: web.Request) -> web.Response:
    """``POST /api/boxes/<box>/vault/<name>/check``: run a linked secret's command here, in the daemon (which holds
    the session keys), and say whether it gave a value. Never the value."""
    _need(request, mutate=True)
    box = _box(request, config.load())
    try:
        await asyncio.get_running_loop().run_in_executor(None, vault.backend().reveal, box.name,
                                                         request.match_info["name"])
    except vault.VaultUnavailable as exc:
        return _error(424, str(exc), locked=exc.locked)
    except vault.VaultLocked as exc:
        return _error(423, str(exc), locked=True)
    except vault.VaultError as exc:
        return _error(404, str(exc))
    return _json({"ok": True})


async def vault_settings(request: web.Request) -> web.Response:
    """``PATCH /api/vault`` ``{auto_lock_minutes}``: 0 never locks on its own."""
    _need(request, mutate=True)
    body = await _body(request)
    try:
        return _json({"ok": True, **vault.set_auto_lock(body.get("auto_lock_minutes"))})
    except vault.VaultError as exc:
        return _error(400, str(exc))


async def box_events(request: web.Request) -> web.Response:
    """``GET /api/boxes/<box>/events?limit=50``: the box's sensitive actions, newest first (panel only)."""
    _need(request)
    box = _box(request, config.load())
    try:
        limit = max(1, min(alerts.KEEP, int(request.query.get("limit", "50"))))
    except ValueError:
        return _error(400, "limit is a number")
    return _json({"box": box.name, "events": alerts.recent(box.name, limit)})


# ---------------------------------------------------------------- settings.json (trumanbox/settings.py)
#
# The person's, through the panel session only: an agent token gets 401 on every route here, and agents
# read what concerns them in box_info.

def _settings_doc() -> dict:
    loaded = settings.load()
    cfg = config.load()
    return {"path": str(settings.path()), "exists": loaded.exists, "text": loaded.text,
            "problems": loaded.problems, "spec": settings.spec_doc(), "schema_url": settings.SCHEMA_URL,
            "effective": settings.effective(),
            "boxes": {name: settings.effective(name) for name in sorted(cfg.boxes)}}


async def get_settings(request: web.Request) -> web.Response:
    _need(request)
    return _json(_settings_doc())


async def put_settings(request: web.Request) -> web.Response:
    """``PUT /api/settings``: ``{"text": "<the whole file>"}``, or ``{"set": {key: value}, "unset": [key],
    "box": name?}`` for single keys. Nothing is written when anything has an error (``400`` with
    ``problems``); unknown keys are warnings and are kept."""
    _need(request, mutate=True)
    body = await _body(request)
    try:
        if "text" in body:
            if not isinstance(body["text"], str) or len(body["text"]) > 256 * 1024:
                return _error(400, "text is the whole file, as a text (at most 256 KB)")
            settings.write_text(body["text"])
        else:
            box = body.get("box")
            if box is not None and (not isinstance(box, str) or box not in config.load().boxes):
                return _error(400, "box is the name of a box")
            changes = body.get("set") or {}
            gone = body.get("unset") or []
            if not isinstance(changes, dict) or not isinstance(gone, list) or not (changes or gone):
                return _error(400, "send text, or set (an object) and/or unset (a list of keys)")
            for key in changes:  # every value and key is checked before anything is written
                spec = settings.BY_KEY.get(key)
                if spec is None:
                    raise settings.Invalid(f"unknown setting {key}")
                if box is not None and not spec.per_box:
                    raise settings.Invalid(f"{key} cannot be set per box")
                settings.check(spec, changes[key])
            for key in gone:
                if str(key) not in settings.BY_KEY:
                    raise settings.Invalid(f"unknown setting {key}")
            for key, value in changes.items():
                settings.set_value(key, value, box)
            for key in gone:
                settings.unset_value(str(key), box)
    except settings.Invalid as exc:
        return _error(400, str(exc), problems=settings.check_document(body["text"]).problems
                      if isinstance(body.get("text"), str) else [])
    log.info("settings.json changed from the panel")
    return _json({"ok": True, **_settings_doc()})


async def update_seen(request: web.Request) -> web.Response:
    """``PUT /api/update-seen`` ``{"version": "0.3.1", "url": "https://github.com/..."}``: the latest release the
    panel's browser learned from GitHub, kept so agents hear about it too (``updates``). The panel's only: an
    agent token must not be able to make agents announce a version."""
    _need(request, mutate=True)
    body = await _body(request)
    version, url = body.get("version"), body.get("url")
    if not updates.valid(version, url):
        return _error(400, f"version is like 0.3.1 and url starts with {updates.URL_PREFIX}")
    if not settings.get("update_check"):
        return _json({"ok": True, "stored": False})  # update_check is off: nothing is kept or told
    updates.save(version, url)
    return _json({"ok": True, "stored": True})


async def validate_settings(request: web.Request) -> web.Response:
    """``POST /api/settings/validate`` ``{"text"}``: the problems of a file, without writing it."""
    _need(request, mutate=True)
    body = await _body(request)
    if not isinstance(body.get("text"), str):
        return _error(400, "text is the whole file, as a text")
    problems = settings.check_document(body["text"]).problems
    return _json({"ok": not any(p["level"] == "error" for p in problems), "problems": problems})


# ---------------------------------------------------------------- activity log (trumanbox/activity.py)

def _activity_filters(request: web.Request) -> dict:
    q = request.query
    box = q.get("box") or None
    if box is not None and not config.NAME_RE.match(box):
        raise ValueError("box is a box name")
    return {"box": box, "agent": (q.get("agent") or "")[:120] or None, "tool": (q.get("tool") or "")[:64] or None,
            "errors": q.get("errors") in ("1", "true", "yes"), "since": activity.parse_since(q.get("since"))}


async def get_activity(request: web.Request) -> web.Response:
    """``GET /api/activity?box=&agent=&tool=&errors=1&since=10m&limit=200``: newest first."""
    _need(request)
    try:
        limit = max(1, min(2000, int(request.query.get("limit", "200"))))
    except ValueError:
        return _error(400, "limit is a number")
    found = await asyncio.get_running_loop().run_in_executor(
        None, lambda: activity.query(limit=limit, **_activity_filters(request)))
    return _json({**found, **activity.status()})


async def download_activity(request: web.Request) -> web.StreamResponse:
    """``GET /api/activity.jsonl`` (same filters): the matching lines, oldest first, as a file."""
    _need(request)
    filters = _activity_filters(request)
    response = web.StreamResponse(headers={
        "Content-Type": "application/x-ndjson; charset=utf-8",
        "Content-Disposition": f'attachment; filename="trumanbox-activity{"-" + filters["box"] if filters["box"] else ""}.jsonl"',
        "Cache-Control": "no-store"})
    await response.prepare(request)
    batch: list[str] = []
    for line in activity.default().lines(newest_first=False):
        if activity.matches(line, **filters):
            batch.append(json.dumps(line, ensure_ascii=False, separators=(",", ":")))
            if len(batch) >= 500:
                await response.write(("\n".join(batch) + "\n").encode())
                batch = []
    if batch:
        await response.write(("\n".join(batch) + "\n").encode())
    await response.write_eof()
    return response


async def clear_activity(request: web.Request) -> web.Response:
    """``DELETE /api/activity?box=``: every line, or one box's."""
    _need(request, mutate=True)
    box = request.query.get("box") or None
    if box is not None and not config.NAME_RE.match(box):
        return _error(400, "box is a box name")
    removed = activity.default().clear(box)
    log.info("activity log cleared%s (%d lines)", f" for box {box}" if box else "", removed)
    return _json({"ok": True, "removed": removed})


async def dismiss_secret_request(request: web.Request) -> web.Response:
    """``DELETE /api/boxes/<box>/secret-requests/<name>``: the person turns down an agent's request."""
    _need(request, mutate=True)
    box = _box(request, config.load())
    try:
        gone = vault.drop_request(box.name, request.match_info["name"])
    except OSError as exc:
        return _error(500, str(exc))
    if not gone:
        return _error(404, "no such request")
    log.info("%s: request for secret %s dismissed", box.name, request.match_info["name"])
    return _json({"ok": True})


# ---------------------------------------------------------------- viewer

class _WsReader:
    """Exact-length reads over a websocket (messages do not respect protocol boundaries)."""

    def __init__(self, ws: web.WebSocketResponse):
        self.ws, self.buffer = ws, b""

    async def read(self, n: int) -> bytes:
        while len(self.buffer) < n:
            msg = await self.ws.receive(timeout=20)
            if msg.type != WSMsgType.BINARY:
                raise ConnectionError("viewer went away during the handshake")
            self.buffer += msg.data
        data, self.buffer = self.buffer[:n], self.buffer[n:]
        return data


def _browser(request: web.Request) -> str:
    """The client's browser in a few words, for the log (never trusted for anything)."""
    return " ".join(request.headers.get("User-Agent", "?").split())[:160]


async def viewer_stuck(request: web.Request) -> web.Response:
    """``POST /api/boxes/<box>/viewer/stuck`` ``{stage, attempt}``: a viewer page says it could not connect and
    where it stopped (``state``, ``novnc`` or ``screen``). Only logged: it is how a hang that happened in
    somebody's phone can be read afterwards."""
    _need(request, mutate=True)
    box = _box(request, config.load())
    body = await _body(request)
    stage = body.get("stage") if body.get("stage") in ("state", "novnc", "screen") else "?"
    attempt = body.get("attempt") if isinstance(body.get("attempt"), int) else 0
    log.warning("%s: a viewer could not connect (stopped at: %s, attempt %s) [%s]", box.name, stage, attempt,
                _browser(request))
    return _json({"ok": True})


async def vnc_websocket(request: web.Request) -> web.StreamResponse:
    try:
        _need(request, mutate=True)
    except web.HTTPException as exc:
        log.warning("viewer of %s refused (%s; origin %s, host %s) [%s]", request.match_info.get("box"),
                    exc.status, request.headers.get("Origin"), request.headers.get("Host"), _browser(request))
        raise
    cfg = config.load()
    box = _box(request, cfg)
    opened = time.monotonic()
    try:
        # a person opening the viewer counts as using the box: it wakes it
        await asyncio.wait_for(runtime.ensure_up(box), VIEWER_UP_TIMEOUT_S)
        runtime.touch(box, person=True)
        reader, writer = await runtime.vnc_connect(box)
    except (OSError, ConnectionError, asyncio.TimeoutError) as exc:
        log.warning("%s: a viewer could not reach the screen: %s [%s]", box.name, exc or type(exc).__name__,
                    _browser(request))
        return _error(502, f"could not reach the screen of box {box.name}: {exc}")

    protocols = ("binary",) if "binary" in request.headers.get("Sec-WebSocket-Protocol", "") else ()
    ws = web.WebSocketResponse(protocols=protocols, heartbeat=30, max_msg_size=8 * 1024 * 1024)
    await ws.prepare(request)
    request.app[VIEWERS].add(ws)
    ws_box[ws] = box.name
    onboarding.mark("viewer")

    async def viewer_focus(minutes: float) -> None:
        """The screen is the person's while they are in the viewer; it goes back when the last one leaves."""
        await person_focus(box.name, "viewer", minutes)

    await viewer_focus(cfg.focus_minutes)
    renewed = time.monotonic()
    log.info("%s: a person opened the viewer [%s]", box.name, _browser(request))

    async def screen_to_viewer():
        while True:
            data = await reader.read(65536)
            if not data:
                break
            await ws.send_bytes(data)

    pump = None
    try:
        # Towards the browser TrumanBox plays a VNC server that asks for no password.
        await ws.send_bytes(b"RFB 003.008\n")
        incoming = _WsReader(ws)
        await incoming.read(12)
        await ws.send_bytes(b"\x01\x01")
        await incoming.read(1)
        await ws.send_bytes(b"\0\0\0\0")
        if incoming.buffer:
            writer.write(incoming.buffer)
        pump = asyncio.create_task(screen_to_viewer())
        async for msg in ws:
            if msg.type != WSMsgType.BINARY:
                break
            writer.write(msg.data)
            await writer.drain()
            # Keys (4) and pointer events (5) mean the person is still there: keep the screen theirs.
            if msg.data[:1] in (b"\x04", b"\x05") and time.monotonic() - renewed > 30:
                renewed = time.monotonic()
                runtime.touch(box, person=True)
                await viewer_focus(cfg.focus_minutes)
    except (ConnectionError, asyncio.TimeoutError, OSError):
        pass
    finally:
        if pump:
            pump.cancel()
        writer.close()
        ws_box.pop(ws, None)
        if box.name not in ws_box.values():
            await viewer_focus(0)  # if somebody is still there over RDP, the idle loop takes it again
        await ws.close()
        log.info("%s: a viewer closed after %d s", box.name, time.monotonic() - opened)
    return ws


_FALLBACK_VIEWER = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TrumanBox viewer</title>
<style>
html,body{margin:0;height:100%;background:#101418;color:#c9d1d9;font:14px system-ui,sans-serif}
#bar{height:28px;line-height:28px;padding:0 12px;background:#1c2128}#screen{position:absolute;inset:28px 0 0 0}
</style></head><body>
<div id="bar"><b id="name"></b> &middot; <span id="state">connecting</span></div><div id="screen"></div>
<script type="module">
import RFB from "/novnc/core/rfb.js";
const box = location.pathname.split("/").filter(Boolean).pop();
const state = document.getElementById("state");
document.getElementById("name").textContent = box;
function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const rfb = new RFB(document.getElementById("screen"), `${scheme}://${location.host}/api/boxes/${box}/vnc`);
  rfb.scaleViewport = true;
  rfb.background = "#101418";
  rfb.addEventListener("connect", () => { state.textContent = "connected"; rfb.focus(); });
  rfb.addEventListener("disconnect", () => { state.textContent = "disconnected, retrying"; setTimeout(connect, 2000); });
}
connect();
</script></body></html>
"""

_FALLBACK_INDEX = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>TrumanBox</title></head>
<body style="font:16px system-ui,sans-serif;margin:3em">
<h1>TrumanBox</h1><p>The daemon is running, but the web panel files are not installed in this build.</p>
<p>The API is at <code>/api/state</code>.</p></body></html>
"""


async def viewer_page(request: web.Request) -> web.StreamResponse:
    cfg = config.load()
    name = request.match_info["box"]
    if not has_cookie(request):
        raise web.HTTPFound(f"/?next=/viewer/{name}" if config.NAME_RE.match(name) else "/")
    _box(request, cfg)
    page = WEB_DIR / "viewer.html"
    if page.is_file():
        return web.FileResponse(page, headers={"Cache-Control": "no-cache"})
    return web.Response(text=_FALLBACK_VIEWER, content_type="text/html")


# ---------------------------------------------------------------- handoffs: an agent asks the person
#
# box_view {ask} records a request (trumanbox.handoff) and gives the agent a link to /h/<id>. Only the person,
# signed in to the panel (cookie), reads and answers it: an agent token gets 401 here, so an agent cannot
# approve its own request. A code is typed into the box and never stored or answered back.

def _handoff(request: web.Request) -> tuple[dict, Box]:
    item = handoff.get(request.match_info["id"])
    cfg = config.load()
    box = cfg.boxes.get(item.get("box", "")) if item else None
    if item is None or box is None:
        raise web.HTTPNotFound(text=json.dumps({"error": "this request does not exist or its box is gone"}),
                               content_type="application/json")
    return item, box


async def handoff_page(request: web.Request) -> web.StreamResponse:
    hid = request.match_info["id"]
    if not has_cookie(request):
        raise web.HTTPFound(f"/?next=/h/{hid}")
    page = WEB_DIR / "handoff.html"
    if not page.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(page, headers={"Cache-Control": "no-cache"})


async def get_handoff(request: web.Request) -> web.Response:
    _need(request)
    item, box = _handoff(request)
    return _json({**handoff.public(item), "who": item.get("who", ""), "purpose": box.purpose,
                  "viewer": f"/viewer/{box.name}"})


async def list_handoffs(request: web.Request) -> web.Response:
    _need(request)
    cfg = config.load()
    return _json({"handoffs": [handoff.public(r) for r in handoff.pending() if r.get("box") in cfg.boxes]})


async def answer_handoff(request: web.Request) -> web.Response:
    """``POST /api/handoff/<id>`` ``{action: approve|deny|done, note?}``."""
    _need(request, mutate=True)
    item, _box_ = _handoff(request)
    body = await _body(request)
    status = {"approve": "approved", "deny": "denied", "done": "done"}.get(body.get("action"))
    if status is None:
        return _error(400, "action is approve, deny or done")
    note = body.get("note", "")
    if not isinstance(note, str):
        return _error(400, "note is a short text")
    try:
        item = handoff.answer(item["id"], status, note)
    except ValueError as exc:
        return _error(409, str(exc))
    log.info("%s: handoff %s answered: %s", item["box"], item["id"], item["status"])
    return _json({"ok": True, **handoff.public(item)})


async def handoff_code(request: web.Request) -> web.Response:
    """``POST /api/handoff/<id>/code`` ``{code, enter?}``: type a one-time code into the box's focused field.
    The code is never stored or sent back; tool results show ``[code]`` instead of it for a few minutes."""
    _need(request, mutate=True)
    item, box = _handoff(request)
    if item.get("kind") != "code":
        return _error(400, "this request does not ask for a code")
    if item.get("status") != "pending":
        return _error(409, f"this request is already {item.get('status')}")
    body = await _body(request)
    try:
        code = handoff.clean_code(body.get("code"))
    except ValueError as exc:
        return _error(400, str(exc))
    handoff.remember_code(box.name, code)  # before typing: a result read while it types is scrubbed already
    await runtime.screen_type(box, code)
    if body.get("enter") is True:
        await runtime.screen_key(box, "Return")
    item = handoff.answer(item["id"], "done", body.get("note") if isinstance(body.get("note"), str) else "")
    log.info("%s: handoff %s: a code was typed", box.name, item["id"])
    return _json({"ok": True, **handoff.public(item)})


# ---------------------------------------------------------------- static files

def _static(base: Path, relative: str) -> web.StreamResponse | None:
    try:
        root = base.resolve()
        target = (root / relative).resolve()
    except (OSError, ValueError):
        return None
    if root not in target.parents or not target.is_file():
        return None
    cache = "public, max-age=86400" if base != WEB_DIR else "no-cache"
    return web.FileResponse(target, headers={"Cache-Control": cache})


async def novnc_file(request: web.Request) -> web.StreamResponse:
    found = _static(novnc_dir(), request.match_info["path"])
    if found is None:
        raise web.HTTPNotFound()
    return found


async def web_file(request: web.Request) -> web.StreamResponse:
    relative = request.match_info["path"] or "index.html"
    found = _static(WEB_DIR, relative)
    if found is not None:
        return found
    if relative == "index.html":
        return web.Response(text=_FALLBACK_INDEX, content_type="text/html")
    raise web.HTTPNotFound()


# ---------------------------------------------------------------- wiring

def setup(app: web.Application) -> None:
    """Add ``/api/*``, ``/viewer/<box>`` and ``/novnc/*``. Call ``setup_static`` after every other part."""
    app[TASKS] = set()
    app[VIEWERS] = weakref.WeakSet()
    box = r"{box:[a-z][a-z0-9-]{0,23}}"
    app.add_routes([
        web.get("/api/health", health),
        web.post("/api/setup", setup_first_run),
        web.post("/api/login", login),
        web.post("/api/logout", logout),
        web.post("/api/password", change_password),
        web.post("/api/password/keep", keep_password),
        web.post("/api/onboarding/dismiss", dismiss_onboarding),
        web.get("/api/state", state),
        web.get("/api/agent", agent),
        web.post("/api/boxes", create_box),
        web.delete(f"/api/boxes/{box}", delete_box),
        web.patch(f"/api/boxes/{box}", update_box),
        web.post(f"/api/boxes/{box}/{{action:start|stop|revive|sleep}}", lifecycle),
        web.post(f"/api/boxes/{box}/reset", reset_route),
        web.get("/api/tokens", list_tokens),
        web.post("/api/tokens", create_token),
        web.delete("/api/tokens/{id:[0-9a-f]{8}}", revoke_token),
        web.get(f"/api/boxes/{box}/screenshot.png", screenshot),
        web.get(f"/api/boxes/{box}/sessions/{{sid:[0-9a-f]{{8}}}}/screenshot.jpg", session_screenshot),
        web.get(f"/api/boxes/{box}/secrets", box_secrets_route),
        web.get(f"/api/boxes/{box}/vault", list_vault),
        web.get(f"/api/boxes/{box}/events", box_events),
        web.get("/api/vault", vault_status),
        web.patch("/api/vault", vault_settings),
        web.post("/api/vault/unlock", vault_unlock),
        web.post("/api/vault/lock", vault_lock),
        web.put("/api/vault/env/{name:[A-Z][A-Za-z0-9_]{0,63}}", put_link_env),
        web.delete("/api/vault/env/{name:[A-Z][A-Za-z0-9_]{0,63}}", delete_link_env),
        web.delete("/api/vault/env", delete_link_env),
        web.post(f"/api/boxes/{box}/vault/{{name:[a-z0-9][a-z0-9_.-]{{0,39}}}}/check", check_link),
        web.put(f"/api/boxes/{box}/vault/{{name:[a-z0-9][a-z0-9_.-]{{0,39}}}}", put_vault),
        web.delete(f"/api/boxes/{box}/vault/{{name:[a-z0-9][a-z0-9_.-]{{0,39}}}}", delete_vault),
        web.delete(f"/api/boxes/{box}/secret-requests/{{name:[a-z0-9][a-z0-9_.-]{{0,39}}}}", dismiss_secret_request),
        web.get("/api/settings", get_settings),
        web.put("/api/settings", put_settings),
        web.post("/api/settings/validate", validate_settings),
        web.put("/api/update-seen", update_seen),
        web.get("/api/activity", get_activity),
        web.get("/api/activity.jsonl", download_activity),
        web.delete("/api/activity", clear_activity),
        web.get(f"/api/boxes/{box}/vnc", vnc_websocket),
        web.post(f"/api/boxes/{box}/viewer/stuck", viewer_stuck),
        web.get(f"/viewer/{box}", viewer_page),
        web.get("/api/handoff", list_handoffs),
        web.get("/api/handoff/{id:[a-z2-9]{10}}", get_handoff),
        web.post("/api/handoff/{id:[a-z2-9]{10}}", answer_handoff),
        web.post("/api/handoff/{id:[a-z2-9]{10}}/code", handoff_code),
        web.get("/h/{id:[a-z2-9]{10}}", handoff_page),
        web.get("/novnc/{path:.+}", novnc_file),
    ])


def setup_static(app: web.Application) -> None:
    """The panel's files at ``/``. Registered last because it matches every other GET."""
    app.router.add_get("/{path:.*}", web_file)
