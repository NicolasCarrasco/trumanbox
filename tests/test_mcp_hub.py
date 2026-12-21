"""The single endpoint, ``/mcp``: one MCP server that lists, creates and manages every box, and carries
the per-box tools with a ``box`` argument. Against the real API (``trumanbox.api`` is what creates and
changes boxes), with the box runtime replaced by the recorder of test_api: no browser is needed, and
none may start.
"""
from __future__ import annotations

import json

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from trumanbox import api, config, mcp, memory, onboarding, runtime, secrets
from trumanbox.mcp import tools

from mcp_support import child_pids
from test_api import ADMIN, fake  # noqa: F401

MANAGE = {"boxes_list", "box_create", "box_update", "box_sleep", "box_wake"}
PER_BOX = {"box_info", "box_release", "box_view", "box_focus", "box_exclusive", "box_revive", "screen_capture",
           "screen_click", "screen_type", "screen_key", "screen_scroll"}


class Hub:
    """A session-era MCP client of ``/mcp`` on the test server."""

    def __init__(self, http: TestClient, name: str = "hub-test", path: str = "/mcp", token: str | None = None):
        self.http, self.name, self.path, self.sid, self.n = http, name, path, None, 0
        self.token = token  # None: the installation's token
        self.notes: list[dict] = []  # notifications that came on a response stream

    def headers(self) -> dict:
        h = {"Authorization": f"Bearer {self.token or secrets.agent_token()}", "Accept": "application/json, text/event-stream"}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        return h

    async def post(self, method: str, params: dict | None = None) -> tuple[int, dict | None]:
        self.n += 1
        r = await self.http.post(self.path, headers=self.headers(),
                                 json={"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        self.sid = r.headers.get("Mcp-Session-Id", self.sid)
        if r.content_type != "text/event-stream":
            text = await r.text()
            return r.status, json.loads(text) if text else None
        reply = None
        for line in (await r.text()).splitlines():
            if line.startswith("data: "):
                msg = json.loads(line[6:])
                if "id" in msg:
                    reply = msg
                else:
                    self.notes.append(msg)
        return r.status, reply

    async def initialize(self) -> dict:
        status, reply = await self.post("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                                       "clientInfo": {"name": self.name, "version": "1"}})
        assert status == 200 and self.sid, (status, reply)
        return reply["result"]

    async def names(self) -> set[str]:
        return {t["name"] for t in (await self.post("tools/list"))[1]["result"]["tools"]}

    async def tool(self, name: str, args: dict | None = None) -> dict:
        status, reply = await self.post("tools/call", {"name": name, "arguments": args or {}})
        assert status == 200 and "result" in reply, (status, reply)
        result = reply["result"]
        result["data"] = result.get("structuredContent") or {}
        result["code"] = result["data"].get("code") if result.get("isError") else None
        return result

    async def delete(self) -> int:
        return (await self.http.delete(self.path, headers=self.headers())).status


@pytest_asyncio.fixture
async def http(fake, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mcp, "_gateway", None)
    onboarding._cache = None
    woken: set[str] = set()  # the recorder starts no browser: a box sleeps until something wakes it

    async def ensure_up(box):
        woken.add(box.name)
        await fake.ensure_up(box)

    async def sleep(box, why="idle"):
        woken.discard(box.name)
        return await fake.sleep(box, why)

    monkeypatch.setattr(runtime, "ensure_up", ensure_up)
    monkeypatch.setattr(runtime, "sleep", sleep)
    monkeypatch.setattr(runtime, "asleep", lambda box: box.name not in woken)
    app = web.Application(middlewares=[api.middleware])
    api.setup(app)
    mcp.setup(app)
    api.setup_static(app)
    async with TestClient(TestServer(app)) as c:
        yield c


async def setup(http, *boxes: dict) -> None:
    r = await http.post("/api/setup", json={"admin_password": ADMIN, "boxes": list(boxes)})
    assert r.status == 200, await r.text()


WORK = {"name": "work", "purpose": "Work accounts"}
HOME = {"name": "personal", "purpose": "Personal accounts", "autonomy": "full"}


@pytest.mark.asyncio
async def test_same_token_same_protocol_as_a_box_endpoint(http):
    await setup(http, WORK)
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
    assert (await http.post("/mcp", json=init)).status == 401
    assert (await http.post("/mcp", json=init, headers={"Authorization": "Bearer nope"})).status == 401
    auth = {"Authorization": f"Bearer {secrets.agent_token()}"}
    assert (await http.post("/mcp", json=init, headers={**auth, "Origin": "https://evil.example"})).status == 403
    assert (await http.get("/mcp", headers=auth)).status == 405
    r = await http.post("/mcp", json={**init, "method": "tools/list"}, headers=auth)
    assert r.status == 400 and (await r.json())["error"]["code"] == -32000, "a session is needed here too"
    r = await http.post("/mcp", json={**init, "method": "tools/list"}, headers={**auth, "Mcp-Session-Id": "made-up"})
    assert r.status == 404

    c = Hub(http)
    result = await c.initialize()
    assert result["protocolVersion"] == "2025-11-25" and result["serverInfo"]["name"] == "trumanbox"
    assert result["capabilities"]["tools"]["listChanged"] is True
    assert (await c.post("ping"))[1]["result"] == {}
    assert (await c.post("tools/call", {"name": "no_such_tool"}))[1]["error"]["code"] == -32602
    # A session of /mcp is not a session of /mcp/work, and the other way round.
    r = await http.post("/mcp/work", json={**init, "method": "tools/list"}, headers={**auth, "Mcp-Session-Id": c.sid})
    assert r.status == 404
    assert await c.delete() == 200 and await c.delete() == 404
    assert (await c.post("tools/list"))[0] == 404

    # The stateless era, with a named session, as on a box endpoint.
    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "modern", "version": "2"}}
    modern = {**auth, "MCP-Protocol-Version": "2026-07-28", "Trumanbox-Session": "agent-a"}
    r = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta}},
                        headers={**auth, "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover"})
    assert r.status == 400, "without a name for its session a stateless client is sent to initialize"
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "boxes_list", "arguments": {}, "_meta": meta}}
    r = await http.post("/mcp", json=call, headers={**modern, "Mcp-Method": "tools/call", "Mcp-Name": "boxes_list",
                                                    "Accept": "application/json"})
    body = await r.json()
    assert r.status == 200 and body["result"]["resultType"] == "complete"
    assert [b["box"] for b in body["result"]["structuredContent"]["boxes"]] == ["work"]


@pytest.mark.asyncio
async def test_the_tool_list_carries_every_box_tool_with_a_box_argument(http, fake):  # noqa: F811
    await setup(http, WORK, HOME)
    c = Hub(http)
    text = (await c.initialize())["instructions"]
    assert "boxes_list" in text and "use that first" in text and "viewer_url" in text and "box_release" in text
    assert "work (Work accounts, autonomy ask)" in text and "personal (Personal accounts, autonomy full)" in text
    assert "wait for their yes" in text and "report what you did" in text, "both rules: autonomy differs per box"
    assert "Deleting a box" in text and len(text) < 6200  # pace, box memory, Chrome profile, link, lane and work rules
    assert "No fixed pauses" in text and "Several sign-ins" in text

    _, reply = await c.post("tools/list")
    listed = {t["name"]: t for t in reply["result"]["tools"]}
    assert MANAGE | PER_BOX | {"browser_navigate", "browser_snapshot", "browser_click", "browser_tabs"} <= set(listed)
    assert not {"box_delete", "box_remove", "box_password", "token"} & set(listed), "those stay with the person"
    for name, tool in listed.items():
        schema = tool["inputSchema"]
        if name in ("boxes_list", "box_create"):
            assert "box" not in schema.get("properties", {})
            continue
        assert schema["properties"]["box"]["type"] == "string", name
        assert ("box" in schema.get("required", [])) == (name != "box_release"), name
    navigate = listed["browser_navigate"]["inputSchema"]
    assert navigate["required"][0] == "box" and "url" in navigate["required"] and "url" in navigate["properties"]
    assert listed["boxes_list"]["annotations"]["readOnlyHint"] is True
    assert "delete" in listed["box_create"]["description"]

    # The per-box endpoint still lists the same tools without it: nothing changed there.
    one = Hub(http, path="/mcp/work")
    await one.initialize()
    _, reply = await one.post("tools/list")
    plain = {t["name"]: t for t in reply["result"]["tools"]}
    assert set(plain) == set(listed) - MANAGE
    assert "box" not in plain["browser_navigate"]["inputSchema"]["properties"]
    assert "box" not in plain["box_info"]["inputSchema"]["properties"]

    assert not child_pids() and not [call for call in fake.calls if call[0] == "ensure_up"], \
        "connecting and listing tools start no browser and no Playwright"
    assert await c.delete() == 200 and await one.delete() == 200


@pytest.mark.asyncio
async def test_boxes_list_shows_everything_and_wakes_nothing(http, fake):  # noqa: F811
    await setup(http, WORK, HOME)
    fake.calls.clear()
    other = Hub(http, "somebody-else", path="/mcp/work")
    await other.initialize()
    c = Hub(http)
    await c.initialize()
    boxes = (await c.tool("boxes_list"))["data"]["boxes"]
    assert [b["box"] for b in boxes] == ["work", "personal"]
    work, home = boxes
    assert work["purpose"] == "Work accounts" and work["autonomy"] == "ask" and "wait for their yes" in work["autonomy_rule"]
    assert home["autonomy"] == "full" and "report what you did" in home["autonomy_rule"]
    assert work["state"] == "asleep" and work["memory_mb"] == 321.5 and work["screen"] == "free"
    assert work["viewer_url"] == "http://bay.test:16900/viewer/work" and work["rdp_address"] == "bay.test:13390"
    assert [(s["client"], s["yours"]) for s in work["sessions"]] == [("somebody-else 1", False)] and not home["sessions"]
    assert "password" not in json.dumps(boxes) and secrets.agent_token() not in json.dumps(boxes)

    info = (await c.tool("box_info", {"box": "personal"}))["data"]
    assert info["box"] == "personal" and info["asleep"] is True and info["state"] == "asleep" and info["session"] is None
    assert info["autonomy"] == "full" and info["viewer_url"].endswith("/viewer/personal")
    assert info["chrome_profile"] == {"dir": "Default", "name": "Default", "account": "", "sync": False}
    assert "chrome_profiles" not in info, "only listed when there is more than one"
    assert info["notes"].startswith('You act as Chrome profile "Default": never switch Chrome profiles')
    assert not (await c.tool("box_release"))["isError"]
    assert fake.calls == [] and not child_pids(), "listing, asking and leaving wake no box"
    assert api.sessions("personal") == [], "asking about a box opens no session in it"

    assert (await c.tool("box_info", {"box": "nope"}))["code"] == "unknown_box"
    missing = await c.tool("browser_navigate", {"url": "https://example.com"})
    assert missing["code"] == "invalid_arguments" and missing["data"]["boxes"] == ["personal", "work"]
    assert (await c.tool("screen_capture", {"box": ""}))["code"] == "invalid_arguments"
    assert await c.delete() == 200 and await other.delete() == 200


@pytest.mark.asyncio
async def test_an_agent_creates_a_box_and_uses_it_in_the_same_session(http, fake):  # noqa: F811
    await setup(http, WORK)
    c = Hub(http, "claude-code")
    await c.initialize()
    made = await c.tool("box_create", {"name": "downloads", "purpose": "File downloads"})
    assert not made["isError"], made
    created = made["data"]["created"]
    assert created["box"] == "downloads" and created["purpose"] == "File downloads" and created["autonomy"] == "ask"
    assert created["state"] == "asleep" and created["viewer_url"] == "http://bay.test:16900/viewer/downloads"
    assert ("start_asleep", "downloads") in fake.calls and ("ensure_up", "downloads") not in fake.calls
    box = config.load().boxes["downloads"]
    assert box.index == 2 and box.purpose == "File downloads" and len(secrets.box_password("downloads")) == 8
    state = await (await http.get("/api/state")).json()
    assert [b["name"] for b in state["boxes"]] == ["work", "downloads"], "the panel sees it at once"

    # Usable now: the same session, no new server. (The browser itself is the recorder's: the call
    # reaches the box, wakes it, and fails only because no Chromium runs in this test.)
    used = await c.tool("browser_navigate", {"box": "downloads", "url": "https://example.com"})
    assert ("ensure_up", "downloads") in fake.calls and used["code"] in ("box_down", "playwright_missing")
    assert [s["client"] for s in api.sessions("downloads")] == ["claude-code 1"] and api.sessions("work") == []
    assert ("ensure_up", "work") not in fake.calls, "the box nobody asked for stays asleep"

    for args, code in (({"name": "downloads", "purpose": "again"}, "box_exists"),
                       ({"name": "Bad_Name", "purpose": "x"}, "invalid_name"),
                       ({"name": " Downloads ", "purpose": "x"}, "box_exists"),
                       ({"name": "-x", "purpose": "x"}, "invalid_name"),
                       ({"purpose": "x"}, "invalid_name"),
                       ({"name": "x" * 25, "purpose": "x"}, "invalid_name"),
                       ({"name": "ok", "purpose": 5}, "invalid_arguments"),
                       ({"name": "ok", "purpose": "x", "autonomy": "wild"}, "invalid_arguments")):
        assert (await c.tool("box_create", args))["code"] == code, args
    assert sorted(config.load().boxes) == ["downloads", "work"], "a refused request leaves nothing behind"
    full = await c.tool("box_create", {"name": "shop", "purpose": "Store", "autonomy": "full"})
    assert full["data"]["created"]["autonomy"] == "full" and "note" not in full["data"]
    # Any case and spaces are taken: the stored name is the slug, and the answer says so. No purpose is made up.
    odd = await c.tool("box_create", {"name": "My Shop B"})
    assert odd["data"]["created"]["box"] == "my-shop-b" and odd["data"]["created"]["purpose"] == ""
    assert "'My Shop B'" in odd["data"]["note"] and "'my-shop-b'" in odd["data"]["note"]
    assert config.load().boxes["my-shop-b"].purpose == ""
    for i in range(api.MAX_BOXES - 4):
        assert not (await c.tool("box_create", {"name": f"b{i}", "purpose": "filler"}))["isError"]
    assert (await c.tool("box_create", {"name": "one-too-many", "purpose": "x"}))["code"] == "too_many_boxes"
    assert await c.delete() == 200
    assert api.sessions("downloads") == [], "ending the session ends what it held in every box"


@pytest.mark.asyncio
async def test_update_sleep_and_wake(http, fake):  # noqa: F811
    await setup(http, WORK)
    c = Hub(http)
    await c.initialize()
    done = await c.tool("box_update", {"box": "work", "purpose": "Company mail", "autonomy": "full",
                                       "idle_sleep_minutes": 120})
    assert done["data"]["updated"]["purpose"] == "Company mail" and done["data"]["updated"]["idle_sleep_minutes"] == 120
    box = config.load().boxes["work"]
    assert (box.purpose, box.autonomy, box.idle_sleep_minutes) == ("Company mail", "full", 120)
    assert (await c.tool("box_update", {"box": "work", "idle_sleep_minutes": None}))["data"]["updated"]["idle_sleep_minutes"] == 30
    for args in ({"box": "work"}, {"box": "work", "autonomy": "wild"}, {"box": "work", "name": "other"},
                 {"box": "work", "idle_sleep_minutes": -1}, {"box": "work", "chrome_profile": "Profile 1"},
                 {"box": "work", "chrome_sync": False}):  # Chrome profile and sync are the person's (panel)
        assert (await c.tool("box_update", args))["code"] == "invalid_arguments", args
    assert (await c.tool("box_update", {"box": "nope", "purpose": "x"}))["code"] == "unknown_box"

    # sites: the whole list, replaced; logins then covers each of them.
    done = await c.tool("box_update", {"box": "work", "sites": ["https://www.Google.com/", "github.com"]})
    assert done["data"]["updated"]["sites"] == ["google.com", "github.com"], done
    assert [x["site"] for x in done["data"]["updated"]["logins"]] == ["google.com", "github.com"]
    assert memory.load(config.load().boxes["work"])["sites"] == ["google.com", "github.com"]
    assert (await c.tool("box_update", {"box": "work", "sites": ["not a domain"]}))["code"] == "invalid_arguments"
    assert memory.load(config.load().boxes["work"])["sites"] == ["google.com", "github.com"], "nothing written"
    assert (await c.tool("box_update", {"box": "work", "sites": []}))["data"]["updated"]["sites"] == []

    fake.calls.clear()
    assert (await c.tool("box_wake", {"box": "work"}))["isError"] is False and fake.calls == [("ensure_up", "work")]
    assert (await c.tool("box_sleep", {"box": "work"}))["data"]["slept"] is True and ("sleep", "work") in fake.calls
    fake.clients = 1  # a person is on its screen
    busy = await c.tool("box_sleep", {"box": "work"})
    assert busy["code"] == "box_in_use" and "screen" in busy["data"]["message"]
    assert (await c.tool("box_sleep", {}))["code"] == "invalid_arguments"
    assert await c.delete() == 200


@pytest.mark.asyncio
async def test_without_boxes_only_the_management_tools_and_a_hint(http):
    await setup(http)
    c = Hub(http)
    text = (await c.initialize())["instructions"]
    assert "There are no boxes yet: call box_create" in text
    assert await c.names() == MANAGE
    assert (await c.tool("boxes_list"))["data"] == {"version": api.VERSION, "boxes": [], "notes": "There are no boxes yet. Create one with "
                                                                        "box_create (name, purpose)."}
    nothing = await c.tool("browser_navigate", {"box": "work", "url": "https://example.com"})
    assert nothing["code"] == "unknown_box" and "box_create" in nothing["data"]["message"]
    assert c.notes == []

    made = await c.tool("box_create", {"name": "first", "purpose": "The first one"})
    assert not made["isError"]
    assert c.notes == [{"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}], \
        "the client is told, on the stream of that very call, that there are more tools now"
    assert MANAGE | PER_BOX | {"browser_navigate"} <= await c.names()
    await c.tool("box_create", {"name": "second", "purpose": "Another"})
    assert len(c.notes) == 1, "said once: the list only changes between no boxes and some"

    late = Hub(http, "late")  # a client that connected when there were none and never listed again
    await late.initialize()
    assert MANAGE < await late.names()
    assert await c.delete() == 200 and await late.delete() == 200


@pytest.mark.asyncio
async def test_one_session_holds_a_separate_session_in_each_box_it_touches(http, fake):  # noqa: F811
    await setup(http, WORK, HOME)
    gateway = mcp._gateway
    a, b = Hub(http, "agent-a"), Hub(http, "agent-b")
    await a.initialize(), await b.initialize()
    assert not gateway.sessions, "nothing is opened in a box before a call needs it"
    for hub, box in ((a, "work"), (a, "personal"), (b, "work")):
        assert not (await hub.tool("box_exclusive", {"box": box, "action": "release"}))["isError"]
    assert sorted(s["client"] for s in api.sessions("work")) == ["agent-a 1", "agent-b 1"]
    assert [s["client"] for s in api.sessions("personal")] == ["agent-a 1"]
    mine = (await a.tool("box_info", {"box": "work"}))["data"]
    assert mine["session"] and [o["client"] for o in mine["other_sessions"]] == ["agent-b 1"]
    listed = (await a.tool("boxes_list"))["data"]["boxes"][0]["sessions"]
    assert sorted((s["client"], s["yours"]) for s in listed) == [("agent-a 1", True), ("agent-b 1", False)]
    assert a.sid not in json.dumps(api.sessions("work")), "the Mcp-Session-Id is never shown"

    # The exclusive lock of one is the other's exclusive_held, box by box, as between two box sessions.
    assert not (await a.tool("box_exclusive", {"box": "work", "action": "acquire"}))["isError"]
    assert (await b.tool("screen_capture", {"box": "work"}))["code"] == "exclusive_held"
    released = (await a.tool("box_release", {"box": "work"}))["data"]
    assert released["boxes"] == {"work": 0}
    assert [s["client"] for s in api.sessions("work")] == ["agent-b 1"], "released: nothing of it lingers in the box"
    assert [s["client"] for s in api.sessions("personal")] == ["agent-a 1"], "only the box that was named"
    assert (await b.tool("box_exclusive", {"box": "work", "action": "acquire"}))["isError"] is False
    assert (await a.tool("box_release"))["data"]["boxes"] == {"personal": 0}
    assert (await a.tool("box_release", {"box": "nope"}))["code"] == "unknown_box"

    # Idle expiry: the session in the box ends by the box rules; the client's own session goes on and
    # opens a new one there on its next call.
    assert not (await a.tool("box_exclusive", {"box": "personal", "action": "release"}))["isError"]
    first = (await a.tool("box_info", {"box": "personal"}))["data"]["session"]
    for s in gateway.sessions.values():
        s.last_used -= 16 * 60
    assert await gateway.reap() == 2 and not gateway.sessions and len(gateway.hubs) == 2
    again = (await a.tool("box_focus", {"box": "personal", "action": "release"}))
    assert not again["isError"]
    assert (await a.tool("box_info", {"box": "personal"}))["data"]["session"] not in (None, first)
    for hub in gateway.hubs.values():
        hub.last_used -= 21 * 60
    for s in gateway.sessions.values():
        s.last_used -= 21 * 60
    await gateway.reap()
    assert not gateway.hubs and not gateway.sessions
    assert (await a.post("tools/list"))[0] == 404, "its client, if it comes back, initializes again"


@pytest.mark.asyncio
async def test_a_client_that_comes_back_ends_the_sessions_it_left_behind(http):
    import asyncio
    await setup(http, WORK)
    gateway = mcp._gateway
    runs = [Hub(http, "claude-code") for _ in range(4)]
    for age, run in zip((900, 600, 300, 30), runs):
        await run.initialize()
        gateway.hubs[run.sid].last_used -= age
    await Hub(http, "claude-code").initialize()
    for _ in range(50):
        if runs[0].sid not in gateway.hubs:
            break
        await asyncio.sleep(0.02)
    assert runs[0].sid not in gateway.hubs and all(run.sid in gateway.hubs for run in runs[1:])


@pytest.mark.asyncio
async def test_first_steps_are_noticed(http):
    await setup(http, WORK)
    c = Hub(http, "install-check")
    await c.initialize()
    assert onboarding.state()["agent"] is False, "the install's check (initialize only) is not an agent at work"
    await c.names()
    assert onboarding.state()["agent"] is True and onboarding.state()["task"] is False
    await c.tool("boxes_list")
    assert onboarding.state()["task"] is False
    await c.tool("browser_snapshot", {"box": "work"})
    assert onboarding.state()["task"] is True
    assert await c.delete() == 200


def test_what_the_model_reads_stays_neutral():
    cfg = config.Config()
    everything = " ".join([tools.hub_instructions(cfg), *(t["description"] for t in tools.MANAGE_TOOLS)]).lower()
    for phrase in ("never try", "never attempt", "do not attempt", "must not", "only a human", "forbidden", "stealth"):
        assert phrase not in everything, phrase


@pytest.mark.asyncio
async def test_a_box_token_reaches_only_its_boxes(http, fake):  # noqa: F811
    await setup(http, WORK, HOME)
    token = secrets.new_box_token(["work"], label="mail agent")["token"]
    c = Hub(http, "scoped", token=token)
    text = (await c.initialize())["instructions"]
    assert "work (Work accounts" in text and "personal" not in text and "box token" in text
    names = await c.names()
    assert "box_create" not in names and {"boxes_list", "box_update", "browser_navigate"} <= names
    assert [b["box"] for b in (await c.tool("boxes_list"))["data"]["boxes"]] == ["work"]
    for tool, args in (("box_info", {"box": "personal"}), ("box_wake", {"box": "personal"}),
                       ("box_update", {"box": "personal", "autonomy": "full"}),
                       ("browser_navigate", {"box": "personal", "url": "https://example.com"})):
        refused = await c.tool(tool, args)
        assert refused["code"] == "unknown_box" and refused["data"]["boxes"] == ["work"], (tool, refused)
    assert ("ensure_up", "personal") not in fake.calls and config.load().boxes["personal"].autonomy == "full"
    assert (await c.tool("box_create", {"name": "extra"}))["code"] == "not_allowed"
    assert "extra" not in config.load().boxes
    assert not (await c.tool("box_update", {"box": "work", "purpose": "Mail"}))["isError"]
    assert not (await c.tool("box_info", {"box": "work"}))["isError"]

    # The one-box endpoint: a box out of reach does not exist for this token.
    assert (await Hub(http, "x", path="/mcp/personal", token=token).post("initialize", {}))[0] == 404
    one = Hub(http, "one", path="/mcp/work", token=token)
    await one.initialize()

    # A session is served only to the token that opened it.
    everything = Hub(http, "global")
    await everything.initialize()
    assert [b["box"] for b in (await everything.tool("boxes_list"))["data"]["boxes"]] == ["work", "personal"]
    stolen = Hub(http, "thief")
    stolen.sid = c.sid
    assert (await stolen.post("tools/list"))[0] == 404, "the installation's token cannot ride a box token's session"
    stolen = Hub(http, "thief", token=token)
    stolen.sid = everything.sid
    assert (await stolen.post("tools/list"))[0] == 404, "nor the other way round"

    tid = secrets.grant(token).id
    assert secrets.revoke_box_token(tid)
    assert (await c.post("tools/list"))[0] == 401, "revoked: the next call is refused"
    assert (await one.post("tools/list"))[0] == 401
    assert (await everything.tool("boxes_list"))["isError"] is False, "the installation's token is untouched"
    assert await everything.delete() == 200


@pytest.mark.asyncio
async def test_a_box_token_whose_boxes_are_gone_sees_nothing(http):
    await setup(http, WORK)
    token = secrets.new_box_token(["qa"])["token"]
    c = Hub(http, "scoped", token=token)
    text = (await c.initialize())["instructions"]
    assert "None of the boxes" in text and "work (" not in text
    assert await c.names() == MANAGE - {"box_create"}
    assert (await c.tool("boxes_list"))["data"]["boxes"] == []
    assert (await c.tool("browser_navigate", {"box": "work", "url": "https://example.com"}))["code"] == "unknown_box"


@pytest.mark.asyncio
async def test_box_memory_through_the_panel_and_the_agent(http, fake):  # noqa: F811
    """The person writes notes and sites in the panel; an agent reads them in boxes_list and box_info and
    adds what it learned with box_note; nothing of this wakes a box or opens a session in it."""
    await setup(http, WORK, HOME)
    login = await http.post("/api/login", json={"password": ADMIN})
    assert login.status == 200
    r = await http.patch("/api/boxes/personal", json={"notes": "Personal Gmail (you@example.com)\nBank: BancoEstado",
                                                      "sites": ["https://mail.google.com/", "bank.example.com"]})
    assert r.status == 200, await r.text()
    box = (await r.json())["box"]
    assert box["sites"] == ["mail.google.com", "bank.example.com"] and box["notes"].startswith("Personal Gmail")
    assert [x["state"] for x in box["logins"]] == ["unknown", "unknown"], "the panel never waits for the check"
    bad = await http.patch("/api/boxes/personal", json={"notes": "the code is 482913", "purpose": "changed"})
    assert bad.status == 400 and "codes" in (await bad.json())["error"]
    assert config.load().boxes["personal"].purpose == "Personal accounts", "a refused change writes nothing"
    assert (await http.patch("/api/boxes/personal", json={"sites": ["not a site"]})).status == 400

    fake.calls.clear()
    c = Hub(http, "claude-code")
    init = await c.initialize()
    assert "sites: mail.google.com, bank.example.com" in init["instructions"] and "box_note" in init["instructions"]
    boxes = {b["box"]: b for b in (await c.tool("boxes_list"))["data"]["boxes"]}
    home = boxes["personal"]
    assert home["sites"] == ["mail.google.com", "bank.example.com"] and home["note"] == "Personal Gmail (you@example.com)"
    assert [(x["site"], x["state"]) for x in home["logins"]] == [("mail.google.com", "signed_out"),
                                                                 ("bank.example.com", "signed_out")]
    assert boxes["work"]["sites"] == [] and boxes["work"]["logins"] == [] and boxes["work"]["note"] == ""

    saved = await c.tool("box_note", {"box": "personal", "note": "BancoEstado asks for a code by SMS: ask the person",
                                      "site": "www.github.com"})
    assert not saved["isError"], saved
    assert saved["data"]["sites"][-1] == "github.com" and saved["data"]["notes"].endswith("ask the person")
    refused = await c.tool("box_note", {"box": "personal", "note": "the SMS code was 123456"})
    assert refused["code"] == "note_refused" and "123456" not in memory.load(config.load().boxes["personal"])["notes"]
    assert (await c.tool("box_note", {"box": "personal"}))["code"] == "invalid_arguments"
    assert (await c.tool("box_note", {"box": "personal", "replace": True}))["code"] == "invalid_arguments"

    info = (await c.tool("box_info", {"box": "personal"}))["data"]
    assert info["sites"] == ["mail.google.com", "bank.example.com", "github.com"] and "code by SMS" in info["box_notes"]
    assert info["seen_sites"] == [] and info["logins_checked"]
    assert fake.calls == [] and api.sessions("personal") == [], "memory wakes nothing and opens no session"

    state = await (await http.get("/api/state")).json()
    home = next(b for b in state["boxes"] if b["name"] == "personal")
    assert home["sites"][-1] == "github.com" and [x["state"] for x in home["logins"]][:2] == ["signed_out", "signed_out"]

    reset = await http.post("/api/boxes/personal/reset")
    assert reset.status == 200
    after = (await reset.json())["box"]
    assert after["sites"] == info["sites"] and after["notes"] == info["box_notes"], "a reset keeps what the person wrote"
    assert await c.delete() == 200


@pytest.mark.asyncio
async def test_a_box_token_notes_only_its_boxes(http):
    await setup(http, WORK, HOME)
    made = secrets.new_box_token(["work"])
    c = Hub(http, "scoped", token=made["token"])
    await c.initialize()
    assert (await c.tool("box_note", {"box": "personal", "note": "hello"}))["code"] == "unknown_box"
    assert not (await c.tool("box_note", {"box": "work", "note": "hello"}))["isError"]
    assert memory.load(config.load().boxes["personal"])["notes"] == ""


@pytest.mark.asyncio
async def test_the_tools_query_trims_the_hub_list(http, fake):  # noqa: F811
    await setup(http, WORK, HOME)
    full = Hub(http, "full")
    await full.initialize()
    trimmed = Hub(http, "browser-only", path="/mcp?tools=browser")
    await trimmed.initialize()
    everything, browser_only = await full.names(), await trimmed.names()
    assert MANAGE <= browser_only and "browser_navigate" in browser_only and "box_view" in browser_only
    assert not any(n.startswith("screen_") for n in browser_only)
    assert browser_only == {n for n in everything if not n.startswith("screen_")}
    await full.delete()
    await trimmed.delete()


@pytest.mark.asyncio
async def test_the_link_to_watch_through_the_endpoints(http, monkeypatch):
    """share_link "always": the instructions say it, and the client's first browser call in each box carries the
    viewer link, then the wall's once (tracked per client of /mcp, not per box session)."""
    await setup(http, WORK, HOME)

    async def fake_run(session, name, args):
        return {"content": [{"type": "text", "text": "done"}], "isError": False}
    monkeypatch.setattr(tools, "_run", fake_run)
    a = Hub(http, "agent-a")
    assert tools.LINK_RULES["always"] in (await a.initialize())["instructions"]
    one = Hub(http, "agent-box", path="/mcp/work")
    assert tools.LINK_RULES["always"] in (await one.initialize())["instructions"]

    first = await a.tool("browser_snapshot", {"box": "work"})
    assert "First time in box 'work'" in first["content"][-1]["text"] and "/viewer/work" in first["content"][-1]["text"]
    assert len((await a.tool("browser_snapshot", {"box": "work"}))["content"]) == 1
    wall = await a.tool("browser_snapshot", {"box": "personal"})
    assert wall["content"][-1]["text"].endswith("/#wall") and "(work, personal)" in wall["content"][-1]["text"]
    await a.tool("box_release")  # the box sessions end; the client's own session remembers
    assert len((await a.tool("browser_snapshot", {"box": "work"}))["content"]) == 1
    assert "/viewer/work" in (await one.tool("browser_snapshot"))["content"][-1]["text"]


@pytest.mark.asyncio
async def test_a_session_waiting_for_the_person_keeps_its_windows(http, fake, caplog):  # noqa: F811
    """The agent asked for a takeover and waits in box_handoff_status while the person signs in on their
    phone, in the agent's window. The idle reaper must not close that window under them (seen live: a
    2FA page lost at 20 minutes). Waiting counts as use; a pending handoff and a person on the screen hold
    the session; once the handoff ends, the idle clock counts from then."""
    import asyncio
    import logging
    import time
    from trumanbox import handoff
    await setup(http, WORK)
    gateway = mcp._gateway
    a = Hub(http, "agent-a")
    await a.initialize()
    view = (await a.tool("box_view", {"box": "work", "ask": "takeover", "question": "Sign in to x.com"}))["data"]
    hid = view["handoff_id"]
    (inner,) = gateway.sessions.values()
    hub = gateway.hubs[a.sid]

    # Waiting is use: the call holds the session (busy) and touches it.
    inner.last_used -= 25 * 60
    waiting = asyncio.ensure_future(a.tool("box_handoff_status", {"box": "work", "id": hid, "wait": 1}))
    for _ in range(50):
        if inner.busy:
            break
        await asyncio.sleep(0.02)
    assert inner.busy, "a box_handoff_status wait holds the session"
    assert await gateway.reap(now=time.time() + 60 * 60) == 0 and inner.secret in gateway.sessions
    assert (await waiting)["data"]["status"] == "pending"
    assert time.time() - inner.last_used < 5, "and it counts as use of the session"

    # Long after the agent's last call, a pending handoff keeps the session and its client's session.
    inner.last_used -= 25 * 60
    hub.last_used -= 25 * 60
    assert await gateway.reap() == 0 and inner.secret in gateway.sessions and a.sid in gateway.hubs
    assert gateway.left_behind(inner.box, inner.identity, now=time.time()) == []

    # Answered: the idle clock starts at the answer, not at the agent's last call.
    handoff.answer(hid, "done")
    assert await gateway.reap() == 0 and inner.secret in gateway.sessions
    with caplog.at_level(logging.INFO, logger="trumanbox"):
        assert await gateway.reap(now=time.time() + 21 * 60) == 1
    assert not gateway.sessions
    assert f"its handoff {hid} (takeover) was answered: done" in caplog.text


@pytest.mark.asyncio
async def test_a_person_on_the_screen_and_an_expired_handoff(http, fake, caplog):  # noqa: F811
    import logging
    import time
    from trumanbox import handoff
    await setup(http, WORK)
    gateway = mcp._gateway
    a = Hub(http, "agent-a")
    await a.initialize()
    hid = (await a.tool("box_view", {"box": "work", "ask": "code"}))["data"]["handoff_id"]
    (inner,) = gateway.sessions.values()
    box = inner.box

    # Nobody answered: the handoff expires after 30 min and the session's idle clock counts from then.
    items = handoff._load()
    items[-1]["at"] -= handoff.TTL_S + 60
    handoff._save(items)
    inner.last_used -= handoff.TTL_S + 60
    assert await gateway.reap() == 0, "expired a minute ago: the usual idle limit starts there"
    with caplog.at_level(logging.INFO, logger="trumanbox"):
        assert await gateway.reap(now=time.time() + 20 * 60) == 1
    assert f"its handoff {hid} (code) expired unanswered" in caplog.text

    # A person in the viewer (or on RDP) holds the screen: every session of the box stays while they do,
    # and their last input counts as use.
    a.sid = None  # its client's session ended too (it held nothing): it initializes again
    await a.initialize()
    assert not (await a.tool("box_focus", {"box": "work", "action": "release"}))["isError"]
    (inner,) = gateway.sessions.values()
    inner.last_used -= 60 * 60
    await gateway.take_focus("work", "viewer", 5)
    assert gateway.keep_open(inner) and await gateway.reap() == 0
    await gateway.take_focus("work", "viewer", 0)
    runtime.touch(box, person=True)
    assert gateway.keep_open(inner) is None and await gateway.reap() == 0, "the person typed a moment ago"
    runtime._person_activity.pop("work")
    assert await gateway.reap() == 1


@pytest.mark.asyncio
async def test_closing_a_session_with_a_pending_handoff_is_logged(http, fake, caplog):  # noqa: F811
    import logging
    await setup(http, WORK)
    gateway = mcp._gateway
    a = Hub(http, "agent-a")
    await a.initialize()
    hid = (await a.tool("box_view", {"box": "work", "ask": "takeover"}))["data"]["handoff_id"]
    with caplog.at_level(logging.WARNING, logger="trumanbox"):
        await gateway.stop()
    assert f"handoff {hid} (takeover) still waits for the person" in caplog.text
