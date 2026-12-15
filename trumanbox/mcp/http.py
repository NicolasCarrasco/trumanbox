"""MCP Streamable HTTP endpoints: ``/mcp`` (every box, and the tools to manage them) and
``/mcp/<box>`` (one box). Both speak the same protocol through the same code; what differs is in the
two small ``_Hub`` and ``_OneBox`` classes below.

Two protocol eras are served on the same URL (see docs/MCP.md):

- **Session era** (2025-03-26 to 2025-11-25): ``initialize`` mints an ``Mcp-Session-Id``; every later
  request carries it; ``DELETE`` ends the session. This is the default, because a TrumanBox session
  owns browser windows and that needs an identity.
- **Stateless era** (2026-07-28): no ``initialize``, every request carries its metadata in ``_meta``.
  Served only when the client names its session itself with a ``Trumanbox-Session`` header. Without
  it the request is refused the way a session-era server would, so clients that speak both eras
  (they probe with ``server/discover``) fall back to ``initialize`` and get a real session.

Auth is an agent token as ``Authorization: Bearer``: the installation's token reaches every box, a
box token (``trumanbox token add``) only its boxes, and the other boxes do not exist for it. A session
is served only to the token that opened it. ``Origin`` is validated when present.
"""
from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
import os
import re
from typing import Any
from urllib.parse import urlsplit

from aiohttp import web

from .. import activity, config, onboarding
from ..secrets import GLOBAL, Grant
from . import lean, scrub, tally, tools
from .session import Gateway, HubSession, Session
from .windows import BoxError

log = logging.getLogger("trumanbox.mcp")

SESSION_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
STATELESS_VERSIONS = ("2026-07-28",)
SERVER_NAME = "trumanbox"
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CLIENT = "io.modelcontextprotocol/clientInfo"
META_SERVER = "io.modelcontextprotocol/serverInfo"
HANDLE_HEADER = "Trumanbox-Session"
HANDLE_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,64}$")
KEEPALIVE_S = 15

# JSON-RPC error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
SESSION_REQUIRED, SESSION_NOT_FOUND = -32000, -32001
HEADER_MISMATCH, UNSUPPORTED_VERSION = -32020, -32022

GATEWAY: web.AppKey[Gateway] = web.AppKey("trumanbox_mcp_gateway", Gateway)


def server_version() -> str:
    import trumanbox
    return trumanbox.__version__


def _rpc_error(id_: Any, code: int, message: str, status: int = 200, data: dict | None = None,
               headers: dict | None = None) -> web.Response:
    err: dict = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return web.json_response({"jsonrpc": "2.0", "id": id_, "error": err}, status=status, headers=headers)


def _rpc_result(id_: Any, result: dict, headers: dict | None = None) -> web.Response:
    return web.json_response({"jsonrpc": "2.0", "id": id_, "result": result}, headers=headers)


# ---------------------------------------------------------------------- gatekeeping

def origin_allowed(origin: str, cfg: config.Config) -> bool:
    """Only pages served from this machine (or the configured public host) may call the endpoint.

    The ``Host`` header is deliberately not trusted: under DNS rebinding it is the attacker's name.
    """
    extra = {o.strip().rstrip("/").lower() for o in os.environ.get("TRUMANBOX_ALLOWED_ORIGINS", "").split(",") if o.strip()}
    if origin.rstrip("/").lower() in extra:
        return True
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    return parts.hostname.lower() in {"localhost", config.FRIENDLY_HOST, "127.0.0.1", "::1", cfg.public_host.lower()}


async def _authorized(gateway: Gateway, request: web.Request) -> Grant | None:
    """What the bearer token reaches (``secrets.grant``), or None when there is no valid token."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    check = getattr(gateway.secrets, "grant", None)
    if check is None:  # a stand-in that only knows the one token
        result = gateway.secrets.check_agent_token(token.strip())
        if inspect.isawaitable(result):
            result = await result
        return GLOBAL if result else None
    result = check(token.strip())
    if inspect.isawaitable(result):
        result = await result
    return result


def _identity(grant: Grant, identity: tuple) -> tuple:
    """(clientInfo name, remote address), plus the token id for a box token: a client coming back
    only ends the sessions it left behind with the same token."""
    return identity if grant.boxes is None else (*identity, grant.id)


def _handle_key(grant: Grant, handle: str) -> str:
    """Stateless sessions are found by the name the client gives them; two tokens never share one."""
    return handle if grant.boxes is None else f"{grant.id}/{handle}"


def _client_label(info: Any) -> str:
    if not isinstance(info, dict):
        return "unknown client"
    label = " ".join(str(info[k]) for k in ("name", "version") if info.get(k))
    return label[:80] or "unknown client"


def _decode_header_value(value: str) -> str:
    if value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[9:-2]).decode()
        except ValueError:
            pass
    return value


# ---------------------------------------------------------------------- what an endpoint serves

TOOL_GROUPS = ("browser", "screen")  # the prefixes ``?tools=`` can pick; box_* and boxes_list always come


def tool_groups(value: str | None) -> frozenset | None:
    """``?tools=browser`` or ``?tools=screen,browser`` on an endpoint's URL: the per-box tool groups this
    client is offered, to spend less context on tools it will not use. ``None`` (no parameter) means all.
    Raises ``ValueError`` for a group that does not exist."""
    if value is None:
        return None
    groups = frozenset(g.strip().lower() for g in value.split(",") if g.strip())
    unknown = groups - set(TOOL_GROUPS)
    if unknown or not groups:
        raise ValueError(f"tools= takes {', '.join(TOOL_GROUPS)} (comma-separated); got '{value}'")
    return groups


def groups_note(groups: frozenset | None) -> str:
    """A line added to the instructions of a trimmed connection, which still mention every tool."""
    if groups is None:
        return ""
    left = [g for g in TOOL_GROUPS if g not in groups]
    return (f"\n\nThis connection offers only the {', '.join(g + '_*' for g in sorted(groups))} tools: "
            f"{', '.join(g + '_*' for g in left)} are not available here, so skip any advice that needs them.")


def offered(name: str, groups: frozenset | None) -> bool:
    """Whether a tool is on the list for a client that asked for ``groups``."""
    if groups is None:
        return True
    prefix = name.split("_", 1)[0]
    return prefix not in TOOL_GROUPS or prefix in groups

class _OneBox:
    """``/mcp/<box>``: the tools of one box. A session is a ``Session``."""

    list_changed = False

    def __init__(self, gateway: Gateway, box: config.Box, grant: Grant = GLOBAL, groups: frozenset | None = None):
        self.gateway, self.box, self.grant, self.groups = gateway, box, grant, groups
        self.title = f"trumanbox box {box.name}"

    def instructions(self) -> str:
        return self.scrubber().text(tools.instructions(self.box) + groups_note(self.groups))

    def scrubber(self) -> scrub.Scrubber:
        """Takes stored secret values out of everything this endpoint answers (trumanbox.mcp.scrub)."""
        return scrub.for_scope(self.grant.boxes)

    def open(self, client: str, identity: tuple) -> Session:
        s = self.gateway.open(self.box, client, identity=_identity(self.grant, identity))
        s.grant_id, s.scope = self.grant.id, self.grant.boxes
        return s

    def find(self, secret: str | None) -> Session | None:
        s = self.gateway.find(secret, self.box.name)
        if s is None or getattr(s, "grant_id", GLOBAL.id) != self.grant.id:
            return None
        s.scope = self.grant.boxes  # what the token reaches now, not when the session opened
        return s

    def for_handle(self, handle: str, client: str) -> Session:
        s = self.gateway.for_handle(self.box, _handle_key(self.grant, handle), client)
        s.grant_id, s.scope = self.grant.id, self.grant.boxes
        return s

    async def close(self, session: Session) -> None:
        await self.gateway.close(session)

    async def tools(self, session: Session) -> list[dict]:
        listed = [*tools.annotate((await self.gateway.catalog.get())["tools"]), *tools.OWN_TOOLS]
        return [t for t in listed if offered(t["name"], self.groups)]

    async def known(self, name: Any) -> bool:
        return isinstance(name, str) and offered(name, self.groups) and (
            name in tools.OWN_NAMES or await self.gateway.catalog.tool(name) is not None)

    def call(self, session: Session, name: str, args: Any):
        return tools.call(session, name, args)

    def notes(self, session: Session) -> list[dict]:
        return []


class _Hub:
    """``/mcp``: every box. A session is a ``HubSession``, which opens a ``Session`` per box it touches."""

    list_changed = True
    title = "TrumanBox"

    def __init__(self, gateway: Gateway, grant: Grant = GLOBAL, groups: frozenset | None = None):
        self.gateway, self.grant, self.groups = gateway, grant, groups

    def instructions(self) -> str:
        return self.scrubber().text(
            tools.hub_instructions(tools.scoped(config.load(), self.grant.boxes), scope=self.grant.boxes)
            + groups_note(self.groups))

    def scrubber(self) -> scrub.Scrubber:
        return scrub.for_scope(self.grant.boxes)

    def _bind(self, hub: HubSession) -> HubSession:
        """Tie the session to the token, with the boxes it reaches as of this request: a box taken out of a
        box token (deleted, maybe made again with the same name) stops being reachable from open sessions."""
        hub.grant_id, hub.scope = self.grant.id, self.grant.boxes
        for inner in getattr(hub, "inner", {}).values():
            inner.scope = self.grant.boxes
        return hub

    def open(self, client: str, identity: tuple) -> HubSession:
        return self._bind(self.gateway.open_hub(client, identity=_identity(self.grant, identity)))

    def find(self, secret: str | None) -> HubSession | None:
        h = self.gateway.find_hub(secret)
        if h is None or getattr(h, "grant_id", GLOBAL.id) != self.grant.id:
            return None
        return self._bind(h)

    def for_handle(self, handle: str, client: str) -> HubSession:
        return self._bind(self.gateway.hub_for_handle(_handle_key(self.grant, handle), client))

    async def close(self, session: HubSession) -> None:
        await self.gateway.close_hub(session)

    async def tools(self, session: HubSession) -> list[dict]:
        """Without a box there is nothing for the per-box tools to act on: only the management tools
        are listed, and the client is told when that changes (``notes``)."""
        session.tools_full = bool(tools.scoped(config.load(), self.grant.boxes).boxes)
        if not session.tools_full:
            listed = tools.hub_tools([], full=False)
        else:
            listed = tools.hub_tools((await self.gateway.catalog.get())["tools"])
        if self.grant.boxes is not None:  # a box token cannot create boxes
            listed = [t for t in listed if t["name"] != "box_create"]
        return [t for t in listed if offered(t["name"], self.groups)]

    async def known(self, name: Any) -> bool:
        return isinstance(name, str) and offered(name, self.groups) and (
            name in tools.MANAGE_NAMES or name in tools.OWN_NAMES
            or await self.gateway.catalog.tool(name) is not None)

    def call(self, session: HubSession, name: str, args: Any):
        return tools.hub_call(session, name, args)

    def notes(self, session: HubSession) -> list[dict]:
        """``notifications/tools/list_changed`` when the first box appeared (or the last one went) since
        this client listed the tools. It travels on the response stream of the call that noticed."""
        full = bool(tools.scoped(config.load(), self.grant.boxes).boxes)
        if session.tools_full is None or session.tools_full == full:
            return []
        session.tools_full = full
        return [{"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}]


# ---------------------------------------------------------------------- the endpoints

async def handle(request: web.Request) -> web.StreamResponse:
    """``/mcp/<box>``."""
    return await _serve(request, request.match_info["box"])


async def handle_hub(request: web.Request) -> web.StreamResponse:
    """``/mcp``."""
    return await _serve(request, None)


async def _serve(request: web.Request, box_name: str | None) -> web.StreamResponse:
    gateway = request.app[GATEWAY]
    cfg = config.load()
    origin = request.headers.get("Origin")
    if origin is not None and not origin_allowed(origin, cfg):
        return _rpc_error(None, INVALID_REQUEST, "Origin not allowed", status=403)
    grant = await _authorized(gateway, request)
    if grant is None:
        return _rpc_error(None, INVALID_REQUEST, "Missing or invalid agent token", status=401,
                          headers={"WWW-Authenticate": 'Bearer realm="trumanbox"'})
    try:
        given = request.query.getall("tools", [])
        if len(given) > 1:
            raise ValueError("give tools= once, comma-separated: tools=browser,screen")
        groups = tool_groups(given[0] if given else None)
    except ValueError as e:
        return _rpc_error(None, INVALID_REQUEST, str(e), status=400)
    if box_name is None:
        end: _Hub | _OneBox = _Hub(gateway, grant, groups)
    else:
        box = cfg.boxes.get(box_name)
        if box is None or not grant.allows(box_name):  # a box out of the token's reach does not exist for it
            return _rpc_error(None, INVALID_REQUEST, f"Unknown box '{box_name}'", status=404)
        end = _OneBox(gateway, box, grant, groups)

    if request.method == "DELETE":
        session = end.find(request.headers.get("Mcp-Session-Id"))
        if session is None:
            return _rpc_error(None, SESSION_NOT_FOUND, "Session not found", status=404)
        await end.close(session)
        return web.Response(status=200)
    if request.method != "POST":
        # No standalone server-to-client stream: this server never sends unsolicited messages.
        return web.Response(status=405, headers={"Allow": "POST, DELETE"})

    try:
        msg = json.loads(await request.text())
    except ValueError:
        return _rpc_error(None, PARSE_ERROR, "Parse error", status=400)
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _rpc_error(None, INVALID_REQUEST, "Expected a single JSON-RPC 2.0 message (no batches)", status=400)
    method, id_ = msg.get("method"), msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}

    if method != "initialize" and META_VERSION in meta:
        return await _stateless(end, request, msg, params, meta)

    # ---- session era
    if method == "initialize":
        if id_ is None:
            return _rpc_error(None, INVALID_REQUEST, "initialize must be a request", status=400)
        try:
            info = params.get("clientInfo")
            name = str(info.get("name") or "") if isinstance(info, dict) else ""
            session = end.open(_client_label(info), (name, request.remote or ""))
        except BoxError as e:
            return _rpc_error(id_, INTERNAL_ERROR, e.message, data=e.as_dict())
        requested = params.get("protocolVersion")
        session.protocol = requested if requested in SESSION_VERSIONS else SESSION_VERSIONS[0]
        return _rpc_result(id_, {
            "protocolVersion": session.protocol,
            "capabilities": {"tools": {"listChanged": end.list_changed}},
            "serverInfo": {"name": SERVER_NAME, "title": end.title, "version": server_version()},
            "instructions": end.instructions(),
        }, headers={"Mcp-Session-Id": session.secret})

    secret = request.headers.get("Mcp-Session-Id")
    if not secret:
        return _rpc_error(
            id_, SESSION_REQUIRED,
            "Bad Request: Mcp-Session-Id header is required. Start with initialize, or send a "
            f"{HANDLE_HEADER} header to use the stateless protocol.", status=400)
    session = end.find(secret)
    if session is None:
        return _rpc_error(id_, SESSION_NOT_FOUND, "Session not found or expired: initialize again", status=404)
    session.touch()

    if method is None:  # a response to a server request; we never send any
        return web.Response(status=202)
    if id_ is None:
        if method == "notifications/cancelled":
            task = session.calls.get(params.get("requestId"))
            if task is not None:
                task.cancel()
        return web.Response(status=202)
    return await _dispatch(end, request, session, msg, params, stateless=False)


async def _stateless(end: "_Hub | _OneBox", request: web.Request, msg: dict, params: dict,
                     meta: dict) -> web.StreamResponse:
    method, id_ = msg.get("method"), msg.get("id")
    handle_name = request.headers.get(HANDLE_HEADER)
    if not handle_name:
        # Refuse like a session-era server (not a "modern" error), so dual-era clients fall back
        # to initialize and get a session of their own.
        return _rpc_error(
            id_, SESSION_REQUIRED,
            "Bad Request: Mcp-Session-Id header is required. TrumanBox keeps browser windows per session: "
            f"start with initialize, or name your session with a {HANDLE_HEADER} header to use the "
            "stateless protocol.", status=400)
    if not HANDLE_RE.match(handle_name):
        return _rpc_error(id_, HEADER_MISMATCH, f"{HANDLE_HEADER} must match {HANDLE_RE.pattern}", status=400)
    version = meta[META_VERSION]
    header_version = request.headers.get("MCP-Protocol-Version")
    if header_version != version:
        return _rpc_error(id_, HEADER_MISMATCH, "Header mismatch: MCP-Protocol-Version header does not match "
                          f"the {META_VERSION} field of the body", status=400)
    if version not in STATELESS_VERSIONS:
        return _rpc_error(id_, UNSUPPORTED_VERSION, "Unsupported protocol version", status=400,
                          data={"supported": [*STATELESS_VERSIONS, *SESSION_VERSIONS], "requested": version})
    if request.headers.get("Mcp-Method") != method:
        return _rpc_error(id_, HEADER_MISMATCH, "Header mismatch: Mcp-Method header does not match the body", status=400)
    if method == "tools/call" and _decode_header_value(request.headers.get("Mcp-Name", "")) != params.get("name"):
        return _rpc_error(id_, HEADER_MISMATCH, "Header mismatch: Mcp-Name header does not match params.name", status=400)
    if id_ is None:
        return web.Response(status=202)

    if method == "server/discover":
        return _rpc_result(id_, {
            "resultType": "complete",
            "supportedVersions": list(STATELESS_VERSIONS),
            "capabilities": {"tools": {}},
            "_meta": {META_SERVER: {"name": SERVER_NAME, "title": end.title, "version": server_version()}},
            "instructions": end.instructions(),
        })
    try:
        session = end.for_handle(handle_name, f"{_client_label(meta.get(META_CLIENT))} [{handle_name}]")
    except BoxError as e:
        return _rpc_error(id_, INTERNAL_ERROR, e.message, data=e.as_dict())
    session.protocol = version
    session.touch()
    return await _dispatch(end, request, session, msg, params, stateless=True)


async def _dispatch(end: "_Hub | _OneBox", request: web.Request, session: Any, msg: dict, params: dict,
                    stateless: bool) -> web.StreamResponse:
    method, id_ = msg["method"], msg["id"]
    extra = {"resultType": "complete"} if stateless else {}
    missing_status = 404 if stateless else 200

    if method == "ping":
        return _rpc_result(id_, {**extra})
    if method == "tools/list":
        try:
            listed = await end.tools(session)
        except BoxError as e:
            return _rpc_error(id_, INTERNAL_ERROR, e.message, data=e.as_dict())
        except Exception as e:  # noqa: BLE001
            log.exception("could not list Playwright MCP tools")
            return _rpc_error(id_, INTERNAL_ERROR, f"Could not list browser tools: {e}")
        onboarding.mark("agent")
        return _rpc_result(id_, {"tools": listed, **extra})
    if method == "tools/call":
        name = params.get("name")
        try:
            known = await end.known(name)
        except Exception as e:  # noqa: BLE001
            return _rpc_error(id_, INTERNAL_ERROR, f"Could not list browser tools: {e}")
        if not known:
            return _rpc_error(id_, INVALID_PARAMS, f"Unknown tool: {name}")
        if name.startswith("browser_"):
            onboarding.mark("task")
        return await _call_tool(request, end, session, id_, name, params.get("arguments"), extra,
                                notify=not stateless)
    if not stateless and method in ("resources/list", "prompts/list", "resources/templates/list"):
        key = "resourceTemplates" if method == "resources/templates/list" else method.split("/")[0]
        return _rpc_result(id_, {key: []})
    return _rpc_error(id_, METHOD_NOT_FOUND, f"Method not found: {method}", status=missing_status)


async def _call_tool(request: web.Request, end: "_Hub | _OneBox", session: Any, id_: Any, name: str, args: Any,
                     extra: dict, notify: bool = False) -> web.StreamResponse:
    """Run the tool. Answer as an SSE stream when the client accepts it, so slow calls stay alive
    (keep-alive comments) and a client that goes away cancels its call. On that stream, before the
    answer, go the notifications the call gave rise to (``tools/list_changed``)."""
    task = asyncio.ensure_future(end.call(session, name, args))
    session.calls[id_] = task
    task.add_done_callback(lambda t: session.calls.pop(id_, None) if session.calls.get(id_) is t else None)
    task.add_done_callback(_recorder(end, session, name, args))

    def reply() -> dict:
        if task.cancelled():
            result = tools.error(BoxError("cancelled", f"{name} was cancelled by the client.", tool=name))
        else:
            result = task.result()
        # Every tool result leaves through here: no stored secret value goes back to the model.
        try:
            scrubber = end.scrubber()
            result = scrubber.result(result)
            scrub.keep_found(scrubber)
        except Exception:  # noqa: BLE001 - if the values cannot be checked, the result does not go out
            log.exception("could not scrub the result of %s", name)
            result = tools.error(BoxError("scrub_failed", f"TrumanBox could not check the result of {name} for "
                                                          f"stored secrets, so it is withheld.", tool=name))
        # What reading this result costs the model, estimated: in _meta (clients do not show it to the model)
        # and in the box's daily count (the panel).
        try:
            cost = lean.estimate(result)
            result = {**result, "_meta": {**(result.get("_meta") or {}), "trumanbox/tokens": cost}}
            box = end.box.name if isinstance(end, _OneBox) else (args or {}).get("box") if isinstance(args, dict) else None
            if isinstance(box, str) and box in config.load().boxes and end.grant.allows(box):
                tally.record(box, name, cost["total"])  # only real boxes the token reaches
        except Exception:  # noqa: BLE001 - counting is a help
            log.exception("could not count the tokens of %s", name)
        return {"jsonrpc": "2.0", "id": id_, "result": {**result, **extra}}

    if "text/event-stream" not in request.headers.get("Accept", ""):
        await asyncio.wait({task})
        return web.json_response(reply())

    response = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache",
                                           "X-Accel-Buffering": "no"})
    try:
        await response.prepare(request)
        while True:
            done, _ = await asyncio.wait({task}, timeout=KEEPALIVE_S)
            if done:
                break
            await response.write(b": keep-alive\n\n")
        for note in (end.notes(session) if notify else ()):
            await response.write(b"event: message\ndata: " + json.dumps(note).encode() + b"\n\n")
        await response.write(b"event: message\ndata: " + json.dumps(reply()).encode() + b"\n\n")
        await response.write_eof()
    except (ConnectionError, asyncio.CancelledError):
        task.cancel()  # the client closed the stream: that is its cancellation signal
        raise
    return response


def _recorder(end: "_Hub | _OneBox", session: Any, name: str, args: Any):
    """A done-callback that writes the call's line in the activity log (trumanbox/activity.py). Only the
    fields that log allows leave this function; it never raises."""
    started = asyncio.get_running_loop().time()

    def done(task: asyncio.Future) -> None:
        try:
            ms = (asyncio.get_running_loop().time() - started) * 1000
            result, code = None, None
            if task.cancelled():
                code = "cancelled"
            elif task.exception() is not None:
                code = "internal_error"
            else:
                result = task.result()
                code = tools.error_code(result) if isinstance(result, dict) and result.get("isError") else None
                if isinstance(result, dict) and result.get("isError") and not code:
                    code = "error"
            box = end.box.name if isinstance(end, _OneBox) else (args.get("box") if isinstance(args, dict) else None)
            if not isinstance(end, _OneBox) and box not in config.load().boxes:
                box = None  # whatever the agent typed as a box name is kept only when it names a box
            # Compact results no longer name the page: the session's last known origin in that box stands in.
            seen = session.__dict__.setdefault("activity_origins", {}) if hasattr(session, "__dict__") else {}
            # On /mcp the client's session in that box is the one alerts and the panel name: log that same id.
            inner = getattr(session, "inner", {}).get(box) if box else None
            sid = getattr(inner, "id", None) or getattr(session, "id", None)
            line = activity.record(box=box, session=sid, client=getattr(session, "client", ""),
                                   tool=name, args=args, result=result, ms=ms, code=code, last_origin=seen.get(box))
            if line and line.get("origin") and code is None and len(seen) < 64:
                seen[box] = line["origin"]
        except Exception:  # noqa: BLE001 - the log never breaks a call
            log.exception("could not record the activity of %s", name)

    return done


def setup(app: web.Application, *, runtime: Any = None, secrets: Any = None, manager: Any = None) -> Gateway:
    gateway = Gateway(runtime=runtime, secrets=secrets, manager=manager)
    app[GATEWAY] = gateway
    app.router.add_route("*", "/mcp", handle_hub)
    app.router.add_route("*", "/mcp/", handle_hub)
    app.router.add_route("*", "/mcp/{box}", handle)

    async def _start(_: web.Application) -> None:
        await gateway.start()

    async def _stop(_: web.Application) -> None:
        await gateway.stop()

    app.on_startup.append(_start)
    app.on_cleanup.append(_stop)
    return gateway
