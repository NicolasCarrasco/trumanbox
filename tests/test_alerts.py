"""Sensitive actions (trumanbox/alerts.py): recorded per box, shown to the person, never blocking."""
from __future__ import annotations

import json
import time

import pytest
from aiohttp import ClientSession, CookieJar

from trumanbox import alerts, vault
from trumanbox.mcp import tools

from test_api import bearer, client, do_setup, fake  # noqa: F401
from test_vault import VALUE, data  # noqa: F401


def test_events_are_bounded_and_hold_no_value(data, monkeypatch):  # noqa: F811
    monkeypatch.setattr(alerts, "KEEP", 5)
    for i in range(8):
        alerts.record("work", "secret_filled", secret=f"s{i}", origin="https://app.example.com", who="agent (session 1)")
    got = alerts.recent("work", 50)
    assert [e["secret"] for e in got] == ["s7", "s6", "s5", "s4", "s3"], "newest first, last KEEP kept"
    assert alerts.recent("shop") == []
    alerts.forget("work")
    assert alerts.recent("work") == []


class _Session:
    def __init__(self):
        from trumanbox import config
        self.box = config.load().boxes["work"]
        self.who = "Claude Code (session ab12)"
        self.last_fill = {"at": time.time(), "secret": "rut", "origin": "https://app.example.com"}


def test_a_submit_right_after_a_fill_is_recorded_once(data):  # noqa: F811
    s = _Session()
    tools._submit_after_fill(s, "browser_press_key", {"key": "Tab"}, {"isError": False})
    tools._submit_after_fill(s, "browser_snapshot", {}, {"isError": False})
    assert alerts.recent("work") == [], "a Tab or a snapshot is not a submit"
    tools._submit_after_fill(s, "browser_press_key", {"key": "Enter"}, {"isError": False})
    tools._submit_after_fill(s, "browser_click", {"target": "e3"}, {"isError": False})
    events = alerts.recent("work")
    assert len(events) == 1 and events[0]["kind"] == "submit_after_fill" and events[0]["secret"] == "rut"
    s.last_fill = {"at": time.time() - alerts.SUBMIT_WINDOW_S - 1, "secret": "rut", "origin": "x"}
    tools._submit_after_fill(s, "browser_click", {"target": "e3"}, {"isError": False})
    assert len(alerts.recent("work")) == 1, "too late to be the same form"


@pytest.mark.asyncio
async def test_the_panel_and_the_viewer_get_them(client):  # noqa: F811
    await do_setup(client, boxes=({"name": "work"},))
    vault.backend().put("work", "rut", VALUE, ["https://app.example.com"])
    alerts.record("work", "secret_filled", secret="rut", origin="https://app.example.com", who="Codex (session 9)")
    state = await (await client.get("/api/state")).json()
    box = state["boxes"][0]
    assert box["alerts"][0]["secret"] == "rut" and VALUE not in json.dumps(state)
    events = await (await client.get("/api/boxes/work/events?limit=10")).json()
    assert events["events"][0]["origin"] == "https://app.example.com"
    async with ClientSession(base_url=str(client.make_url("/")), cookie_jar=CookieJar(unsafe=True)) as anon:
        assert (await anon.get("/api/boxes/work/events", headers=bearer())).status == 401
    assert (await client.delete("/api/boxes/work")).status == 200
    assert alerts.recent("work") == []
