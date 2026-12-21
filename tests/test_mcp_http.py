"""The HTTP face of the MCP gateway: auth, Origin, sessions, protocol eras. No browser needed."""
from __future__ import annotations

import pytest

from trumanbox import config

from mcp_support import HTTP_PORT, BOX, TOKEN, McpClient, child_pids, rig  # noqa: F401

pytestmark = pytest.mark.asyncio(loop_scope="module")

URL = f"http://127.0.0.1:{HTTP_PORT}/mcp/{BOX}"
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
AUTH = {"Authorization": f"Bearer {TOKEN}"}
OWN = {"box_info", "box_release", "box_view", "box_focus", "box_exclusive", "box_revive",
       "screen_capture", "screen_click", "screen_type", "screen_key", "screen_scroll"}


def modern(method: str, params: dict | None = None, version: str = "2026-07-28") -> dict:
    meta = {"io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientInfo": {"name": "modern", "version": "2"},
            "io.modelcontextprotocol/clientCapabilities": {}}
    return {"jsonrpc": "2.0", "id": "m1", "method": method, "params": {**(params or {}), "_meta": meta}}


def modern_headers(method: str, handle: str | None = "agent-a", **extra: str) -> dict:
    h = {**AUTH, "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method, **extra}
    if handle:
        h["Trumanbox-Session"] = handle
    return h


async def test_no_token_is_401(rig):
    async with rig.http.post(URL, json=INIT) as r:
        assert r.status == 401
        assert r.headers["WWW-Authenticate"].startswith("Bearer")
    async with rig.http.post(URL, json=INIT, headers={"Authorization": "Bearer wrong"}) as r:
        assert r.status == 401
    async with rig.http.post(URL, json=INIT, headers={"Authorization": f"Basic {TOKEN}"}) as r:
        assert r.status == 401
    assert not rig.gateway.sessions


async def test_bad_origin_is_403(rig):
    for origin in ("https://evil.example", "null", f"http://evil.example:{HTTP_PORT}"):
        async with rig.http.post(URL, json=INIT, headers={**AUTH, "Origin": origin}) as r:
            assert r.status == 403, origin
    assert not rig.gateway.sessions
    # A rebinding attacker controls the Host header too: it must not make its Origin acceptable.
    async with rig.http.post(URL, json=INIT, headers={**AUTH, "Origin": "http://evil.example", "Host": "evil.example"}) as r:
        assert r.status == 403
    async with rig.http.post(URL, json=INIT, headers={**AUTH, "Origin": "http://localhost:3000"}) as r:
        assert r.status == 200
        sid = r.headers["Mcp-Session-Id"]
    async with rig.http.delete(URL, headers={**AUTH, "Mcp-Session-Id": sid}) as r:
        assert r.status == 200


async def test_unknown_box_and_get(rig):
    async with rig.http.post(URL.replace(BOX, "nope"), json=INIT, headers=AUTH) as r:
        assert r.status == 404
    async with rig.http.get(URL, headers={**AUTH, "Accept": "text/event-stream"}) as r:
        assert r.status == 405
    async with rig.http.post(URL, data="{not json", headers=AUTH) as r:
        assert r.status == 400
    async with rig.http.post(URL, json=[INIT], headers=AUTH) as r:
        assert r.status == 400


async def test_session_lifecycle_without_starting_playwright(rig):
    c = McpClient(rig.http, "lifecycle")
    result = await c.initialize()
    assert result["protocolVersion"] == "2025-11-25"
    assert result["serverInfo"]["name"] == "trumanbox"
    assert "box_view" in result["instructions"]
    assert len(c.session_id) >= 32

    status, reply = await c.post("tools/list")
    names = {t["name"] for t in reply["result"]["tools"]}
    assert status == 200 and OWN <= names
    assert {"browser_navigate", "browser_snapshot", "browser_click", "browser_tabs"} <= names
    for t in reply["result"]["tools"]:
        assert t["description"] and t["inputSchema"]["type"] == "object"

    status, reply = await c.post("ping")
    assert status == 200 and reply["result"] == {}
    status, reply = await c.post("server/discover")
    assert reply["error"]["code"] == -32601
    status, reply = await c.post("tools/call", {"name": "no_such_tool", "arguments": {}})
    assert reply["error"]["code"] == -32602

    listed = rig.gateway.list_sessions(BOX)
    assert [s["id"] for s in listed] == [c.public_id()]
    assert listed[0]["client"] == "lifecycle 1" and listed[0]["windows"] == 0 and not listed[0]["has_focus"]
    assert c.session_id not in str(listed), "the Mcp-Session-Id is a credential and is never listed"
    assert rig.session(c)._child is None and not child_pids(), "initialize and tools/list must not start node"

    assert await c.delete() == 200
    assert not rig.gateway.sessions
    status, reply = await c.post("tools/list")
    assert status == 404, "a closed session is gone: the client has to initialize again"
    assert await c.delete() == 404


async def test_session_header_is_required(rig):
    c = McpClient(rig.http)
    status, reply = await c.post("tools/list")
    assert status == 400 and reply["error"]["code"] == -32000
    status, reply = await c.post("tools/list", headers={"Mcp-Session-Id": "made-up"})
    assert status == 404


async def test_older_session_versions_are_negotiated(rig):
    for asked, got in (("2025-06-18", "2025-06-18"), ("2025-03-26", "2025-03-26"), ("2099-01-01", "2025-11-25")):
        body = {**INIT, "params": {**INIT["params"], "protocolVersion": asked}}
        async with rig.http.post(URL, json=body, headers=AUTH) as r:
            assert (await r.json())["result"]["protocolVersion"] == got
            sid = r.headers["Mcp-Session-Id"]
        async with rig.http.delete(URL, headers={**AUTH, "Mcp-Session-Id": sid}) as r:
            assert r.status == 200


async def test_stateless_client_without_a_handle_is_sent_to_initialize(rig):
    """What a dual-era client (it probes with server/discover) sees: a session-era refusal."""
    async with rig.http.post(URL, json=modern("server/discover"), headers=modern_headers("server/discover", None)) as r:
        body = await r.json()
        assert r.status == 400
        assert body["error"]["code"] == -32000, "must not look like a stateless-era error, or clients do not fall back"
        assert "Mcp-Session-Id" not in r.headers
    assert not rig.gateway.sessions


async def test_stateless_client_with_a_handle(rig):
    async with rig.http.post(URL, json=modern("server/discover"), headers=modern_headers("server/discover")) as r:
        result = (await r.json())["result"]
        assert r.status == 200 and "Mcp-Session-Id" not in r.headers
        assert result["supportedVersions"] == ["2026-07-28"] and result["resultType"] == "complete"
        assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "trumanbox"
        assert result["instructions"]
    assert not rig.gateway.sessions, "discovery alone does not open a session"

    async with rig.http.post(URL, json=modern("tools/list"), headers=modern_headers("tools/list")) as r:
        result = (await r.json())["result"]
        assert OWN <= {t["name"] for t in result["tools"]} and result["resultType"] == "complete"
    call = modern("tools/call", {"name": "box_info", "arguments": {}})
    async with rig.http.post(URL, json=call, headers=modern_headers("tools/call", **{"Mcp-Name": "box_info"})) as r:
        first = (await r.json())["result"]["structuredContent"]["session"]
    async with rig.http.post(URL, json=call, headers=modern_headers("tools/call", **{"Mcp-Name": "box_info"})) as r:
        assert (await r.json())["result"]["structuredContent"]["session"] == first, "same handle, same session"
    async with rig.http.post(URL, json=call, headers=modern_headers("tools/call", "agent-b", **{"Mcp-Name": "box_info"})) as r:
        assert (await r.json())["result"]["structuredContent"]["session"] != first, "another handle, another session"
    assert sorted(s["client"] for s in rig.gateway.list_sessions(BOX)) == ["modern 2 [agent-a]", "modern 2 [agent-b]"]

    # stateless-era validation errors
    async with rig.http.post(URL, json=call, headers=modern_headers("tools/call", **{"Mcp-Name": "box_view"})) as r:
        assert r.status == 400 and (await r.json())["error"]["code"] == -32020
    async with rig.http.post(URL, json=modern("tools/list"), headers=modern_headers("tools/call")) as r:
        assert r.status == 400 and (await r.json())["error"]["code"] == -32020
    old = modern("tools/list", version="2031-01-01")
    async with rig.http.post(URL, json=old, headers={**modern_headers("tools/list"), "MCP-Protocol-Version": "2031-01-01"}) as r:
        err = (await r.json())["error"]
        assert r.status == 400 and err["code"] == -32022 and "2026-07-28" in err["data"]["supported"]
    async with rig.http.post(URL, json=modern("resources/list"), headers=modern_headers("resources/list")) as r:
        assert r.status == 404 and (await r.json())["error"]["code"] == -32601

    assert await rig.gateway.reap(now=__import__("time").time() + 10 ** 6) == 2
    assert not rig.gateway.sessions


async def test_instructions_and_box_info_follow_the_autonomy_setting(rig):
    def set_autonomy(value: str) -> None:
        cfg = config.load()
        config.update_box(cfg, BOX, autonomy=value)
        config.save(cfg)

    try:
        c = McpClient(rig.http, "careful")
        ask = (await c.initialize())["instructions"]
        assert "Autonomy of this box: ask." in ask and "wait for their yes" in ask
        info = (await c.tool("box_info"))["structuredContent"]
        assert info["autonomy"] == "ask" and "wait for their yes" in info["autonomy_rule"]
        # tests/mcp_support.py turns pacing off for the whole run: the box reports what it really does
        assert info["pace"] == "fast" and "Pace" in ask and "pace" in info["notes"]

        set_autonomy("full")
        info = (await c.tool("box_info"))["structuredContent"]  # the same session sees the change at once
        assert info["autonomy"] == "full" and "report what you did" in info["autonomy_rule"]
        d = McpClient(rig.http, "free")
        full = (await d.initialize())["instructions"]
        assert "Autonomy of this box: full." in full and "wait for their yes" not in full
        async with rig.http.post(URL, json=modern("server/discover"), headers=modern_headers("server/discover")) as r:
            assert "Autonomy of this box: full." in (await r.json())["result"]["instructions"]
        assert await c.delete() == 200 and await d.delete() == 200
    finally:
        set_autonomy("ask")


async def test_what_the_model_reads_is_neutral_and_points_at_the_tools(rig):
    c = McpClient(rig.http, "reader")
    text = (await c.initialize())["instructions"]
    _, reply = await c.post("tools/list")
    own = {t["name"]: t["description"] for t in reply["result"]["tools"] if t["name"] in OWN}
    everything = " ".join([text, *own.values()]).lower()
    for phrase in ("never try", "never attempt", "do not attempt", "must not", "only a human", "forbidden",
                   "do not buy", "stealth"):
        assert phrase not in everything, phrase
    assert "work them with the tools you have" in text and "box_view" in text and "screen_*" in text
    assert "for this call only" in own["screen_click"] and "2 minutes" not in everything
    assert await c.delete() == 200


async def test_a_session_with_nothing_open_ends_after_15_minutes(rig):
    import time
    quiet, recent = McpClient(rig.http, "quiet"), McpClient(rig.http, "recent")
    await quiet.initialize(), await recent.initialize()
    assert rig.session(quiet).empty() and rig.session(recent).empty()
    rig.session(quiet).last_used = time.time() - 16 * 60
    rig.session(recent).last_used = time.time() - 14 * 60
    assert await rig.gateway.reap() == 1, "no windows, no Playwright: 15 minutes, not session_idle_minutes"
    assert [s["client"] for s in rig.gateway.list_sessions(BOX)] == ["recent 1"]
    status, _ = await quiet.post("tools/list")
    assert status == 404, "its client, if it comes back, initializes again"
    # A session that owns a window keeps the full session_idle_minutes (20).
    rig.state.register("T-fake", recent.public_id())
    assert not rig.session(recent).empty()
    rig.session(recent).last_used = time.time() - 16 * 60
    assert await rig.gateway.reap() == 0
    assert rig.gateway.list_sessions(BOX)[0]["windows"] == 1 and rig.gateway.list_sessions(BOX)[0]["busy"] is False
    rig.state.forget(["T-fake"])
    assert await recent.delete() == 200


async def test_session_tab_is_the_tab_the_panel_pictures(rig):
    a, b = McpClient(rig.http, "a"), McpClient(rig.http, "b")
    await a.initialize(), await b.initialize()
    assert rig.gateway.session_tab(BOX, a.public_id()) is None, "no window, no picture"
    rig.state.register("T-a1", a.public_id())
    rig.state.register("T-a2", a.public_id())
    rig.state.register("T-b", b.public_id())
    rig.session(a).filter.use("T-a2")
    assert rig.gateway.session_tab(BOX, a.public_id()) == "T-a2", "the tab it worked in last"
    assert rig.gateway.session_tab(BOX, b.public_id()) == "T-b"
    assert rig.gateway.session_tab("other-box", a.public_id()) is None
    assert rig.gateway.session_tab(BOX, "ffffffff") is None
    rig.state.forget(["T-a1", "T-a2", "T-b"])
    assert await a.delete() == 200 and await b.delete() == 200
    assert rig.gateway.session_tab(BOX, a.public_id()) is None


async def test_only_a_call_that_needs_the_browser_wakes_a_sleeping_box(rig, monkeypatch):
    calls: list[str] = []
    asleep = {"now": True}

    async def ensure_up(box):
        calls.append("ensure_up")
        asleep["now"] = False

    monkeypatch.setattr(rig.runtime, "asleep", lambda box: asleep["now"], raising=False)
    monkeypatch.setattr(rig.runtime, "touch", lambda box: calls.append("touch"), raising=False)
    monkeypatch.setattr(rig.runtime, "ensure_up", ensure_up)
    c = McpClient(rig.http, "waker")
    await c.initialize()
    await c.post("tools/list")
    assert calls == [], "connecting and listing tools do not wake the box"
    assert not (await c.tool("box_release"))["isError"]
    info = (await c.tool("box_info"))["structuredContent"]
    assert info["asleep"] is True and info["browser_up"] is False and "asleep to save memory" in info["notes"]
    assert info["purpose"] is not None and info["viewer_url"], "everything an agent picks a box by is there"
    assert not (await c.tool("box_exclusive", {"action": "release"}))["isError"]
    assert calls == [], "asking which box this is, or leaving, starts no browser: three boxes asked, none woken"
    assert not (await c.tool("box_focus", {"action": "release"}))["isError"]
    assert calls == ["touch", "ensure_up"], "a call that needs the browser wakes it"
    info = (await c.tool("box_info"))["structuredContent"]
    assert info["asleep"] is False
    assert not (await c.tool("box_focus", {"action": "release"}))["isError"]
    assert calls.count("ensure_up") == 1, "an awake box is not started again"

    async def broken(box):
        raise RuntimeError("no display")

    asleep["now"] = True
    monkeypatch.setattr(rig.runtime, "ensure_up", broken)
    failed = await c.tool("box_focus", {"action": "release"})
    assert failed["code"] == "box_down" and "no display" in failed["text"]
    assert await c.delete() == 200


async def test_json_reply_when_client_does_not_accept_sse(rig):
    c = McpClient(rig.http)
    await c.initialize()
    body = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "box_info", "arguments": {}}}
    async with rig.http.post(URL, json=body, headers={**c.headers(), "Accept": "application/json"}) as r:
        assert r.content_type == "application/json"
        assert (await r.json())["result"]["structuredContent"]["box"] == BOX
    async with rig.http.post(URL, json=body, headers=c.headers()) as r:
        assert r.content_type == "text/event-stream"
        assert (await McpClient.read(r))["id"] == 7
    await c.delete()


async def test_a_session_with_windows_ends_after_20_minutes(rig):
    import time
    assert config.Config().session_idle_minutes == 20
    c = McpClient(rig.http, "walked-away")
    await c.initialize()
    rig.state.register("T-left", c.public_id())
    try:
        rig.session(c).last_used = time.time() - 19 * 60
        assert await rig.gateway.reap() == 0
        rig.session(c).last_used = time.time() - 21 * 60
        assert await rig.gateway.reap() == 1, "its client never said goodbye: 20 minutes, not an hour"
    finally:
        rig.state.forget(["T-left"])


async def test_a_client_that_comes_back_ends_the_sessions_it_left_behind(rig):
    """`claude -p` exits without DELETE: every run left a session with its windows for the full idle time."""
    import asyncio
    import time
    runs = [McpClient(rig.http, "claude-code") for _ in range(4)]
    other = McpClient(rig.http, "codex")
    for c in (*runs, other):
        await c.initialize()
    now = time.time()
    for c, quiet_for in zip(runs, (900, 600, 300, 30)):  # the last one was used half a minute ago
        rig.session(c).last_used = now - quiet_for
    rig.session(other).last_used = now - 900
    stale = {c.public_id() for c in runs[:1]}

    assert not rig.gateway.left_behind(rig.box, ("codex", "127.0.0.1")), "one quiet session is not a pile"
    assert not rig.gateway.left_behind(rig.box, None) and not rig.gateway.left_behind(rig.box, ("", "127.0.0.1"))
    assert not rig.gateway.left_behind(rig.box, ("claude-code", "10.9.9.9")), "another machine is another client"
    assert {s.id for s in rig.gateway.left_behind(rig.box, ("claude-code", "127.0.0.1"))} == stale, \
        "three quiet ones: the two most recent stay, and the one in use is not counted"

    rig.session(runs[0]).busy = 1
    assert not rig.gateway.left_behind(rig.box, ("claude-code", "127.0.0.1")), "a running call is never cut"
    rig.session(runs[0]).busy = 0

    again = McpClient(rig.http, "claude-code")
    await again.initialize()  # the same client, from the same address, starts once more
    for _ in range(50):
        if runs[0].session_id not in rig.gateway.sessions:
            break
        await asyncio.sleep(0.05)
    left = {s["id"] for s in rig.gateway.list_sessions(BOX)}
    assert runs[0].public_id() not in left, "the oldest abandoned session was closed"
    assert {c.public_id() for c in (*runs[1:], other, again)} <= left, "nothing recent, and nobody else's"
    status, _ = await runs[0].post("tools/list")
    assert status == 404, "if that client was alive after all, it initializes again"
    for c in (*runs[1:], other, again):
        assert await c.delete() == 200


async def test_tools_query_offers_only_the_groups_asked_for(rig):
    """``?tools=browser`` (or ``screen``) trims the list a client loads; the box tools always come."""
    c = McpClient(rig.http, "trimmed", url=URL + "?tools=browser")
    await c.initialize()
    status, reply = await c.post("tools/list")
    names = {t["name"] for t in reply["result"]["tools"]}
    assert status == 200 and "browser_navigate" in names and "box_info" in names
    assert not any(n.startswith("screen_") for n in names)
    status, reply = await c.post("tools/call", {"name": "screen_capture", "arguments": {}})
    assert reply["error"]["code"] == -32602, "a tool left out of the list cannot be called either"
    assert await c.delete() == 200

    c = McpClient(rig.http, "screen-only", url=URL + "?tools=screen")
    await c.initialize()
    status, reply = await c.post("tools/list")
    names = {t["name"] for t in reply["result"]["tools"]}
    assert "screen_click" in names and "box_view" in names and not any(n.startswith("browser_") for n in names)
    assert await c.delete() == 200

    async with rig.http.post(URL + "?tools=pages", json=INIT, headers=AUTH) as r:
        assert r.status == 400 and "browser, screen" in (await r.json())["error"]["message"]


async def test_tool_groups_parsing():
    from trumanbox.mcp.http import offered, tool_groups
    assert tool_groups(None) is None
    assert tool_groups("Browser, screen") == {"browser", "screen"}
    for bad in ("", ",", "box", "browser,nope"):
        with pytest.raises(ValueError):
            tool_groups(bad)
    only = tool_groups("browser")
    assert offered("browser_click", only) and offered("box_view", only) and offered("boxes_list", only)
    assert not offered("screen_click", only)


async def test_tools_query_is_given_once_and_noted_in_the_instructions(rig):
    async with rig.http.post(URL + "?tools=browser&tools=oops", json=INIT, headers=AUTH) as r:
        assert r.status == 400 and "once" in (await r.json())["error"]["message"]
    c = McpClient(rig.http, "noted", url=URL + "?tools=browser")
    result = await c.initialize()
    assert "only the browser_* tools" in result["instructions"] and "screen_* are not available" in result["instructions"]
    assert await c.delete() == 200
