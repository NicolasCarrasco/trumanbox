"""The CDP filter alone, driven with raw CDP (no Playwright): what a session can see and do."""
from __future__ import annotations

import asyncio
import itertools
import json

import aiohttp
import pytest
import pytest_asyncio

from mcp_support import CDP_PORT, browser_pages, browser_rig, page, rig, until  # noqa: F401
from trumanbox.mcp import windows
from trumanbox.mcp.cdp_filter import CdpFilter

pytestmark = pytest.mark.asyncio(loop_scope="module")


class Raw:
    """A CDP client connected through a session's filter, as Playwright would be."""

    def __init__(self, rig, session_id: str):
        self.rig, self.session_id = rig, session_id
        self.filter = CdpFilter(rig.state, session_id, CDP_PORT)
        self.events: list[dict] = []
        self._ids = itertools.count(1)
        self._waiting: dict[int, asyncio.Future] = {}

    async def open(self) -> "Raw":
        self.rig.gateway.by_id[self.session_id] = object()  # make the fake session count as live
        url, self._withdraw = await self.rig.gateway.hub.register(self.filter)
        self.ws = await self.rig.http.ws_connect(url, max_msg_size=0)
        self._reader = asyncio.create_task(self._read())
        await self.call("Target.setDiscoverTargets", {"discover": True})
        return self

    async def _read(self) -> None:
        async for frame in self.ws:
            if frame.type != aiohttp.WSMsgType.TEXT:
                continue
            msg = json.loads(frame.data)
            fut = self._waiting.pop(msg.get("id"), None)
            if fut is not None:
                fut.set_result(msg)
            else:
                self.events.append(msg)

    async def call(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
        i = next(self._ids)
        self._waiting[i] = asyncio.get_running_loop().create_future()
        msg = {"id": i, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        await self.ws.send_str(json.dumps(msg))
        reply = await asyncio.wait_for(self._waiting[i], 10)
        assert "error" not in reply, reply
        return reply.get("result", {})

    def seen(self) -> set[str]:
        """Target ids of pages this client was told about."""
        return {e["params"]["targetInfo"]["targetId"] for e in self.events
                if e.get("method", "").startswith("Target.target") and "targetInfo" in e.get("params", {})
                and e["params"]["targetInfo"]["type"] == "page"}

    async def listed(self) -> set[str]:
        infos = (await self.call("Target.getTargets"))["targetInfos"]
        return {t["targetId"] for t in infos if t["type"] == "page"}

    async def close(self) -> None:
        await self.ws.close()
        self._reader.cancel()
        self._withdraw()
        await windows.close_targets(CDP_PORT, self.rig.state.owned_by(self.session_id))
        self.rig.gateway.by_id.pop(self.session_id, None)
        self.rig.state.drop_session(self.session_id)


@pytest_asyncio.fixture(loop_scope="module")
async def pair(browser_rig):
    a, b = await Raw(browser_rig, "filter-a").open(), await Raw(browser_rig, "filter-b").open()
    try:
        yield browser_rig, a, b
    finally:
        await a.close()
        await b.close()


async def test_own_tabs_are_new_windows_and_invisible_to_others(pair):
    rig, a, b = pair
    before = await browser_pages()
    assert before, "the browser starts with a page nobody owns"
    assert not await a.listed() and not a.seen(), "tabs that existed before are not the session's"

    ta = (await a.call("Target.createTarget", {"url": page("A")}))["targetId"]
    tb = (await b.call("Target.createTarget", {"url": page("B")}))["targetId"]
    assert rig.state.owned_by("filter-a") == {ta} and rig.state.owned_by("filter-b") == {tb}
    pages = await browser_pages()
    assert len({pages[ta]["window"], pages[tb]["window"], *(p["window"] for p in before.values())}) == \
        len(before) + 2, "each created tab got a window of its own"

    assert await a.listed() == {ta} and await b.listed() == {tb}
    await asyncio.sleep(0.5)
    assert a.seen() == {ta} and b.seen() == {tb}, "no event about a foreign tab leaks"
    assert a.filter.last_target == ta


async def test_popup_belongs_to_the_session_that_opened_it(pair):
    rig, a, b = pair
    ta = (await a.call("Target.createTarget", {"url": page("A")}))["targetId"]
    sid = (await a.call("Target.attachToTarget", {"targetId": ta, "flatten": True}))["sessionId"]
    await a.call("Runtime.evaluate", {"expression": "window.open('about:blank#popup', '_blank', 'noopener')",
                                      "userGesture": True}, session=sid)
    owned = await until(lambda: rig.state.owned_by("filter-a") - {ta})
    assert len(owned) == 1, "the popup was adopted through openerId"
    popup = next(iter(owned))
    assert (await browser_pages())[popup]["url"].endswith("#popup")
    assert popup in a.seen() and popup in await a.listed()
    assert popup not in b.seen() and popup not in await b.listed()

    await a.call("Target.closeTarget", {"targetId": popup})
    assert await until(lambda: rig.state.owned_by("filter-a") == {ta}), "a closed tab leaves the registry"


async def test_browser_close_is_swallowed(pair):
    rig, a, b = pair
    identity = await windows.debugger_url(CDP_PORT)
    assert await a.call("Browser.close") == {}
    await asyncio.sleep(1)
    assert await windows.debugger_url(CDP_PORT) == identity, "the browser is everybody's: it stays up"
    assert await a.listed() == set(), "and the connection still works"


async def test_other_sessions_cannot_come_to_front_while_someone_holds_the_screen(pair):
    rig, a, b = pair
    ta = (await a.call("Target.createTarget", {"url": page("A")}))["targetId"]
    tb = (await b.call("Target.createTarget", {"url": page("B")}))["targetId"]
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("B:")), "last opened window is on top"

    rig.state.take_focus("filter-a", "session a", ta, 60, "test")
    await windows.raise_window(CDP_PORT, ta)
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("A:"))

    await b.call("Target.activateTarget", {"targetId": tb})  # answered, never sent
    sid = (await b.call("Target.attachToTarget", {"targetId": tb, "flatten": True}))["sessionId"]
    await b.call("Page.bringToFront", {}, session=sid)
    await b.call("Target.createTarget", {"url": page("B2")})  # a new window, then the holder is raised again
    await asyncio.sleep(0.8)
    assert (rig.runtime.top_window() or "").startswith("A:"), "the focus holder's window stays on top"
    result = await b.call("Runtime.evaluate", {"expression": "document.title", "returnByValue": True}, session=sid)
    assert result["result"]["value"] == "B:0", "the session keeps working through CDP without the screen"

    rig.state.release_focus("filter-a")
    await b.call("Target.activateTarget", {"targetId": tb})
    assert await until(lambda: (rig.runtime.top_window() or "").startswith("B:")), "free screen: it may come up"


async def test_unknown_secret_is_refused(browser_rig):
    await browser_rig.gateway.hub._start()
    url = f"ws://127.0.0.1:{browser_rig.gateway.hub._port}/devtools/browser/guess"
    with pytest.raises(aiohttp.WSServerHandshakeError):
        await browser_rig.http.ws_connect(url)
