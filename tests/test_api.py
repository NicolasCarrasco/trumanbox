"""The HTTP surface of docs/ARCHITECTURE.md: who may call what, and what comes back.

The box runtime is replaced by a recorder, so these tests need no browser. The VNC websocket is tested
against a small fake VNC server that checks the password the way Xvnc does.
"""
from __future__ import annotations

import asyncio
import json
import os
import shlex
import struct
import tomllib

import pytest
import pytest_asyncio
from aiohttp import ClientSession, CookieJar, WSServerHandshakeError, web
from aiohttp.test_utils import TestClient, TestServer

from trumanbox import api, config, runtime, secrets

ADMIN = "correct horse battery"
PNG = b"\x89PNG\r\n\x1a\n-fake-"


class FakeRuntime:
    def __init__(self):
        self.calls: list[tuple] = []
        self.up = True
        self.clients = 0

    async def sleep(self, box, why="idle"):
        self.calls.append(("sleep", box.name))
        return True

    async def start_asleep(self, box):
        self.calls.append(("start_asleep", box.name))
        return []

    async def memory_mb(self, box):
        return 321.5 if self.up else None

    async def ensure_up(self, box):
        self.calls.append(("ensure_up", box.name))

    async def revive(self, box):
        self.calls.append(("revive", box.name))
        return ["browser: was down, started"]

    async def stop(self, box):
        self.calls.append(("stop", box.name))

    async def remove(self, box, purge=False):
        self.calls.append(("remove", box.name, purge))

    async def reset(self, box):
        self.calls.append(("reset", box.name))

    async def status(self, box):
        return {"display": self.up, "browser": self.up, "rdp": self.up}

    async def screenshot(self, box, max_width=None):
        if not self.up:
            raise runtime.BoxError("no screen")
        self.calls.append(("screenshot", box.name, max_width))
        return PNG


@pytest.fixture
def fake(monkeypatch, tmp_path):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("TRUMANBOX_PUBLIC_HOST", "bay.test")
    monkeypatch.setenv("TRUMANBOX_PUBLIC_PORT", "16900")
    monkeypatch.setenv("TRUMANBOX_PUBLIC_RDP_BASE", "13389")
    api._login_failures.clear()
    api._shots.clear()
    recorder = FakeRuntime()
    for name in ("ensure_up", "revive", "stop", "remove", "reset", "status", "screenshot", "sleep", "memory_mb", "start_asleep"):
        monkeypatch.setattr(runtime, name, getattr(recorder, name))
    monkeypatch.setattr(runtime, "screen_clients", lambda box: recorder.clients)
    runtime._activity.clear()
    runtime._person_activity.clear()
    return recorder


@pytest_asyncio.fixture
async def client(fake):
    app = web.Application(middlewares=[api.middleware])
    api.setup(app)
    api.setup_static(app)
    async with TestClient(TestServer(app)) as c:
        yield c


async def do_setup(client, boxes=({"name": "work", "purpose": "main"},)):
    r = await client.post("/api/setup", json={"admin_password": ADMIN, "boxes": list(boxes)})
    assert r.status == 200, await r.text()
    return await r.json()


def bearer():
    return {"Authorization": f"Bearer {secrets.agent_token()}"}


async def anonymous(client):
    """A second client of the same server, without the session cookie."""
    return ClientSession(base_url=str(client.make_url("/")), cookie_jar=CookieJar(unsafe=True))


# ---------------------------------------------------------------- first run

@pytest.mark.asyncio
async def test_state_before_setup_is_open_and_says_so(client):
    r = await client.get("/api/state")
    assert r.status == 200
    assert await r.json() == {"version": api.VERSION, "setup_done": False, "authenticated": False, "boxes": [],
                              "min_admin_password": secrets.MIN_ADMIN_PASSWORD, "max_boxes": api.MAX_BOXES}


@pytest.mark.asyncio
async def test_setup_validates_before_writing(client):
    for body in ({"admin_password": "short", "boxes": []},
                 {"admin_password": ADMIN, "boxes": [{"name": "Bad_Name"}]},
                 {"admin_password": ADMIN, "boxes": [{"name": "a"}, {"name": "a"}]},
                 {"admin_password": ADMIN, "boxes": "work"}):
        r = await client.post("/api/setup", json=body)
        assert r.status == 400, body
    assert not secrets.setup_done()
    assert config.load().boxes == {}


@pytest.mark.asyncio
async def test_setup_refuses_other_origins_and_unknown_host_names(client):
    body = {"admin_password": ADMIN, "boxes": []}
    r = await client.post("/api/setup", json=body, headers={"Origin": "http://evil.example"})
    assert r.status == 403
    r = await client.post("/api/setup", json=body, headers={"Host": "rebind.evil.example:6900"})
    assert r.status == 403
    assert not secrets.setup_done()


@pytest.mark.asyncio
async def test_setup_creates_boxes_signs_in_and_works_once(client, fake):
    r = await client.post("/api/setup", json={"admin_password": ADMIN, "boxes": [
        {"name": "work", "purpose": "main"}, {"name": "qa", "purpose": ""}]})
    assert r.status == 200
    cookie = r.headers["Set-Cookie"]
    assert cookie.startswith(f"{api.COOKIE}=") and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    data = await r.json()
    assert [s["box"] for s in data["boxes"]] == ["work", "qa"]
    assert all(len(s["password"]) == 8 for s in data["boxes"])
    assert data["agent_token"] == secrets.agent_token()
    assert {s.name: s.index for s in config.load().boxes.values()} == {"work": 1, "qa": 2}

    await asyncio.sleep(0.05)  # boxes start in the background
    # New boxes get their screen now and their browser on first use: no browser nobody asked for.
    assert fake.calls == [("start_asleep", "work"), ("start_asleep", "qa")]
    fake.calls.clear()
    r = await client.post("/api/boxes", json={"name": "always", "idle_sleep_minutes": 0})
    assert r.status == 201
    await asyncio.sleep(0.05)
    assert fake.calls == [("ensure_up", "always")], "a box set never to sleep starts whole"

    assert (await client.get("/api/state")).status == 200  # the cookie from setup is a session
    r = await client.post("/api/setup", json={"admin_password": "someone else here", "boxes": []})
    assert r.status == 409
    assert secrets.check_admin_password(ADMIN)


# ---------------------------------------------------------------- authentication

@pytest.mark.asyncio
async def test_state_needs_cookie_or_bearer_after_setup(client):
    await do_setup(client)
    async with await anonymous(client) as anon:
        r = await anon.get("/api/state")
        assert r.status == 401
        body = await r.json()
        assert body["setup_done"] is True and body["authenticated"] is False and "boxes" not in body
        assert body["min_admin_password"] == 8 and body["max_boxes"] == api.MAX_BOXES
        assert (await anon.get("/api/state", headers={"Authorization": "Bearer tb_wrong"})).status == 401
        r = await anon.get("/api/state", headers=bearer())
        assert r.status == 200
        box = (await r.json())["boxes"][0]
    assert box["name"] == "work" and box["purpose"] == "main" and box["index"] == 1
    assert box["rdp_port"] == 13390
    assert box["status"] == {"display": True, "browser": True, "rdp": True, "up": True, "stopped": False,
                             "asleep": False, "fresh": False}
    assert box["freed_mb"] is None
    assert box["autonomy"] == "ask" and box["memory_mb"] == 321.5
    assert box["idle_sleep_minutes"] == 30 and box["idle_sleep_default"] is True
    assert box["sessions"] == [] and box["focus"] is None


@pytest.mark.asyncio
async def test_login_logout(client):
    await do_setup(client)
    async with await anonymous(client) as anon:
        r = await anon.post("/api/login", json={"password": "not the password"})
        assert r.status == 401 and "Set-Cookie" not in r.headers
        r = await anon.post("/api/login", json={"password": ADMIN}, headers={"Origin": "http://evil.example"})
        assert r.status == 403
        r = await anon.post("/api/login", json={"password": ADMIN})
        assert r.status == 200
        assert "HttpOnly" in r.headers["Set-Cookie"] and "SameSite=Strict" in r.headers["Set-Cookie"]
        assert (await anon.get("/api/state")).status == 200
        stolen = r.cookies[api.COOKIE].value  # a copy of the cookie, kept after signing out
        assert (await anon.get("/api/state", headers={"Cookie": f"{api.COOKIE}={stolen}"})).status == 200
        assert (await anon.post("/api/logout")).status == 200
        assert (await anon.get("/api/state")).status == 401
    async with await anonymous(client) as thief:
        r = await thief.get("/api/state", headers={"Cookie": f"{api.COOKIE}={stolen}"})
        assert r.status == 401, "signing out must end the session on the server"
    assert (await client.get("/api/state")).status == 200  # other sessions stay signed in


@pytest.mark.asyncio
async def test_agent_token_route_works_without_boxes(client):
    await do_setup(client, boxes=())
    r = await client.get("/api/agent")
    assert r.status == 200
    body = await r.json()
    assert body["agent_token"] == secrets.agent_token()
    assert body["mcp_url"] == "http://bay.test:16900/mcp", "the single server: every box, and the tools to make them"
    assert body["server"] == "trumanbox"
    assert body["commands"]["claude"] == (
        "claude mcp add --transport http -s user trumanbox http://bay.test:16900/mcp "
        f'--header "Authorization: Bearer {secrets.agent_token()}"')
    assert body["commands"]["codex"].splitlines()[:2] == ["[mcp_servers.trumanbox]", 'url = "http://bay.test:16900/mcp"']
    assert body["commands"]["claude_headless"] == '--allowedTools "mcp__trumanbox"'
    assert json.loads(body["commands"]["mcp_json"])["mcpServers"]["trumanbox"]["url"] == "http://bay.test:16900/mcp"
    assert body["commands"]["plugin"].splitlines() == [
        "claude plugin marketplace add NicolasCarrasco/trumanbox", "claude plugin install trumanbox@trumanbox"]
    assert api.IMAGE == "ghcr.io/nicolascarrasco/trumanbox", "registry names are lowercase"
    async with await anonymous(client) as anon:
        assert (await anon.get("/api/agent")).status == 401
        assert (await anon.get("/api/agent", headers=bearer())).status == 401  # the token does not show itself


@pytest.mark.asyncio
async def test_login_is_rate_limited(client):
    await do_setup(client)
    async with await anonymous(client) as anon:
        api._login_failures.extend([__import__("time").time()] * 10)
        assert (await anon.post("/api/login", json={"password": ADMIN})).status == 429


@pytest.mark.asyncio
async def test_cookie_only_routes_refuse_the_agent_token(client):
    await do_setup(client)
    async with await anonymous(client) as anon:
        assert (await anon.post("/api/boxes", json={"name": "extra"}, headers=bearer())).status == 401
        assert (await anon.delete("/api/boxes/work", headers=bearer())).status == 401
        assert (await anon.get("/api/boxes/work/secrets", headers=bearer())).status == 401
    assert "extra" not in config.load().boxes and "work" in config.load().boxes


@pytest.mark.asyncio
async def test_state_changing_routes_check_origin(client, fake):
    await do_setup(client)
    evil = {"Origin": "http://evil.example"}
    assert (await client.post("/api/boxes", json={"name": "extra"}, headers=evil)).status == 403
    assert (await client.delete("/api/boxes/work", headers=evil)).status == 403
    assert (await client.post("/api/boxes/work/stop", headers=evil)).status == 403
    assert (await client.post("/api/boxes/work/stop", headers={**bearer(), **evil})).status == 403
    assert ("stop", "work") not in fake.calls
    same = {"Origin": f"http://{client.server.host}:{client.server.port}"}
    assert (await client.post("/api/boxes/work/stop", headers=same)).status == 200
    public = {"Origin": "http://bay.test:16900"}
    assert (await client.post("/api/boxes/work/start", headers=public)).status == 200


# ---------------------------------------------------------------- boxes

@pytest.mark.asyncio
async def test_create_and_delete_box(client, fake):
    await do_setup(client)
    r = await client.post("/api/boxes", json={"name": "qa", "purpose": "clean"})
    assert r.status == 201
    made = await r.json()
    assert made["name"] == "qa" and made["index"] == 2 and len(made["password"]) == 8
    assert made["password"] == secrets.box_password("qa")
    assert "note" not in made
    assert (await client.post("/api/boxes", json={"name": "qa"})).status == 409
    assert (await client.post("/api/boxes", json={"name": " QA "})).status == 409  # the same box, as stored
    r = await client.post("/api/boxes", json={"name": "Side Project"})
    odd = await r.json()
    assert r.status == 201 and odd["name"] == "side-project" and "side-project" in odd["note"]
    assert config.load().boxes["side-project"].purpose == ""
    assert (await client.post("/api/boxes", json={"name": "9lives"})).status == 400
    assert (await client.post("/api/boxes", data=b"not json")).status == 400

    r = await client.delete("/api/boxes/qa?purge=1")
    assert r.status == 200 and (await r.json())["purged"] is True
    assert ("remove", "qa", True) in fake.calls
    assert "qa" not in config.load().boxes
    assert secrets.box_password("qa") != made["password"]  # the old password went with the box
    assert (await client.delete("/api/boxes/qa")).status == 404


@pytest.mark.asyncio
async def test_box_limit(client, monkeypatch):
    monkeypatch.setattr(api, "MAX_BOXES", 2)
    await do_setup(client, boxes=({"name": "a"}, {"name": "b"}))
    r = await client.post("/api/boxes", json={"name": "c"})
    assert r.status == 400 and "limited" in (await r.json())["error"]
    assert "c" not in config.load().boxes


@pytest.mark.asyncio
async def test_lifecycle_with_bearer(client, fake):
    await do_setup(client)
    async with await anonymous(client) as anon:
        for action, call in (("start", "ensure_up"), ("stop", "stop"), ("revive", "revive")):
            r = await anon.post(f"/api/boxes/work/{action}", headers=bearer())
            assert r.status == 200
            assert (call, "work") in fake.calls
        assert (await r.json())["actions"] == ["browser: was down, started"]
        assert (await anon.post("/api/boxes/work/explode", headers=bearer())).status in (404, 405)
        assert (await anon.post("/api/boxes/nope/start", headers=bearer())).status == 404
        assert (await anon.post("/api/boxes/work/start")).status == 401


@pytest.mark.asyncio
async def test_screenshot(client, fake):
    await do_setup(client)
    async with await anonymous(client) as anon:
        assert (await anon.get("/api/boxes/work/screenshot.png")).status == 401
        r = await anon.get("/api/boxes/work/screenshot.png?w=480", headers=bearer())
        assert r.status == 200 and r.content_type == "image/png" and await r.read() == PNG
        assert ("screenshot", "work", 480) in fake.calls
        fake.up = False
        r = await anon.get("/api/boxes/work/screenshot.png", headers=bearer())
        assert r.status == 409 and "error" in await r.json()


@pytest.mark.asyncio
async def test_screenshot_for_a_token_is_refused_while_a_credentials_page_is_open(client, fake, monkeypatch):
    from trumanbox.mcp import tools as mcp_tools

    async def open_pages(port):
        return ["chrome://password-manager/passwords"]

    monkeypatch.setattr(mcp_tools, "credential_pages_open", open_pages)
    await do_setup(client)
    async with await anonymous(client) as anon:
        r = await anon.get("/api/boxes/work/screenshot.png", headers=bearer())
        assert r.status == 409 and (await r.json())["code"] == "credentials_page_open"
        assert not [c for c in fake.calls if c[0] == "screenshot"]
    r = await client.get("/api/boxes/work/screenshot.png")  # the person's own panel still sees it
    assert r.status == 200


@pytest.mark.asyncio
async def test_session_screenshot_shows_each_agent_window_to_the_person_only(client, fake, monkeypatch):
    from types import SimpleNamespace

    from trumanbox import api as api_mod
    from trumanbox.mcp import windows

    tabs = {("work", "a1b2c3d4"): "TARGET-1"}
    gateway = SimpleNamespace(session_tab=lambda box, sid: tabs.get((box, sid)))
    monkeypatch.setattr(api_mod, "_mcp", lambda: gateway)
    captured = []

    async def capture(port, target, region=None, edge=None, jpeg=None):
        captured.append((target, edge, jpeg))
        if target == "GONE":
            raise windows.BoxError("no_such_tab", "that tab is gone")
        return b"\xff\xd8JPEG", {}

    monkeypatch.setattr(windows, "capture", capture)
    api_mod._session_shots.clear()
    await do_setup(client)
    url = "/api/boxes/work/sessions/a1b2c3d4/screenshot.jpg?w=320"
    async with await anonymous(client) as anon:
        assert (await anon.get(url)).status == 401
        assert (await anon.get(url, headers=bearer())).status == 401  # agents have their own screenshots
    r = await client.get(url)
    assert r.status == 200 and r.content_type == "image/jpeg" and await r.read() == b"\xff\xd8JPEG"
    assert captured == [("TARGET-1", 320, 70)]
    assert (await client.get(url)).status == 200 and len(captured) == 1  # two panels share one capture
    r = await client.get("/api/boxes/work/sessions/ffffffff/screenshot.jpg")
    assert r.status == 404 and (await r.json())["code"] == "no_window"
    tabs[("work", "0000beef")] = "GONE"
    r = await client.get("/api/boxes/work/sessions/0000beef/screenshot.jpg")
    assert r.status == 409 and (await r.json())["code"] == "no_such_tab"
    assert (await client.get("/api/boxes/work/sessions/not-an-id/screenshot.jpg")).status == 404
    assert (await client.get("/api/boxes/nope/sessions/a1b2c3d4/screenshot.jpg")).status == 404


@pytest.mark.asyncio
async def test_secrets_gives_what_a_person_needs_to_reach_the_screen(client):
    await do_setup(client)
    r = await client.get("/api/boxes/work/secrets")
    assert r.status == 200
    s = await r.json()
    assert s["password"] == secrets.box_password("work")
    assert s["rdp"] == {"host": "bay.test", "port": 13390, "address": "bay.test:13390",
                        "username": "work", "password": s["password"]}
    assert s["viewer_url"] == "http://bay.test:16900/viewer/work"
    assert r.headers["Cache-Control"] == "no-store"
    assert s["commands"] == {"rdp_windows": "mstsc /v:bay.test:13390",
                             "rdp_freerdp": f"xfreerdp /v:bay.test:13390 /u:work /p:{s['password']} /cert:tofu"}
    assert secrets.agent_token() not in json.dumps(s), "agents connect once, to the whole installation: /api/agent"


@pytest.mark.asyncio
async def test_one_set_of_commands_connects_an_agent_to_every_box(client):
    await do_setup(client)
    token, url = secrets.agent_token(), "http://bay.test:16900/mcp"
    c = (await (await client.get("/api/agent")).json())["commands"]
    auth = {"Authorization": f"Bearer {token}"}
    assert json.loads(c["mcp_json"]) == {"mcpServers": {"trumanbox": {"type": "http", "url": url, "headers": auth}}}
    assert tomllib.loads(c["codex"]) == {"mcp_servers": {"trumanbox": {"url": url, "bearer_token_env_var": "TRUMANBOX_TOKEN"}}}
    assert token not in c["codex"] and c["codex_env"] == f"export TRUMANBOX_TOKEN={token}"
    assert shlex.split(c["claude"])[-1] == f"Authorization: Bearer {token}"
    assert tomllib.loads(c["codex"] + "\n" + c["codex_headless"])["mcp_servers"]["trumanbox"][
        "default_tools_approval_mode"] == "approve"
    assert set(c) == {"claude", "claude_headless", "codex", "codex_env", "codex_headless", "mcp_json", "plugin"}, \
        "Claude Code, Codex and the JSON every other client reads: nothing else to keep up to date"


@pytest.mark.asyncio
async def test_patch_changes_purpose_autonomy_and_idle_sleep(client):
    await do_setup(client)
    r = await client.patch("/api/boxes/work", json={"autonomy": "full", "purpose": " Shop ", "idle_sleep_minutes": 5})
    assert r.status == 200, await r.text()
    box = (await r.json())["box"]
    assert (box["autonomy"], box["purpose"], box["idle_sleep_minutes"], box["idle_sleep_default"]) == \
        ("full", "Shop", 5, False)
    saved = config.load().boxes["work"]
    assert (saved.autonomy, saved.purpose, saved.idle_sleep_minutes, saved.index) == ("full", "Shop", 5, 1)
    # only the keys sent change; null goes back to the installation's default; 0 means never
    r = await client.patch("/api/boxes/work", json={"idle_sleep_minutes": None})
    box = (await r.json())["box"]
    assert (box["autonomy"], box["idle_sleep_minutes"], box["idle_sleep_default"]) == ("full", 30, True)
    assert (await (await client.patch("/api/boxes/work", json={"idle_sleep_minutes": 0})).json())["box"][
        "idle_sleep_minutes"] == 0
    state = await (await client.get("/api/state")).json()
    assert state["idle_sleep_minutes"] == 30 and state["boxes"][0]["autonomy"] == "full"

    for bad in ({"autonomy": "yolo"}, {"idle_sleep_minutes": -1}, {"idle_sleep_minutes": "5"},
                {"idle_sleep_minutes": True}, {"purpose": 3}, {"index": 4}, {}):
        assert (await client.patch("/api/boxes/work", json=bad)).status == 400, bad
    assert config.load().boxes["work"].autonomy == "full", "a refused change writes nothing"
    assert (await client.patch("/api/boxes/nope", json={"autonomy": "ask"})).status == 404
    assert (await client.patch("/api/boxes/work", json={"autonomy": "ask"},
                               headers={"Origin": "http://evil.example"})).status == 403
    async with await anonymous(client) as anon:  # the agent token cannot raise its own autonomy
        assert (await anon.patch("/api/boxes/work", json={"autonomy": "full"}, headers=bearer())).status == 401


@pytest.mark.asyncio
async def test_boxes_can_be_created_with_their_settings(client):
    await do_setup(client, boxes=({"name": "work", "purpose": "main", "autonomy": "full"},))
    assert config.load().boxes["work"].autonomy == "full"
    r = await client.post("/api/boxes", json={"name": "qa", "autonomy": "ask", "idle_sleep_minutes": 0})
    assert r.status == 201
    assert config.load().boxes["qa"].idle_sleep_minutes == 0
    r = await client.post("/api/boxes", json={"name": "bad", "autonomy": "sometimes"})
    assert r.status == 400 and "bad" not in config.load().boxes
    # The agent's pointer: on unless switched off, per box.
    state = await (await client.get("/api/state")).json()
    assert all(box["show_pointer"] is True for box in state["boxes"])
    r = await client.patch("/api/boxes/qa", json={"show_pointer": False})
    assert r.status == 200 and (await r.json())["box"]["show_pointer"] is False
    assert config.load().boxes["qa"].show_pointer is False and config.load().boxes["work"].show_pointer is True
    assert (await client.patch("/api/boxes/qa", json={"show_pointer": "no"})).status == 400
    state = await (await client.get("/api/state")).json()
    assert state["memory_mb"] == 643.0, "the total of the boxes"


@pytest.mark.asyncio
async def test_sleep_is_refused_while_somebody_is_on_the_screen(client, fake):
    await do_setup(client)
    fake.clients = 1
    r = await client.post("/api/boxes/work/sleep")
    assert r.status == 409 and "in use" in (await r.json())["error"]
    assert ("sleep", "work") not in fake.calls
    assert (await client.post("/api/boxes/work/sleep?force=1")).status == 200
    fake.clients = 0
    r = await client.post("/api/boxes/work/sleep", headers=bearer())
    assert r.status == 200 and (await r.json())["actions"]
    assert fake.calls.count(("sleep", "work")) == 2


@pytest.mark.asyncio
async def test_state_says_asleep_and_start_wakes(client, fake):
    await do_setup(client)
    box = config.load().boxes["work"]
    box.state_dir.mkdir(parents=True, exist_ok=True)
    (box.state_dir / "asleep").touch()
    fake.up = False
    status = (await (await client.get("/api/state")).json())["boxes"][0]["status"]
    assert status["asleep"] is True and status["up"] is False and status["stopped"] is False
    fake.calls.clear()
    assert (await client.post("/api/boxes/work/start")).status == 200
    assert ("ensure_up", "work") in fake.calls


# ---------------------------------------------------------------- viewer

async def fake_vnc_server(password: str):
    """Speaks just enough RFB 3.8 with VNC authentication. Returns (server, port)."""
    async def serve(reader, writer):
        try:
            writer.write(b"RFB 003.008\n")
            assert await reader.readexactly(12) == b"RFB 003.008\n"
            writer.write(b"\x01\x02")
            assert await reader.readexactly(1) == b"\x02"
            challenge = os.urandom(16)
            writer.write(challenge)
            answer = await reader.readexactly(16)
            if answer != secrets.vnc_response(password, challenge):
                writer.write(struct.pack(">I", 1) + struct.pack(">I", 4) + b"nope")
                return
            writer.write(struct.pack(">I", 0))
            shared = await reader.readexactly(1)
            writer.write(b"INIT" + shared)
            while data := await reader.read(100):
                writer.write(b"echo:" + data)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


@pytest.mark.asyncio
async def test_vnc_websocket_authenticates_for_the_browser(client, fake, monkeypatch):
    await do_setup(client)
    focus: list[tuple] = []

    class FakeMcp:
        @staticmethod
        async def take_focus(box_name, who, minutes):
            focus.append((box_name, who, minutes))

    monkeypatch.setattr(api, "_mcp", lambda: FakeMcp)
    server, port = await fake_vnc_server(secrets.box_password("work"))
    monkeypatch.setattr(config, "VNC_BASE", port - 1)  # box "work" has index 1
    async with server:
        async with await anonymous(client) as anon:
            with pytest.raises(WSServerHandshakeError) as refused:
                await anon.ws_connect("/api/boxes/work/vnc")
            assert refused.value.status == 401
        with pytest.raises(WSServerHandshakeError) as refused:
            await client.ws_connect("/api/boxes/work/vnc", headers={"Origin": "http://evil.example"})
        assert refused.value.status == 403

        ws = await client.ws_connect("/api/boxes/work/vnc")
        assert await ws.receive_bytes() == b"RFB 003.008\n"
        await ws.send_bytes(b"RFB 003.008\n")
        assert await ws.receive_bytes() == b"\x01\x01"       # one security type: None. No password asked.
        await ws.send_bytes(b"\x01")
        assert await ws.receive_bytes() == b"\0\0\0\0"
        await ws.send_bytes(b"\x01")                         # ClientInit goes through to the real server
        assert await ws.receive_bytes() == b"INIT\x01"
        await ws.send_bytes(b"hello")
        assert await ws.receive_bytes() == b"echo:hello"
        assert focus == [("work", "viewer", config.load().focus_minutes)]   # the screen is the person's
        second = await client.ws_connect("/api/boxes/work/vnc")
        await ws.close()
        await asyncio.sleep(0.05)
        assert focus[-1][2] > 0, "another viewer is still on the box: the person keeps the screen"
        await second.close()
        await asyncio.sleep(0.05)
        assert focus[-1] == ("work", "viewer", 0), "the last viewer left: the screen goes back to the agents"
        assert ("ensure_up", "work") in fake.calls           # opening the viewer starts the box


@pytest.mark.asyncio
async def test_a_viewer_that_cannot_connect_leaves_a_trace(client, fake, caplog):
    """A viewer stuck "connecting" in somebody's phone says so to the server: it is the only record of it."""
    await do_setup(client)
    async with await anonymous(client) as anon:
        assert (await anon.post("/api/boxes/work/viewer/stuck", json={"stage": "screen"})).status == 401
    r = await client.post("/api/boxes/work/viewer/stuck", json={"stage": "x"}, headers={"Origin": "http://evil.example"})
    assert r.status == 403
    assert (await client.post("/api/boxes/nope/viewer/stuck", json={"stage": "screen"})).status == 404
    with caplog.at_level("WARNING", logger="trumanbox.api"):
        r = await client.post("/api/boxes/work/viewer/stuck", json={"stage": "screen", "attempt": 2},
                              headers={"User-Agent": "Phone/1"})
        assert r.status == 200
        await client.post("/api/boxes/work/viewer/stuck", json={"stage": "<script>", "attempt": "x"})
    assert "work: a viewer could not connect (stopped at: screen, attempt 2) [Phone/1]" in caplog.text
    assert "stopped at: ?, attempt 0" in caplog.text and "<script>" not in caplog.text


@pytest.mark.asyncio
async def test_vnc_websocket_reports_a_screen_that_rejects_us(client, fake, monkeypatch):
    await do_setup(client)
    server, port = await fake_vnc_server("otherpw1")
    monkeypatch.setattr(config, "VNC_BASE", port - 1)
    async with server:
        with pytest.raises(WSServerHandshakeError) as refused:
            await client.ws_connect("/api/boxes/work/vnc")
        assert refused.value.status == 502


@pytest.mark.asyncio
async def test_viewer_page_needs_the_cookie(client):
    await do_setup(client)
    r = await client.get("/viewer/work")
    assert r.status == 200 and r.content_type == "text/html"
    assert (await client.get("/viewer/nope")).status == 404
    async with await anonymous(client) as anon:
        r = await anon.get("/viewer/work", allow_redirects=False)
        assert r.status == 302 and r.headers["Location"] == "/?next=/viewer/work"


# ---------------------------------------------------------------- static files

@pytest.mark.asyncio
async def test_static_files_stay_inside_their_directories(client, tmp_path, monkeypatch):
    novnc = tmp_path / "novnc"
    (novnc / "core").mkdir(parents=True)
    (novnc / "core" / "rfb.js").write_text("export default class RFB {}")
    (tmp_path / "secret.txt").write_text("no")
    monkeypatch.setenv("TRUMANBOX_NOVNC_DIR", str(novnc))
    r = await client.get("/novnc/core/rfb.js")
    assert r.status == 200 and "RFB" in await r.text()
    for path in ("/novnc/../secret.txt", "/novnc/%2e%2e/secret.txt", "/novnc/core/", "/%2e%2e/%2e%2e/etc/passwd",
                 "/..%2f..%2fetc/passwd"):
        r = await client.get(path)
        assert r.status == 404, path
    r = await client.get("/")
    assert r.status == 200 and r.content_type == "text/html"
    assert (await client.get("/api/health")).status == 200
    r = await client.get("/api/nothing-here")
    assert r.status == 404 and "error" in await r.json()


# ---------------------------------------------------------------- the address for people, the password, first steps

@pytest.mark.asyncio
async def test_people_get_the_friendly_address_and_agents_plain_localhost(client, monkeypatch):
    monkeypatch.setenv("TRUMANBOX_PUBLIC_HOST", "localhost")
    monkeypatch.setenv("TRUMANBOX_PUBLIC_PORT", "6900")
    monkeypatch.setenv("TRUMANBOX_PUBLIC_RDP_BASE", "3389")
    body = {"admin_password": ADMIN, "boxes": [{"name": "work"}]}
    r = await client.post("/api/setup", json=body, headers={"Host": "rebind.evil.example:6900"})
    assert r.status == 403
    r = await client.post("/api/setup", json=body, headers={"Host": "trumanbox.localhost:6900",
                                                            "Origin": "http://trumanbox.localhost:6900"})
    assert r.status == 200, "the setup wizard works at the friendly address"
    made = (await r.json())["boxes"][0]
    assert made["viewer_url"] == "http://trumanbox.localhost:6900/viewer/work"
    assert made["rdp"]["address"] == "localhost:3390"
    state = await (await client.get("/api/state")).json()
    assert state["people_url"] == "http://trumanbox.localhost:6900" and state["public_url"] == "http://localhost:6900"
    info = api.connect_info(config.load())
    assert info["panel_url"] == "http://trumanbox.localhost:6900" and info["mcp_url"] == "http://localhost:6900/mcp"
    # A page of the panel opened at the friendly address may change things, whatever Host a proxy leaves.
    r = await client.post("/api/boxes/work/sleep", headers={"Origin": "http://trumanbox.localhost:6900"})
    assert r.status == 200
    r = await client.post("/api/boxes/work/sleep", headers={"Origin": "http://evil.localhost:6900"})
    assert r.status == 403
    monkeypatch.setenv("TRUMANBOX_PUBLIC_HOST", "bay.test")
    assert config.load().people_url == "http://bay.test:6900", "a configured host is shown as it is"


@pytest.mark.asyncio
async def test_a_generated_password_is_offered_for_change_once(client):
    r = await client.post("/api/setup", json={"admin_password": ADMIN, "generated": True, "boxes": []})
    assert r.status == 200
    assert (await (await client.get("/api/state")).json())["password_generated"] is True

    assert (await client.post("/api/password", json={"current": "wrong", "password": "my own password"})).status == 403
    assert (await client.post("/api/password", json={"current": ADMIN, "password": "short"})).status == 400
    assert secrets.check_admin_password(ADMIN) and secrets.password_generated()
    async with await anonymous(client) as anon:
        assert (await anon.post("/api/password", json={"current": ADMIN, "password": "my own password"})).status == 401
        assert (await anon.post("/api/login", json={"password": ADMIN})).status == 200
        r = await client.post("/api/password", json={"current": ADMIN, "password": "my own password"})
        assert r.status == 200
        assert (await anon.get("/api/state")).status == 401, "every other panel session is signed out"
    state = await (await client.get("/api/state")).json()
    assert state["authenticated"] is True, "the one who changed it stays signed in"
    assert state["password_generated"] is False
    assert secrets.check_admin_password("my own password") and not secrets.check_admin_password(ADMIN)


@pytest.mark.asyncio
async def test_keeping_the_generated_password_stops_the_offer(client):
    await client.post("/api/setup", json={"admin_password": ADMIN, "generated": True, "boxes": []})
    async with await anonymous(client) as anon:
        assert (await anon.post("/api/password/keep", json={})).status == 401
    assert (await client.post("/api/password/keep", json={})).status == 200
    assert (await (await client.get("/api/state")).json())["password_generated"] is False
    assert secrets.check_admin_password(ADMIN)
    # A password somebody chose (the wizard) is never flagged.
    secrets.set_admin_password("chosen by a person")
    assert not secrets.password_generated()


@pytest.mark.asyncio
async def test_first_steps_are_ticked_and_can_be_dismissed(client):
    from trumanbox import onboarding
    await do_setup(client)
    blank = {"viewer": False, "agent": False, "task": False, "dismissed": False}
    assert (await (await client.get("/api/state")).json())["onboarding"] == blank
    onboarding.mark("agent"), onboarding.mark("nonsense")
    assert (await (await client.get("/api/state")).json())["onboarding"] == {**blank, "agent": True}
    async with await anonymous(client) as anon:
        assert (await anon.post("/api/onboarding/dismiss", json={})).status == 401
    assert (await client.post("/api/onboarding/dismiss", json={})).status == 200
    onboarding._cache = None  # as after a restart: it is on the disk
    assert (await (await client.get("/api/state")).json())["onboarding"] == {**blank, "agent": True, "dismissed": True}


# ---------------------------------------------------------------- box tokens and reset

@pytest.mark.asyncio
async def test_box_tokens_from_the_panel_api(client, fake):
    await do_setup(client, ({"name": "work"}, {"name": "personal"}))
    r = await client.post("/api/tokens", json={"boxes": ["work"], "label": "mail agent"})
    assert r.status == 201
    made = await r.json()
    token = made["token"]
    assert token.startswith("tb_") and made["boxes"] == ["work"] and made["label"] == "mail agent"
    assert made["mcp_url"] == "http://bay.test:16900/mcp" and f"Bearer {token}" in made["commands"]["claude"]
    listed = await (await client.get("/api/tokens")).json()
    assert listed == {"tokens": [{"id": made["id"], "label": "mail agent", "boxes": ["work"],
                                  "created": made["created"]}]}, "the token itself is never shown again"
    for body in ({"boxes": []}, {"boxes": "work"}, {"boxes": ["nope"]}, {}):
        assert (await client.post("/api/tokens", json=body)).status == 400, body

    scoped = {"Authorization": f"Bearer {token}"}
    async with await anonymous(client) as anon:
        assert (await anon.get("/api/tokens", headers=bearer())).status == 401, "managing tokens is the person's"
        assert (await anon.post("/api/tokens", json={"boxes": ["work"]}, headers=scoped)).status == 401
        state = await (await anon.get("/api/state", headers=scoped)).json()
        assert [b["name"] for b in state["boxes"]] == ["work"], "a box token sees only its boxes"
        everything = await (await anon.get("/api/state", headers=bearer())).json()
        assert [b["name"] for b in everything["boxes"]] == ["work", "personal"], "the installation's token: all"
        assert (await anon.post("/api/boxes/personal/start", headers=scoped)).status == 404
        assert (await anon.get("/api/boxes/personal/screenshot.png", headers=scoped)).status == 404
        assert ("ensure_up", "personal") not in fake.calls
        assert (await anon.post("/api/boxes/work/start", headers=scoped)).status == 200
        assert (await anon.get("/api/boxes/work/screenshot.png", headers=scoped)).status == 200
        assert (await anon.post("/api/boxes/work/reset", headers=scoped)).status == 401, "reset is the person's"

        evil = {"Origin": "http://evil.example"}
        assert (await client.delete(f"/api/tokens/{made['id']}", headers=evil)).status == 403
        assert (await client.delete(f"/api/tokens/{made['id']}")).status == 200
        assert (await client.delete(f"/api/tokens/{made['id']}")).status == 404
        assert (await anon.get("/api/state", headers=scoped)).status == 401, "revoked: refused at once"


@pytest.mark.asyncio
async def test_deleting_a_box_takes_it_out_of_every_token(client, fake):
    await do_setup(client, ({"name": "work"}, {"name": "qa"}))
    made = await (await client.post("/api/tokens", json={"boxes": ["work", "qa"]})).json()
    assert (await client.delete("/api/boxes/qa")).status == 200
    assert secrets.grant(made["token"]).boxes == {"work"}
    assert (await client.post("/api/boxes", json={"name": "qa"})).status == 201
    async with await anonymous(client) as anon:
        state = await (await anon.get("/api/state", headers={"Authorization": f"Bearer {made['token']}"})).json()
    assert [b["name"] for b in state["boxes"]] == ["work"], "a new box with an old name is not handed to the token"


@pytest.mark.asyncio
async def test_reset_wipes_a_box_and_keeps_name_settings_and_password(client, fake):
    await do_setup(client, ({"name": "work", "purpose": "main", "autonomy": "full", "idle_sleep_minutes": 90},))
    before = config.load().boxes["work"]
    password = secrets.box_password("work")
    fake.calls.clear()
    r = await client.post("/api/boxes/work/reset")
    assert r.status == 200, await r.text()
    done = await r.json()
    assert done["ok"] and done["box"]["name"] == "work" and "wiped" in done["actions"][0]
    assert fake.calls == [("reset", "work"), ("start_asleep", "work")], "wiped, then back as a new box"
    after = config.load().boxes["work"]
    assert (after.index, after.purpose, after.autonomy, after.idle_sleep_minutes) == \
        (before.index, "main", "full", 90)
    assert secrets.box_password("work") == password and done["box"]["rdp_port"] == 13390
    assert (await client.post("/api/boxes/nope/reset")).status == 404
    assert (await client.post("/api/boxes/work/reset", headers={"Origin": "http://evil.example"})).status == 403


def test_scope_denies_when_nobody_is_signed_in(fake):
    from aiohttp.test_utils import make_mocked_request

    assert api._scope(make_mocked_request("GET", "/api/state")) == frozenset()
    bad = make_mocked_request("GET", "/api/state", headers={"Authorization": "Bearer tb_not-a-token"})
    assert api._scope(bad) == frozenset()
