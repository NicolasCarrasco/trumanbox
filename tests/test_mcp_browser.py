"""The whole gateway against a real browser: several MCP sessions on one box, through Playwright MCP.

Carries over what the private original proved: own windows per session, popups, focus, exclusive
lock, closing only one's own windows, and self-healing without repeating actions blindly.
"""
from __future__ import annotations

import asyncio
import base64
import os
import re
import signal
import time

import pytest

from mcp_support import (CDP_PORT, HTTP_PORT, BOX, McpClient, browser_pages, browser_rig, child_pids, page, ref,  # noqa: F401
                         rig, until)
from trumanbox import handoff, logins, mcp, memory
from trumanbox.mcp import session as session_mod
from trumanbox.mcp import tools, windows

pytestmark = pytest.mark.asyncio(loop_scope="module")


def titles(pages: dict, ids) -> list[str]:
    return sorted(pages[t]["title"] for t in ids if t in pages)


async def child_of(rig, client: McpClient) -> int:
    child = rig.session(client)._child
    assert child is not None and child.alive
    return child.proc.pid


# ---------------------------------------------------------------------- sharing a box

async def test_two_sessions_work_at_once_without_seeing_each_other(browser_rig):
    rig = browser_rig
    a, b = await rig.client("agent-a"), await rig.client("agent-b")
    ra, rb = await asyncio.gather(a.tool("browser_navigate", {"url": page("A")}),
                                  b.tool("browser_navigate", {"url": page("B")}))
    assert not ra["isError"] and not rb["isError"], (ra["text"], rb["text"])
    assert "A:0" in ra["text"] and "B:0" in rb["text"]
    assert "B:0" not in ra["text"] and "A:0" not in rb["text"]

    pa, pb = rig.owned(a), rig.owned(b)
    pages = await browser_pages()
    assert len(pa) == 1 and len(pb) == 1
    assert pages[next(iter(pa))]["window"] != pages[next(iter(pb))]["window"], "one window each"
    assert len(child_pids()) == 2, "one Playwright MCP per session"

    sa, sb = await asyncio.gather(a.tool("browser_snapshot"), b.tool("browser_snapshot"))
    ref_a, ref_b = ref(sa["text"], "add A"), ref(sb["text"], "add B")
    assert ref_a and ref_b and "add B" not in sa["text"] and "add A" not in sb["text"]
    for _ in range(3):
        ca, cb = await asyncio.gather(a.tool("browser_click", {"element": "add A", "target": ref_a}),
                                      b.tool("browser_click", {"element": "add B", "target": ref_b}))
        assert not ca["isError"] and not cb["isError"], (ca["text"], cb["text"])
    pages = await browser_pages()
    assert titles(pages, pa) == ["A:3"] and titles(pages, pb) == ["B:3"], "nobody clicked in the other's page"

    la, lb = await a.tool("browser_tabs", {"action": "list"}), await b.tool("browser_tabs", {"action": "list"})
    assert la["text"].count("- 0:") == 1 and "- 1:" not in la["text"] and "B:" not in la["text"]
    assert "- 1:" not in lb["text"] and "A:" not in lb["text"]
    assert (await b.tool("browser_tabs", {"action": "select", "index": 1}))["isError"], "no foreign tab by index"

    new = await b.tool("browser_tabs", {"action": "new", "url": page("B2")})
    pages = await browser_pages()
    pb = rig.owned(b)
    assert not new["isError"] and len(pb) == 2 and len({pages[t]["window"] for t in pb}) == 2
    assert "B2" not in (await a.tool("browser_tabs", {"action": "list"}))["text"]

    listed = {s["id"]: s for s in mcp.sessions(BOX)}
    assert listed[a.public_id()]["windows"] == 1 and listed[b.public_id()]["windows"] == 2
    assert listed[a.public_id()]["client"] == "agent-a 1"
    info = (await a.tool("box_info"))["structuredContent"]
    assert info["my_windows"] == 1 and info["browser_up"] and info["focus"] == "free"
    assert [o["id"] for o in info["other_sessions"]] == [b.public_id()]
    assert info["viewer_url"].endswith(f"/viewer/{BOX}")


async def test_popup_belongs_to_its_opener(browser_rig):
    rig = browser_rig
    a, b = await rig.client("agent-a"), await rig.client("agent-b")
    await asyncio.gather(a.tool("browser_navigate", {"url": page("A")}), b.tool("browser_navigate", {"url": page("B")}))
    snap = await a.tool("browser_snapshot")
    click = await a.tool("browser_click", {"element": "popup A", "target": ref(snap["text"], "popup A")})
    assert not click["isError"], click["text"]
    assert await until(lambda: len(rig.owned(a)) == 2), "the popup is registered to its opener"
    la, lb = await a.tool("browser_tabs", {"action": "list"}), await b.tool("browser_tabs", {"action": "list"})
    assert "#popup-A" in la["text"] and "- 1:" in la["text"]
    assert "popup-A" not in lb["text"] and "- 1:" not in lb["text"]

    index = next(int(m.group(1)) for m in re.finditer(r"- (\d+):[^\n]*#popup-A", la["text"]))
    await a.tool("browser_tabs", {"action": "select", "index": index})
    assert not (await a.tool("browser_tabs", {"action": "close"}))["isError"]
    assert "add A" in (await a.tool("browser_snapshot"))["text"], "after closing it A lands on its own tab, not B's"


# ---------------------------------------------------------------------- one screen

async def test_focus_one_holder_at_a_time(browser_rig):
    rig = browser_rig
    a, c = await rig.client("agent-a"), await rig.client("agent-c")
    await a.tool("browser_navigate", {"url": page("A")})
    await c.tool("browser_navigate", {"url": page("C")})
    await a.tool("browser_tabs", {"action": "new", "url": page("A2")})
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("A2")), "last opened window is on top"

    got = await c.tool("box_focus", {"action": "acquire"})
    assert not got["isError"], got["text"]
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("C:")), "the holder's window comes up"
    assert {s["id"]: s["has_focus"] for s in mcp.sessions(BOX)} == {a.public_id(): False, c.public_id(): True}
    assert mcp.focus(BOX)["session"] == c.public_id()

    assert (await a.tool("box_focus", {"action": "acquire"}))["code"] == "focus_held"
    assert (await a.tool("box_view"))["code"] == "focus_held"
    assert (await a.tool("screen_capture"))["code"] == "focus_held"
    assert (await a.tool("screen_click", {"x": 5, "y": 5}))["code"] == "focus_held"

    assert not (await a.tool("browser_tabs", {"action": "new", "url": page("A3")}))["isError"]
    await asyncio.sleep(0.8)
    assert (rig.runtime.top_window() or "").startswith("C:"), "A opens a window and C's stays on top"
    assert not (await a.tool("browser_tabs", {"action": "select", "index": 0}))["isError"]
    await asyncio.sleep(0.8)
    assert (rig.runtime.top_window() or "").startswith("C:"), "A switches tab (bringToFront) and C's stays on top"
    snap = await a.tool("browser_snapshot")
    assert not (await a.tool("browser_click", {"element": "add A", "target": ref(snap["text"], "add A")}))["isError"]
    assert "A:1" in titles(await browser_pages(), rig.owned(a)), "A keeps working through CDP without the screen"

    assert (await c.tool("box_focus", {"action": "release"}))["structuredContent"] == {"released": True}
    assert rig.state.focus() is None
    view = await a.tool("box_view")
    assert not view["isError"] and view["structuredContent"]["viewer_url"].endswith(f"/viewer/{BOX}")
    assert mcp.focus(BOX)["needs_person"] is True and mcp.focus(BOX)["kind"] == "agent"
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("A")), "now A holds the screen"
    assert (await a.tool("box_focus", {"action": "bogus"}))["code"] == "invalid_arguments"


async def test_a_person_in_the_viewer_takes_the_screen(browser_rig):
    rig = browser_rig
    a = await rig.client("agent-a")
    await a.tool("browser_navigate", {"url": page("A")})
    assert not (await a.tool("box_focus", {"action": "acquire"}))["isError"]
    focus = await mcp.take_focus(BOX, "admin", 5)
    assert focus["who"] == "admin" and mcp.focus(BOX)["session"] is None
    assert (await a.tool("box_focus", {"action": "acquire"}))["code"] == "focus_held", "a person always wins"
    assert (await a.tool("screen_type", {"text": "x"}))["code"] == "focus_held"
    assert not (await a.tool("browser_snapshot"))["isError"]
    assert await mcp.take_focus(BOX, "admin", 0) is None and mcp.focus(BOX) is None
    assert not (await a.tool("box_focus", {"action": "acquire"}))["isError"]


async def test_box_view_while_a_person_holds_the_screen(browser_rig):
    """The person is in the viewer (it holds the screen) and an agent asks for them: the agent's window comes
    up for the person, the handoff is made, and the screen stays the person's."""
    rig = browser_rig
    a, c = await rig.client("agent-a"), await rig.client("agent-c")
    await a.tool("browser_navigate", {"url": page("A")})
    await c.tool("browser_navigate", {"url": page("C")})
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("C:")), "C opened last"
    await mcp.take_focus(BOX, "viewer", 5)

    view = await a.tool("box_view", {"ask": "takeover", "question": "Sign in, please"})
    assert not view["isError"], view["text"]
    data = view["structuredContent"]
    assert data["viewer_url"].endswith(f"/viewer/{BOX}") and data["handoff_url"]
    assert data["focus"] == "person"
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("A:")), "A's window is put on top"
    held = mcp.focus(BOX)
    assert held["kind"] == "person" and held["session"] is None, "the person keeps the screen"
    assert (await a.tool("screen_type", {"text": "x"}))["code"] == "focus_held", "the agent gets no screen tools"

    # Another session working through CDP does not bury A's window while the person looks at it.
    assert not (await c.tool("browser_tabs", {"action": "new", "url": page("C2")}))["isError"]
    await asyncio.sleep(0.8)
    assert (rig.runtime.top_window() or "").startswith("A:"), "A's window stays on top for the person"
    # The viewer renews its hold while the person uses it: A's window is still the one it keeps up.
    await mcp.take_focus(BOX, "viewer", 5)
    assert rig.state.focus().get("target"), "a renewal keeps the window shown to the person"

    # The same handoff, reopened for its next part, works the same way.
    again = await a.tool("box_view", {"handoff_id": data["handoff_id"], "question": "Now the code"})
    assert not again["isError"] and again["structuredContent"]["handoff_id"] == data["handoff_id"], again["text"]

    # box_focus still cannot take the screen from the person, and says why.
    got = await a.tool("box_focus", {"action": "acquire"})
    assert got["code"] == "focus_held" and "box_view" in got["text"]

    # Released by A: the person's hold no longer keeps A's window up.
    assert not (await a.tool("box_release"))["isError"]
    assert not rig.state.focus().get("target") and mcp.focus(BOX)["kind"] == "person"
    assert await mcp.take_focus(BOX, "viewer", 0) is None


async def test_focus_held_by_an_agent_says_who_and_for_how_long(browser_rig):
    rig = browser_rig
    a, c = await rig.client("agent-a"), await rig.client("agent-c")
    await a.tool("browser_navigate", {"url": page("A")})
    await c.tool("browser_navigate", {"url": page("C")})
    assert not (await c.tool("box_focus", {"action": "acquire"}))["isError"]
    got = await a.tool("box_view")
    assert got["code"] == "focus_held"
    assert "agent-c" in got["text"] and re.search(r"\d+ min", got["text"]), got["text"]
    assert not (await c.tool("box_focus", {"action": "release"}))["isError"]


async def test_exclusive_lock(browser_rig):
    rig = browser_rig
    a, b = await rig.client("agent-a"), await rig.client("agent-b")
    await asyncio.gather(a.tool("browser_navigate", {"url": page("A")}), b.tool("browser_navigate", {"url": page("B")}))
    assert not (await a.tool("box_exclusive", {"action": "acquire"}))["isError"]
    assert (await b.tool("browser_snapshot"))["code"] == "exclusive_held"
    assert (await b.tool("screen_capture"))["code"] == "exclusive_held"
    assert (await b.tool("box_exclusive", {"action": "acquire"}))["code"] == "exclusive_held"
    info = await b.tool("box_info")
    assert not info["isError"] and "agent-a" in info["structuredContent"]["exclusive"], "looking is still allowed"
    assert not (await a.tool("browser_snapshot"))["isError"]
    assert (await a.tool("box_exclusive", {"action": "release"}))["structuredContent"] == {"released": True}
    assert not (await b.tool("browser_snapshot"))["isError"]

    await b.tool("box_exclusive", {"action": "acquire"})
    assert (await a.tool("browser_snapshot"))["code"] == "exclusive_held"
    assert await b.delete() == 200
    assert not (await a.tool("browser_snapshot"))["isError"], "closing the holder's session frees the box"


# ---------------------------------------------------------------------- ending a session

async def test_release_delete_and_expiry_close_only_own_windows(browser_rig):
    rig = browser_rig
    a, b, c = await rig.client("agent-a"), await rig.client("agent-b"), await rig.client("agent-c")
    await asyncio.gather(a.tool("browser_navigate", {"url": page("A")}), b.tool("browser_navigate", {"url": page("B")}),
                         c.tool("browser_navigate", {"url": page("C")}))
    await b.tool("browser_tabs", {"action": "new", "url": page("B2")})
    pa, pb, pc = rig.owned(a), rig.owned(b), rig.owned(c)
    assert (len(pa), len(pb), len(pc)) == (1, 2, 1)

    released = await b.tool("box_release")
    assert released["structuredContent"]["closed_windows"] == 2
    live = set(await browser_pages())
    assert not (pb & live) and not rig.owned(b) and pa <= live and pc <= live
    again = await b.tool("browser_navigate", {"url": page("B3")})
    assert not again["isError"] and len(rig.owned(b)) == 1, "the next call opens a fresh window"
    pb = rig.owned(b)

    child_c = await child_of(rig, c)
    assert await c.delete() == 200
    live = set(await browser_pages())
    assert not (pc & live) and pa <= live and pb <= live, "DELETE closes that session's windows only"
    assert child_c not in child_pids(), "and stops its Playwright"
    status, _ = await c.post("tools/list")
    assert status == 404

    rig.session(b).last_used = time.time() - 61 * 60  # session_idle_minutes defaults to 60
    assert await rig.gateway.reap() == 1
    live = set(await browser_pages())
    assert not (pb & live) and pa <= live, "an idle session expires and only its windows close"
    assert [s["id"] for s in mcp.sessions(BOX)] == [a.public_id()]


async def test_quiet_session_loses_playwright_but_keeps_its_windows(browser_rig):
    rig = browser_rig
    a = await rig.client("agent-a")
    await a.tool("browser_navigate", {"url": page("A")})
    child, pa = await child_of(rig, a), rig.owned(a)
    rig.session(a).last_used = time.time() - 11 * 60  # TRUMANBOX_PLAYWRIGHT_IDLE_S defaults to 10 min
    assert await rig.gateway.reap() == 0, "the session itself is not expired"
    assert child not in child_pids() and pa <= set(await browser_pages())
    snap = await a.tool("browser_snapshot")
    assert not snap["isError"] and "add A" in snap["text"] and rig.owned(a) == pa


async def test_closing_everything_never_closes_the_browser(browser_rig):
    rig = browser_rig
    a = await rig.client("agent-a")
    await a.tool("browser_navigate", {"url": page("A")})
    foreign = set(await browser_pages()) - rig.owned(a)
    await windows.close_targets(CDP_PORT, foreign)  # leave A's window as the browser's last one
    assert set(await browser_pages()) == rig.owned(a)
    identity = await windows.debugger_url(CDP_PORT)
    assert await a.delete() == 200
    await asyncio.sleep(1)
    left = await browser_pages()
    assert await windows.debugger_url(CDP_PORT) == identity and len(left) == 1
    assert [p["url"] for p in left.values()] == ["about:blank"], "a blank window keeps the browser alive"


async def test_windows_of_a_vanished_session_are_closed_by_the_next_one(browser_rig):
    rig = browser_rig
    a = await rig.client("agent-a")
    await a.tool("browser_navigate", {"url": page("A")})
    pa = rig.owned(a)
    # The daemon "forgets" the session without closing anything (as after a crash).
    s = rig.gateway.sessions.pop(a.session_id)
    rig.gateway.by_id.pop(s.id)
    await s._kill_child()
    assert pa <= set(await browser_pages())
    rig.gateway._orphans_checked.clear()
    d = await rig.client("agent-d")
    assert not (await d.tool("browser_navigate", {"url": page("D")}))["isError"]
    assert not (pa & set(await browser_pages())), "leftover windows are closed on the next use of the box"


# ---------------------------------------------------------------------- self-healing

async def test_playwright_killed_between_calls_is_relaunched(browser_rig):
    rig = browser_rig
    a = await rig.client("agent-a")
    await a.tool("browser_navigate", {"url": page("A")})
    os.kill(await child_of(rig, a), signal.SIGKILL)
    await asyncio.sleep(0.5)
    snap = await a.tool("browser_snapshot")
    assert not snap["isError"] and "add A" in snap["text"], "same window, new Playwright"
    assert len(rig.owned(a)) == 1


async def test_playwright_killed_mid_call_retries_only_read_only_calls(browser_rig):
    rig = browser_rig
    a = await rig.client("agent-a")
    await a.tool("browser_navigate", {"url": page("A")})

    revives = rig.runtime.revive_calls
    waiting = asyncio.create_task(a.tool("browser_wait_for", {"time": 4}))  # read-only
    await asyncio.sleep(1.5)
    os.kill(await child_of(rig, a), signal.SIGKILL)
    result = await waiting
    assert not result["isError"], result["text"]
    assert rig.runtime.revive_calls == revives + 1, "the box was revived before retrying"

    acting = asyncio.create_task(a.tool("browser_evaluate", {
        "function": "() => new Promise(r => setTimeout(() => { document.title = 'done'; r(1) }, 4000))"}))
    await asyncio.sleep(1.5)
    os.kill(await child_of(rig, a), signal.SIGKILL)
    result = await acting
    assert result["code"] == "not_retried", result["text"]
    assert result["structuredContent"]["reason"] == "playwright_exited"
    assert result["structuredContent"]["tool"] == "browser_evaluate"
    snap = await a.tool("browser_snapshot")
    assert not snap["isError"] and "add A" in snap["text"], "and the session works again right after"


async def test_browser_killed_is_revived(browser_rig):
    rig = browser_rig
    a = await rig.client("agent-a")
    await a.tool("browser_navigate", {"url": page("A")})
    before = await windows.debugger_url(CDP_PORT)

    rig.runtime.kill_browser()
    nav = await a.tool("browser_navigate", {"url": page("A2")})  # idempotent: goes through
    assert not nav["isError"] and "A2:0" in nav["text"], nav["text"]
    after = await windows.debugger_url(CDP_PORT)
    assert after and after != before, "a new browser is running"
    assert titles(await browser_pages(), rig.owned(a)) == ["A2:0"], "old windows are forgotten, the new one is A's"

    # Killed in the middle of an action: revived, but the action is not repeated.
    acting = asyncio.create_task(a.tool("browser_evaluate", {
        "function": "() => new Promise(r => setTimeout(() => r(1), 5000))"}))
    await asyncio.sleep(1.5)
    rig.runtime.kill_browser()
    result = await acting
    assert result["code"] == "not_retried", result["text"]
    assert await windows.debugger_url(CDP_PORT), "the box is up again"
    assert not (await a.tool("browser_navigate", {"url": page("A3")}))["isError"]

    # Restarted behind our back between calls: Playwright is relaunched before the next call.
    child = await child_of(rig, a)
    rig.runtime.kill_browser()
    await rig.runtime.ensure_up(rig.box)
    snap = await a.tool("browser_snapshot")
    assert not snap["isError"], snap["text"]
    assert await child_of(rig, a) != child

    revive = await a.tool("box_revive")
    assert not revive["isError"] and revive["structuredContent"]["browser_up"]


async def test_revive_failure_is_reported(browser_rig):
    rig = browser_rig
    a = await rig.client("agent-a")
    await a.tool("browser_navigate", {"url": page("A")})
    rig.runtime.fail_revive = True
    try:
        acting = asyncio.create_task(a.tool("browser_wait_for", {"time": 4}))
        await asyncio.sleep(1.5)
        os.kill(await child_of(rig, a), signal.SIGKILL)
        assert (await acting)["code"] == "revive_failed"
        assert (await a.tool("box_revive"))["code"] == "revive_failed"
    finally:
        rig.runtime.fail_revive = False
    assert not (await a.tool("browser_snapshot"))["isError"]


async def test_a_call_over_the_timeout_is_cut(browser_rig, monkeypatch):
    rig = browser_rig
    a = await rig.client("agent-a")
    await a.tool("browser_navigate", {"url": page("A")})
    child = await child_of(rig, a)
    monkeypatch.setattr(session_mod, "CALL_TIMEOUT_S", 2.0)
    started = time.time()
    result = await a.tool("browser_wait_for", {"time": 20})
    assert result["code"] == "call_timeout" and time.time() - started < 10
    assert child not in child_pids(), "the stuck Playwright was stopped"
    monkeypatch.undo()
    assert not (await a.tool("browser_snapshot"))["isError"], "and the next call starts a new one"


async def test_cancelled_request_stops_waiting(browser_rig):
    rig = browser_rig
    a = await rig.client("agent-a")
    await a.tool("browser_navigate", {"url": page("A")})
    a._ids += 1
    call_id = a._ids
    body = {"jsonrpc": "2.0", "id": call_id, "method": "tools/call",
            "params": {"name": "browser_wait_for", "arguments": {"time": 30}}}

    async def post():
        async with rig.http.post(a.url, json=body, headers=a.headers()) as r:
            return await McpClient.read(r)

    pending = asyncio.create_task(post())
    assert await until(lambda: call_id in rig.session(a).calls)
    await a.post("notifications/cancelled", {"requestId": call_id}, notification=True)
    reply = await asyncio.wait_for(pending, 5)
    assert reply["result"]["isError"] and '"cancelled"' in reply["result"]["content"][0]["text"]


# ---------------------------------------------------------------------- real mouse and keyboard

async def test_screen_tools_use_the_real_mouse_and_keyboard(browser_rig):
    rig = browser_rig
    a, b = await rig.client("agent-a"), await rig.client("agent-b")
    form = ("data:text/html,<meta charset=utf-8><title>empty</title><body style='margin:0'>"
            "<input style='position:fixed;left:0;top:0;width:100vw;height:100vh;font-size:40px' "
            "oninput='document.title=this.value' onkeydown=\"if(event.key=='Enter')document.title+='!'\">"
            "<div style='height:5000px'></div>")
    await b.tool("browser_navigate", {"url": page("B")})  # opened first, so A's window ends up on top
    await a.tool("browser_navigate", {"url": form})

    shot = await a.tool("screen_capture")
    assert not shot["isError"], shot["text"]
    image = next(c for c in shot["content"] if c["type"] == "image")
    png = base64.b64decode(image["data"])
    assert image["mimeType"] == "image/png" and png.startswith(b"\x89PNG") and len(png) > 2000
    assert shot["structuredContent"]["width"] == 1280 and shot["structuredContent"]["height"] == 800
    focus = rig.state.focus()
    assert focus["session"] == a.public_id() and focus["implicit"]
    assert 0 < focus["until"] - time.time() <= 5, "the screen was A's for the call; only a short grace is left"
    assert (rig.runtime.top_window() or "").startswith("empty"), "its window was raised for the capture"

    assert not (await a.tool("screen_click", {"x": 500, "y": 400}))["isError"]
    assert not (await a.tool("screen_type", {"text": "hello trumanbox"}))["isError"]

    async def title() -> str:
        return titles(await browser_pages(), rig.owned(a))[0]

    async def typed() -> bool:
        return await title() == "hello trumanbox"

    assert await until(typed), await title()
    assert not (await a.tool("screen_key", {"keys": "Return"}))["isError"]

    async def entered() -> bool:
        return await title() == "hello trumanbox!"

    assert await until(entered), await title()
    assert not (await a.tool("screen_scroll", {"direction": "down", "amount": 2}))["isError"]

    # Another session does not get focus_held: its call waits out A's grace, then acts on ITS window.
    started = time.time()
    assert not (await b.tool("screen_click", {"x": 500, "y": 400}))["isError"]
    assert time.time() - started < 8, "it waited for seconds, not for minutes"
    assert (rig.runtime.top_window() or "").startswith("B:"), "B's window was raised before B's click"
    assert not (await b.tool("screen_key", {"keys": "x"}))["isError"]
    assert await title() == "hello trumanbox!", "B's mouse and keyboard never landed on A's page"
    assert rig.state.focus()["session"] == b.public_id()

    # And back: A's next call raises A's window again and types into A's page.
    assert not (await a.tool("screen_type", {"text": " again"}))["isError"]
    assert (rig.runtime.top_window() or "").startswith("hello"), "A's window is on top for A's call"

    async def typed_again() -> bool:
        return await title() == "hello trumanbox again"

    assert await until(typed_again), await title()
    assert (await a.tool("screen_click", {"x": "left"}))["code"] == "invalid_arguments"
    assert (await a.tool("screen_scroll", {"direction": "sideways"}))["code"] == "invalid_arguments"

    # Two sessions calling at the same moment both get served, one after the other.
    both = await asyncio.gather(a.tool("screen_capture"), b.tool("screen_capture"))
    assert not both[0]["isError"] and not both[1]["isError"], (both[0]["text"][:200], both[1]["text"][:200])

    # An explicit hold is still a long one: the other session is told so at once, and the holder's own
    # screen_* calls do not cut it short.
    held = (await a.tool("box_focus", {"action": "acquire"}))["structuredContent"]["focus_until"]
    assert not (await a.tool("screen_capture"))["isError"]
    assert rig.state.focus()["until"] == held and "implicit" not in rig.state.focus()
    started = time.time()
    assert (await b.tool("screen_click", {"x": 500, "y": 400}))["code"] == "focus_held"
    assert time.time() - started < 2, "no waiting for a hold that lasts minutes"
    assert await title() == "hello trumanbox again"

    await a.tool("box_focus", {"action": "release"})
    assert not (await b.tool("screen_capture"))["isError"]
    assert (rig.runtime.top_window() or "").startswith("B:"), "now B's window is the one on screen"


# ---------------------------------------------------------------------- the single endpoint (/mcp)

HUB_URL = f"http://127.0.0.1:{HTTP_PORT}/mcp"


async def test_the_single_endpoint_drives_a_box_by_name(browser_rig):
    """A session of ``/mcp`` works in the box it names, in windows of its own, beside a box session."""
    rig = browser_rig
    hub, direct = McpClient(rig.http, "hub-agent", HUB_URL), await rig.client("box-agent")
    await hub.initialize()
    try:
        assert not rig.gateway.list_sessions(BOX)[1:], "connecting to /mcp opens nothing in the box"
        ra, rb = await asyncio.gather(hub.tool("browser_navigate", {"box": BOX, "url": page("H")}),
                                      direct.tool("browser_navigate", {"url": page("D")}))
        assert not ra["isError"] and not rb["isError"], (ra["text"], rb["text"])
        assert "H:0" in ra["text"] and "D:0" not in ra["text"], "the box argument is taken out before Playwright"
        inner = rig.gateway.hubs[hub.session_id].inner[BOX]
        mine, theirs = rig.state.owned_by(inner.id), rig.owned(direct)
        pages = await browser_pages()
        assert len(mine) == 1 and len(theirs) == 1 and mine != theirs
        assert pages[next(iter(mine))]["window"] != pages[next(iter(theirs))]["window"]

        snap = await hub.tool("browser_snapshot", {"box": BOX})
        assert "add H" in snap["text"] and "add D" not in snap["text"]
        click = await hub.tool("browser_click", {"box": BOX, "element": "add H", "target": ref(snap["text"], "add H")})
        assert not click["isError"], click["text"]
        assert titles(await browser_pages(), mine) == ["H:1"] and titles(await browser_pages(), theirs) == ["D:0"]

        info = (await hub.tool("box_info", {"box": BOX}))["structuredContent"]
        assert info["my_windows"] == 1 and info["state"] == "running" and info["session"] == inner.id
        assert [o["client"] for o in info["other_sessions"]] == ["box-agent 1"]
        shot = await hub.tool("screen_capture", {"box": BOX})
        assert not shot["isError"] and any(c.get("type") == "image" for c in shot["content"])
        assert rig.runtime.top_window() == "H:1", "a screen call puts this session's own window on top"

        wrong = await hub.tool("browser_snapshot", {"box": "nope"})
        assert wrong["code"] == "unknown_box" and BOX in wrong["text"]
        assert (await hub.tool("browser_snapshot"))["code"] == "invalid_arguments"

        released = (await hub.tool("box_release"))["structuredContent"]
        assert released == {"closed_windows": 1, "boxes": {BOX: 1}, "message": released["message"]}
        left = await browser_pages()
        assert not mine & set(left) and theirs <= set(left), "only its own windows were closed"
        assert [s["client"] for s in rig.gateway.list_sessions(BOX)] == ["box-agent 1"], \
            "after box_release nothing of that client lingers in the box"
        assert await until(lambda: len(child_pids()) == 1), "its Playwright process went with it"
        again = await hub.tool("browser_navigate", {"box": BOX, "url": page("H2")})
        assert "H2:0" in again["text"], "the next call simply opens a new session there"
    finally:
        assert await hub.delete() == 200
    assert [s["client"] for s in rig.gateway.list_sessions(BOX)] == ["box-agent 1"], "DELETE ends it in every box"
    assert not rig.gateway.hubs


async def test_two_sessions_of_the_single_endpoint_do_not_see_each_other(browser_rig):
    rig = browser_rig
    a, b = McpClient(rig.http, "hub-a", HUB_URL), McpClient(rig.http, "hub-b", HUB_URL)
    await a.initialize(), await b.initialize()
    try:
        ra, rb = await asyncio.gather(a.tool("browser_navigate", {"box": BOX, "url": page("HA")}),
                                      b.tool("browser_navigate", {"box": BOX, "url": page("HB")}))
        assert "HA:0" in ra["text"] and "HB:0" in rb["text"]
        ta = await a.tool("browser_tabs", {"box": BOX, "action": "list"})
        assert "HA:0" in ta["text"] and "HB:0" not in ta["text"]
        assert not (await a.tool("box_focus", {"box": BOX, "action": "acquire"}))["isError"]
        assert (await b.tool("box_focus", {"box": BOX, "action": "acquire"}))["code"] == "focus_held"
        assert not (await b.tool("browser_snapshot", {"box": BOX}))["isError"], "browser tools do not need the screen"
        boxes = (await b.tool("boxes_list"))["structuredContent"]["boxes"]
        assert boxes[0]["state"] == "running" and "hub-a 1" in boxes[0]["screen"]
        assert sorted((s["client"], s["windows"], s["yours"]) for s in boxes[0]["sessions"]) == [
            ("hub-a 1", 1, False), ("hub-b 1", 1, True)]
    finally:
        assert await a.delete() == 200 and await b.delete() == 200
    assert not rig.gateway.list_sessions(BOX)


# ---------------------------------------------------------------------- tabs and sign-ins

async def test_tabs_say_whose_they_are_and_too_many_are_pointed_out(browser_rig, monkeypatch):
    rig = browser_rig
    monkeypatch.setattr(tools, "TAB_SOFT_CAP", 2)
    a, b = await rig.client("agent-a"), await rig.client("agent-b")
    await asyncio.gather(a.tool("browser_navigate", {"url": page("TA")}), b.tool("browser_navigate", {"url": page("TB")}))
    again = await a.tool("browser_navigate", {"url": page("TA2")})
    assert "TA2:0" in again["text"] and len(rig.owned(a)) == 1, "navigating reuses the current tab"
    listed = await a.tool("browser_tabs", {"action": "list"})
    assert listed["text"].startswith(f"Your tabs in box '{BOX}': 1.") and "(current)" in listed["text"]
    assert "TB" not in listed["text"]

    await a.tool("browser_tabs", {"action": "new", "url": page("TA3")})
    third = await a.tool("browser_tabs", {"action": "new", "url": page("TA4")})
    assert len(rig.owned(a)) == 3 and "you have 3 tabs open" in third["text"]
    assert "tabs open" not in (await a.tool("browser_snapshot"))["text"], "said once, not on every call"
    assert "tabs open" not in (await b.tool("browser_snapshot"))["text"], "only to the session that has them"
    closed = await a.tool("box_release")
    assert closed["structuredContent"]["closed_windows"] == 3 and not rig.owned(a)
    assert len(rig.owned(b)) == 1, "box_release closes only this session's tabs"


async def test_the_sign_in_check_reads_a_running_browser_over_cdp(browser_rig):
    rig = browser_rig
    now = time.time()
    jar = [{"name": "SID", "value": "x", "domain": ".google.com", "path": "/", "expires": now + 30 * 86400},
           {"name": "li_at", "value": "x", "domain": ".linkedin.com", "path": "/", "expires": now + 6 * 3600},
           {"name": "logged_in", "value": "no", "domain": ".github.com", "path": "/", "expires": now + 86400}]
    async with windows.Cdp(CDP_PORT) as cdp:
        await cdp.call("Storage.setCookies", {"cookies": jar})
    try:
        memory.update(rig.box, sites=["mail.google.com", "linkedin.com", "github.com", "notion.so"])
        data = await logins.check(rig.box, force=True)
        assert data["logins"]["source"] == "browser"
        assert [(x["site"], x["state"]) for x in logins.report(data)] == [
            ("mail.google.com", "ok"), ("linkedin.com", "expiring"), ("github.com", "signed_out"), ("notion.so", "signed_out")]
        assert "google.com" in [x["site"] for x in data["logins"]["seen"]], "a known sign-in the person made is learned"
        client = await rig.client("agent-c")
        info = (await client.tool("box_info"))["structuredContent"]
        assert [x["state"] for x in info["logins"]] == ["ok", "expiring", "signed_out", "signed_out"]
        assert [s["site"] for s in info["seen_sites"]] == ["google.com", "linkedin.com"]
    finally:
        async with windows.Cdp(CDP_PORT) as cdp:
            await cdp.call("Storage.clearCookies")
        memory.save(rig.box, {"notes": "", "sites": [], "visits": {}, "logins": None})


async def test_the_pace_argument_never_reaches_playwright(browser_rig, monkeypatch):
    """A natural-pace box, real Playwright: the per-call ``pace`` is taken out, and the pauses happen."""
    import time
    monkeypatch.delenv("TRUMANBOX_PACE", raising=False)
    a = await browser_rig.client("agent-a")
    listed = {t["name"]: t for t in (await a.post("tools/list"))[1]["result"]["tools"]}
    for name in ("browser_navigate", "browser_click", "browser_type"):
        assert "pace" in listed[name]["inputSchema"]["properties"], name
    first = await a.tool("browser_navigate", {"url": page("P"), "pace": "natural"})
    assert not first["isError"], first["text"]
    started = time.monotonic()  # the gap counts from the first one's start, so this measures at least gap - load
    first = await a.tool("browser_navigate", {"url": page("P2")})
    assert not first["isError"], first["text"]
    again = await a.tool("browser_navigate", {"url": page("Q")})  # right after: the box's natural gap
    assert not again["isError"], again["text"]
    assert time.monotonic() - started >= 1.4  # P2 to Q: at least one whole gap
    snap = (await a.tool("browser_snapshot"))["text"]
    found = __import__("re").search(r'"add Q"[^\n]*\[ref=(\w+)\]', snap)  # after a navigation refs read f1e2
    assert found, snap
    button = found.group(1)
    clicked = await a.tool("browser_click", {"target": button, "element": "add Q", "pace": "fast"})
    assert not clicked["isError"], clicked["text"]
    assert (await a.tool("browser_click", {"target": button, "pace": "slow"}))["code"] == "invalid_arguments"
    assert (await a.tool("screen_type", {"text": "x", "pace": "natural"}))["code"] in (None, "focus_held")
    assert browser_rig.runtime.type_delays[-1] is not None and browser_rig.runtime.type_delays[-1] >= 30


# ---------------------------------------------------------------------- tokens (lean.py)

async def test_snapshots_are_compact_and_screenshots_small_by_default(browser_rig):
    rig = browser_rig
    a = await rig.client("lean")
    rows = "".join(f"<li><a href='%23{i}'>Row {i}</a></li>" for i in range(200))
    long = ("data:text/html,<meta charset=utf-8><title>long</title><h1>Top</h1>"
            "<button onclick=\"this.textContent='Clicked'\">Press</button><ul style='font-size:30px'>" + rows
            + "</ul><h2>Bottom</h2>")
    assert not (await a.tool("browser_navigate", {"url": long}))["isError"]
    snap = await a.tool("browser_snapshot")
    assert "Compact snapshot:" in snap["text"] and '"Row 0"' in snap["text"] and '"Row 150"' not in snap["text"]
    assert 'heading "Bottom"' in snap["text"], "headings outside the view stay, as an outline"
    full = await a.tool("browser_snapshot", {"full": True})
    assert '"Row 150"' in full["text"] and len(full["text"]) > 3 * len(snap["text"])

    clicked = await a.tool("browser_click", {"target": ref(snap["text"], "Press"), "element": "Press"})
    assert "What changed on the page" in clicked["text"] and 'button "Clicked"' in clicked["text"], clicked["text"]
    same = await a.tool("browser_snapshot", {"changes": True})
    assert "No changes since your last snapshot" in same["text"]

    shot = await a.tool("browser_take_screenshot")
    image = next(c for c in shot["content"] if c["type"] == "image")
    assert image["mimeType"] == "image/jpeg" and "JPEG" in shot["text"]
    part = await a.tool("browser_take_screenshot", {"region": {"x": 0, "y": 0, "width": 200, "height": 100}})
    data = base64.b64decode(next(c for c in part["content"] if c["type"] == "image")["data"])
    from trumanbox.mcp import lean
    assert lean.image_size(data) == (200, 100)
    high = await a.tool("browser_take_screenshot", {"quality": "high"})
    assert next(c for c in high["content"] if c["type"] == "image")["mimeType"] == "image/png"
    await a.tool("box_release")


# ---------------------------------------------------------------------- lanes (subagents of one session)

async def test_two_lanes_of_one_session_keep_their_own_tabs(browser_rig):
    """Subagents share their client's MCP session: with a lane each, they get their own tabs and active tab."""
    rig = browser_rig
    a = await rig.client("agent-a")
    listed = {t["name"]: t for t in (await a.post("tools/list"))[1]["result"]["tools"]}
    assert all("lane" in t["inputSchema"]["properties"] for n, t in listed.items() if n.startswith("browser_"))
    assert "lane" in listed["box_release"]["inputSchema"]["properties"]

    base = await a.tool("browser_navigate", {"url": page("N")})  # no lane: the session itself, as before
    r1, r2 = await asyncio.gather(a.tool("browser_navigate", {"url": page("L1"), "lane": "one"}),
                                  a.tool("browser_navigate", {"url": page("L2"), "lane": "two"}))
    assert not base["isError"] and not r1["isError"] and not r2["isError"], (base["text"], r1["text"], r2["text"])
    assert "L1:0" in r1["text"] and "L2:0" in r2["text"], "lane never reaches Playwright as an argument"
    parent = rig.session(a)
    one, two = parent.lanes["one"], parent.lanes["two"]
    w0, w1, w2 = rig.owned(a), rig.state.owned_by(one.id), rig.state.owned_by(two.id)
    assert len(w0) == len(w1) == len(w2) == 1 and not (w0 & w1 or w0 & w2 or w1 & w2)
    assert len(child_pids()) == 3, "one Playwright per lane"

    # Navigating in one lane does not move the other's active tab.
    moved = await a.tool("browser_navigate", {"url": page("L1b"), "lane": "one"})
    assert "L1b:0" in moved["text"]
    s2 = await a.tool("browser_snapshot", {"lane": "two"})
    s0 = await a.tool("browser_snapshot")
    assert "add L2" in s2["text"] and "L1" not in s2["text"] and "add N" in s0["text"] and "L1" not in s0["text"]
    click = await a.tool("browser_click", {"element": "add L2", "target": ref(s2["text"], "add L2"), "lane": "two"})
    assert not click["isError"], click["text"]
    pages = await browser_pages()
    assert titles(pages, w2) == ["L2:1"] and titles(pages, rig.state.owned_by(one.id)) == ["L1b:0"]
    assert titles(pages, w0) == ["N:0"]
    tabs = await a.tool("browser_tabs", {"action": "list", "lane": "one"})
    assert "L1b" in tabs["text"] and "L2" not in tabs["text"] and "- 1:" not in tabs["text"]

    info = (await a.tool("box_info"))["structuredContent"]
    assert info["my_windows"] == 3 and info["my_lanes"] == {"one": 1, "two": 1} and not info["other_sessions"]
    listed = {s["id"]: s for s in mcp.sessions(BOX)}
    assert listed[one.id]["lane"] == "one" and listed[one.id]["parent"] == parent.id

    # Releasing one lane leaves the other lane and the session's own window open.
    released = (await a.tool("box_release", {"lane": "one"}))["structuredContent"]
    assert released["closed_windows"] == 1 and released["lane"] == "one"
    live = set(await browser_pages())
    assert not (rig.state.owned_by(one.id) & live) and w2 <= live and w0 <= live and one.closed
    assert "add L2" in (await a.tool("browser_snapshot", {"lane": "two"}))["text"]
    again = await a.tool("browser_navigate", {"url": page("L1c"), "lane": "one"})
    assert "L1c:0" in again["text"] and parent.lanes["one"] is not one, "the lane opens again on its next call"

    # Without a lane, box_release closes everything of the session, lanes included (as before lanes).
    released = (await a.tool("box_release"))["structuredContent"]
    assert released["closed_windows"] == 3
    assert not parent.lanes and not rig.owned(a) and [s["id"] for s in mcp.sessions(BOX)] == [parent.id]
    assert (await a.tool("browser_navigate", {"url": page("X"), "lane": 5}))["code"] == "invalid_arguments"


async def test_a_popup_belongs_to_its_openers_lane(browser_rig):
    rig = browser_rig
    a = await rig.client("agent-a")
    await asyncio.gather(a.tool("browser_navigate", {"url": page("A"), "lane": "pop"}),
                         a.tool("browser_navigate", {"url": page("B"), "lane": "other"}))
    snap = await a.tool("browser_snapshot", {"lane": "pop"})
    click = await a.tool("browser_click", {"element": "popup A", "target": ref(snap["text"], "popup A"), "lane": "pop"})
    assert not click["isError"], click["text"]
    lane = rig.session(a).lanes["pop"]
    assert await until(lambda: len(rig.state.owned_by(lane.id)) == 2), "the popup joins the opener's lane"
    assert len(rig.state.owned_by(rig.session(a).lanes["other"].id)) == 1 and not rig.owned(a)
    other = await a.tool("browser_tabs", {"action": "list", "lane": "other"})
    assert "popup-A" not in other["text"]


async def test_lanes_on_the_single_endpoint(browser_rig):
    rig = browser_rig
    hub = McpClient(rig.http, "hub-lanes", HUB_URL)
    await hub.initialize()
    try:
        r1, r2 = await asyncio.gather(hub.tool("browser_navigate", {"box": BOX, "url": page("H1"), "lane": "x"}),
                                      hub.tool("browser_navigate", {"box": BOX, "url": page("H2"), "lane": "y"}))
        assert "H1:0" in r1["text"] and "H2:0" in r2["text"]
        inner = rig.gateway.hubs[hub.session_id].inner[BOX]
        assert set(inner.lanes) == {"x", "y"}
        sx = await hub.tool("browser_snapshot", {"box": BOX, "lane": "x"})
        assert "add H1" in sx["text"] and "H2" not in sx["text"]
        boxes = (await hub.tool("boxes_list"))["structuredContent"]["boxes"]
        mine = [s for s in boxes[0]["sessions"] if s["yours"]]
        assert sorted(s.get("lane") or "" for s in mine) == ["", "x", "y"]
        released = (await hub.tool("box_release", {"lane": "x"}))["structuredContent"]
        assert released["boxes"] == {BOX: 1} and released["lane"] == "x" and set(inner.lanes) == {"y"}
        assert "add H2" in (await hub.tool("browser_snapshot", {"box": BOX, "lane": "y"}))["text"]
    finally:
        assert await hub.delete() == 200
    assert not rig.gateway.list_sessions(BOX), "ending the session ends its lanes"


async def test_box_view_shows_the_window_of_a_lane_and_keeps_it_on_top_while_it_waits(browser_rig, monkeypatch):
    """What went wrong on 2026-12-17: an agent signed in from a lane, asked for the person, and was told it had no
    window; meanwhile another agent kept opening windows in the same box."""
    rig = browser_rig
    a, c = await rig.client("agent-a"), await rig.client("agent-c")
    listed = {t["name"]: t for t in (await a.post("tools/list"))[1]["result"]["tools"]}
    assert all("lane" in listed[n]["inputSchema"]["properties"] for n in
               ("box_view", "box_focus", "screen_capture", "screen_click", "screen_type", "screen_key", "screen_scroll"))
    await a.tool("browser_navigate", {"url": page("LOGIN"), "lane": "login"})
    await a.tool("browser_navigate", {"url": page("OTHER"), "lane": "other"})
    await c.tool("browser_navigate", {"url": page("C")})
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("C:"))

    # No window of its own: the lane used last stands in, and no warning is due.
    view = await a.tool("box_view")
    assert not view["isError"] and "warning" not in view["structuredContent"], view["text"]
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("OTHER:"))
    # Named, the lane decides.
    view = await a.tool("box_view", {"ask": "takeover", "question": "Sign in, please", "lane": "login"})
    assert not view["isError"] and "warning" not in view["structuredContent"], view["text"]
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("LOGIN:"))
    assert (await a.tool("box_view", {"lane": "nope"}))["code"] == "unknown_lane"
    assert (await a.tool("box_view", {"lane": 7}))["code"] == "invalid_arguments"

    # The hold's minutes run out; the request is still unanswered, so the screen is still A's.
    rig.state.focus()["until"] = time.time() - 1
    assert (await c.tool("box_focus", {"action": "acquire"}))["code"] == "focus_held"
    assert not (await c.tool("browser_tabs", {"action": "new", "url": page("C2")}))["isError"]
    await asyncio.sleep(0.8)
    assert (rig.runtime.top_window() or "").startswith("LOGIN:"), "C opens a window and the one A showed stays on top"
    # A lane of the waiting session is not ended for being idle: the person may be typing in its window.
    parent = rig.session(a)
    assert "waits for the person" in (rig.gateway.keep_open(parent.lanes["login"]) or "")

    # Answered: the hold ends with its time, and the screen is free again.
    handoff.answer(view["structuredContent"]["handoff_id"], "done")
    rig.state.focus()["until"] = time.time() - 1
    assert not (await c.tool("box_focus", {"action": "acquire"}))["isError"]
    assert rig.gateway.keep_open(parent.lanes["login"]) is None

    # screen_* take a lane the same way.
    await c.tool("box_focus", {"action": "release"})
    assert not (await a.tool("screen_capture", {"lane": "other"}))["isError"]
    assert (rig.runtime.top_window() or "").startswith("OTHER:")


async def test_a_handoff_wait_ends_when_the_persons_page_moves_on(browser_rig, monkeypatch):
    """The person signs in on the page the agent left and says so in the chat, or just leaves, without tapping
    Done (seen live: an agent held for minutes on a sign-in that was over). A wait that sees that page settle
    somewhere else comes back, still pending, and says where, without the query string."""
    from trumanbox.mcp import tools
    rig = browser_rig
    a = await rig.client("agent-a")
    base = f"http://127.0.0.1:{HTTP_PORT}"
    await a.tool("browser_navigate", {"url": base + "/login?step=1"})
    view = await a.tool("box_view", {"ask": "takeover", "question": "Sign in"})
    assert not view["isError"], view["text"]
    hid = view["structuredContent"]["handoff_id"]
    monkeypatch.setattr(tools, "HANDOFF_PAGE_STEP_S", 0.2)
    monkeypatch.setattr(tools, "HANDOFF_WAIT_STEP_S", 0.2)

    still = (await a.tool("box_handoff_status", {"id": hid, "wait": 1}))["structuredContent"]
    assert still["status"] == "pending" and "page_moved_to" not in still, "the page is where the agent left it"

    await a.tool("browser_navigate", {"url": base + "/home?session=secret"})  # what the person's sign-in does
    began = time.monotonic()
    moved = await a.tool("box_handoff_status", {"id": hid, "wait": 30})
    data = moved["structuredContent"]
    assert data["status"] == "pending" and data["page_moved_to"] == base + "/home", moved["text"]
    assert "secret" not in moved["text"] and time.monotonic() - began < 10

    again = (await a.tool("box_handoff_status", {"id": hid, "wait": 1}))["structuredContent"]
    assert again["status"] == "pending" and "page_moved_to" not in again, "said once per place"

    handoff.answer(hid, "done")
    done = (await a.tool("box_handoff_status", {"id": hid, "wait": 1}))["structuredContent"]
    assert done["status"] == "done" and hid not in tools._handoff_pages
