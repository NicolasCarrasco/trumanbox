"""Handoffs (trumanbox/handoff.py): an agent asks the person; only the panel session answers; codes never leak."""
from __future__ import annotations

import json
import time

import pytest
from aiohttp import ClientSession, CookieJar

from trumanbox import api, handoff, runtime
from trumanbox.mcp import scrub, tools

from test_api import bearer, client, do_setup, fake  # noqa: F401
from test_vault import data  # noqa: F401

CODE = "482913"


def test_a_request_is_answered_once_and_expires(data, monkeypatch):  # noqa: F811
    item = handoff.create("work", "approve", "Send the invoice?", site="https://app.example.com", who="Codex", session="s1")
    assert item["status"] == "pending" and len(item["id"]) == 10
    assert [r["id"] for r in handoff.pending("work")] == [item["id"]] and handoff.pending("shop") == []
    done = handoff.answer(item["id"], "approved", "  ok,   go  ")
    assert done["status"] == "approved" and done["note"] == "ok, go"
    with pytest.raises(ValueError):
        handoff.answer(item["id"], "denied")
    again = handoff.create("work", "takeover", "x", session="s1")
    newer = handoff.create("work", "takeover", "y", session="s1")
    assert handoff.get(again["id"])["status"] == "expired", "asking again makes the session's earlier request moot"
    real = time.time
    monkeypatch.setattr(handoff.time, "time", lambda: real() + handoff.TTL_S + 5)
    assert handoff.get(newer["id"])["status"] == "expired" and handoff.pending() == []
    assert handoff.create("work", "nonsense")["kind"] == "takeover"


def test_a_code_is_scrubbed_for_a_while_and_never_stored(data, monkeypatch):  # noqa: F811
    handoff.remember_code("work", CODE)
    text = scrub.for_scope(None).result({"content": [{"type": "text", "text": f"field value: {CODE}"}]})
    assert CODE not in json.dumps(text) and "[code]" in json.dumps(text)
    assert CODE not in (handoff._path().read_text() if handoff._path().exists() else "")
    real = time.time
    monkeypatch.setattr(handoff.time, "time", lambda: real() + handoff.CODE_SCRUB_S + 1)
    assert handoff.codes() == []
    assert handoff.clean_code(" 482 913 ") == "482913"
    with pytest.raises(ValueError):
        handoff.clean_code("")


def test_the_agent_reads_the_status_but_never_a_code(data):  # noqa: F811
    from trumanbox import config
    box = config.load().boxes["work"]
    item = handoff.create("work", "code", "SMS code from the bank", session="s1")
    got = json.loads(tools.handoff_status(box, {"id": item["id"]})["content"][0]["text"])
    assert got["status"] == "pending" and "session" not in got
    handoff.answer(item["id"], "done")
    got = json.loads(tools.handoff_status(box, {"id": item["id"]})["content"][0]["text"])
    assert got["status"] == "done"
    other = config.load().boxes.get("shop")
    if other is not None:
        with pytest.raises(tools.BoxError):  # another box's request is not reachable
            tools.handoff_status(other, {"id": item["id"]})
    with pytest.raises(tools.BoxError):
        tools.handoff_status(box, {"id": "nope"})


@pytest.mark.asyncio
async def test_only_the_panel_answers_and_a_code_goes_into_the_box(client, monkeypatch):  # noqa: F811
    await do_setup(client, boxes=({"name": "work"},))
    typed = []

    async def screen_type(box, text, delay_ms=None):
        typed.append(("type", box.name, text))

    async def screen_key(box, keys):
        typed.append(("key", box.name, keys))

    monkeypatch.setattr(runtime, "screen_type", screen_type)
    monkeypatch.setattr(runtime, "screen_key", screen_key)
    ask = handoff.create("work", "approve", "Publish the post?", session="s1")
    code = handoff.create("work", "code", "SMS code", session="s2")
    state = await (await client.get("/api/state")).json()
    assert {r["id"] for r in state["handoffs"]} == {ask["id"], code["id"]}
    async with ClientSession(base_url=str(client.make_url("/")), cookie_jar=CookieJar(unsafe=True)) as anon:
        assert "handoffs" not in await (await anon.get("/api/state", headers=bearer())).json()
        for method, path, body in (("GET", f"/api/handoff/{ask['id']}", None),
                                   ("POST", f"/api/handoff/{ask['id']}", {"action": "approve"}),
                                   ("POST", f"/api/handoff/{code['id']}/code", {"code": CODE})):
            r = await anon.request(method, path, json=body, headers=bearer())
            assert r.status == 401, (path, r.status)
        page = await anon.get(f"/h/{ask['id']}", allow_redirects=False)
        assert page.status == 302 and page.headers["Location"] == f"/?next=/h/{ask['id']}"
    assert handoff.get(ask["id"])["status"] == "pending", "an agent cannot approve its own request"
    assert (await client.post(f"/api/handoff/{ask['id']}", json={"action": "approve"},
                              headers={"Origin": "http://evil.example"})).status == 403
    r = await client.post(f"/api/handoff/{ask['id']}", json={"action": "approve", "note": "yes"})
    assert r.status == 200 and (await r.json())["status"] == "approved"
    assert (await client.post(f"/api/handoff/{ask['id']}", json={"action": "deny"})).status == 409
    assert (await client.post(f"/api/handoff/{ask['id']}/code", json={"code": CODE})).status == 400
    r = await client.post(f"/api/handoff/{code['id']}/code", json={"code": f" {CODE} ", "enter": True})
    body = await r.text()
    assert r.status == 200 and CODE not in body
    assert typed == [("type", "work", CODE), ("key", "work", "Return")]
    assert CODE not in handoff._path().read_text()
    assert (await client.get(f"/h/{ask['id']}")).status == 200
    assert (await client.delete("/api/boxes/work")).status == 200
    assert handoff.pending() == [] and handoff.get(code["id"]) is None
