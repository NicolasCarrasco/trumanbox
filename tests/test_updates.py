"""A newer release, as the panel's browser saw it on GitHub, reaches agents too: ``PUT /api/update-seen`` (the
panel's only), ``<data>/update.json``, and one line per MCP session on its first boxes_list or box_info."""
from __future__ import annotations

import json

import pytest

from trumanbox import settings, updates
from trumanbox.mcp import tools

from test_api import client, do_setup, anonymous, bearer, fake  # noqa: F401
from test_mcp_hub import Hub, WORK, http, setup  # noqa: F401

URL = "https://github.com/NicolasCarrasco/trumanbox/releases/tag/v99.0.0"
NEWER = {"version": "99.0.0", "url": URL}


@pytest.mark.asyncio
async def test_only_the_panel_reports_what_it_saw(client):  # noqa: F811
    await do_setup(client)
    assert (await client.put("/api/update-seen", json=NEWER)).status == 200
    assert updates.seen() == NEWER
    r = await client.post("/api/tokens", json={"boxes": ["work"]})
    scoped = {"Authorization": f"Bearer {(await r.json())['token']}"}
    other = {"version": "98.0.0", "url": URL}
    async with await anonymous(client) as anon:
        assert (await anon.put("/api/update-seen", json=other)).status == 401
        assert (await anon.put("/api/update-seen", json=other, headers=bearer())).status == 401
        assert (await anon.put("/api/update-seen", json=other, headers=scoped)).status == 401
    evil = {"Origin": "http://evil.example"}
    assert (await client.put("/api/update-seen", json=other, headers=evil)).status == 403
    assert updates.seen() == NEWER, "nobody but the panel changes it"


@pytest.mark.asyncio
async def test_what_is_reported_is_checked(client):  # noqa: F811
    await do_setup(client)
    for body in ({"version": "1.2", "url": URL}, {"version": "1.2.3-rc1", "url": URL},
                 {"version": " 1.2.3", "url": URL}, {"version": 123, "url": URL},
                 {"version": "1.2.3", "url": "https://evil.example/NicolasCarrasco/trumanbox/"},
                 {"version": "1.2.3", "url": "https://github.com/NicolasCarrasco/trumanboxx/releases"},
                 {"version": "1.2.3", "url": "http://github.com/NicolasCarrasco/trumanbox/releases"},
                 {"version": "1.2.3", "url": URL + " x"}, {"version": "1.2.3"}, {}):
        assert (await client.put("/api/update-seen", json=body)).status == 400, body
    assert (await client.put("/api/update-seen", data="nope")).status == 400
    assert updates.seen() is None


@pytest.mark.asyncio
async def test_it_survives_a_restart_and_respects_update_check(client):  # noqa: F811
    await do_setup(client)
    assert (await (await client.put("/api/update-seen", json=NEWER)).json())["stored"] is True
    updates._cache = None  # a new process reads the file
    assert updates.seen() == NEWER and updates.pending() == NEWER
    assert json.loads((updates._path()).read_text()) == NEWER
    assert updates.pending(current="99.0.0") is None and updates.pending(current="100.0.0") is None
    assert updates.pending(current="98.9.9") == NEWER

    settings.set_value("update_check", False)
    assert updates.pending() is None, "update_check off: agents hear nothing"
    r = await client.put("/api/update-seen", json={"version": "99.1.0", "url": URL})
    assert r.status == 200 and (await r.json())["stored"] is False
    assert updates.seen() == NEWER, "nor is anything kept"


async def _report(http, body):
    login = await http.post("/api/login", json={"password": __import__("test_api").ADMIN})
    assert login.status == 200
    assert (await http.put("/api/update-seen", json=body)).status == 200


def _texts(result: dict) -> list[str]:
    return [c["text"] for c in result["content"] if c.get("type") == "text"]


@pytest.mark.asyncio
async def test_each_agent_session_hears_it_once(http):  # noqa: F811
    await setup(http, WORK)
    await _report(http, NEWER)
    line = tools.UPDATE_NOTICE.format(version="99.0.0")
    c = Hub(http)
    await c.initialize()
    listed = await c.tool("boxes_list")
    assert listed["data"]["update"] == NEWER
    assert _texts(listed)[-1] == line and "never run the installer" in line
    again = await c.tool("boxes_list")
    assert again["data"]["update"] == NEWER, "the field stays"
    assert line not in _texts(again), "the line is said once per session"
    assert line not in _texts(await c.tool("box_info", {"box": "work"}))

    d = Hub(http, "another")  # a new session hears it again, on box_info first
    await d.initialize()
    assert _texts(await d.tool("box_info", {"box": "work"}))[-1] == line
    assert line not in _texts(await d.tool("boxes_list"))

    one = Hub(http, "one-box", path="/mcp/work")  # the per-box endpoint too
    await one.initialize()
    assert _texts(await one.tool("box_info"))[-1] == line
    assert line not in _texts(await one.tool("box_info"))
    for x in (c, d, one):
        assert await x.delete() == 200


@pytest.mark.asyncio
async def test_no_word_when_not_newer_or_update_check_is_off(http):  # noqa: F811
    await setup(http, WORK)
    await _report(http, {"version": "0.0.1", "url": URL})
    c = Hub(http)
    await c.initialize()
    listed = await c.tool("boxes_list")
    assert "update" not in listed["data"] and not any("newer TrumanBox" in t for t in _texts(listed))

    await _report(http, NEWER)
    settings.set_value("update_check", False)
    d = Hub(http, "another")
    await d.initialize()
    listed = await d.tool("boxes_list")
    assert "update" not in listed["data"] and not any("newer TrumanBox" in t for t in _texts(listed))
    assert not any("newer TrumanBox" in t for t in _texts(await d.tool("box_info", {"box": "work"})))
    for x in (c, d):
        assert await x.delete() == 200
