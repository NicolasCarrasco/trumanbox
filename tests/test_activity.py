"""The activity log (trumanbox/activity.py): what it keeps, what it never keeps, rotation at the cap, age
pruning, concurrent writers, and the panel and CLI around it."""
from __future__ import annotations

import json
import os
import threading
import time

import pytest

from trumanbox import activity, cli, settings, vault

from test_api import anonymous, bearer, client, do_setup, fake  # noqa: F401
from test_mcp_hub import Hub, http, setup  # noqa: F401

EMAIL = "juana.perez@example.com"
RUT = "12.345.678-5"
TYPED = "my private message to the bank"
PASSWORD = "hunter2-Sup3rSecret!"
LABEL = "Pay $4,500 to Juana Perez button"


@pytest.fixture
def data(monkeypatch, tmp_path):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    for s in settings.SPEC:
        if s.env:
            monkeypatch.delenv(s.env, raising=False)
    settings._cache.clear()
    monkeypatch.setattr(activity, "_log", activity.Log())
    return tmp_path / "data"


def stored() -> str:
    """Everything on disk under the activity directory."""
    return "".join(p.read_text() for p in activity.default().chunks())


def page(url: str, body: str = "") -> dict:
    return {"content": [{"type": "text", "text": f"### Page\n- Page URL: {url}\n- Page Title: {EMAIL}\n"
                                                 f"### Snapshot\n```yaml\n- textbox \"Email\": {EMAIL}\n{body}\n```"}],
            "isError": False}


SENSITIVE_CALLS = [
    ("browser_navigate", {"url": f"https://bank.example.com:8443/account/{RUT}?email={EMAIL}&token=abc#frag"},
     page(f"https://bank.example.com:8443/account/{RUT}?email={EMAIL}")),
    ("browser_type", {"element": f"Email textbox ({EMAIL})", "target": "e12", "text": TYPED, "submit": True},
     page("https://user:pass@mail.example.com/compose?to=" + EMAIL)),
    ("browser_fill_form", {"fields": [{"name": "RUT", "type": "textbox", "ref": "e3", "value": RUT},
                                      {"name": "Password", "type": "textbox", "ref": "e4", "value": PASSWORD}]},
     page("https://app.example.com/form")),
    ("browser_click", {"element": LABEL, "target": "e7"}, page("https://pay.example.com/checkout?amount=4500")),
    ("browser_evaluate", {"function": f"() => document.cookie + '{EMAIL}'"},
     {"content": [{"type": "text", "text": f"sessionid=deadbeef; email={EMAIL}"}], "isError": False}),
    ("browser_file_upload", {"paths": [f"/data/boxes/work/downloads/{RUT}-contract.pdf"]}, page("https://docs.example.com/")),
    ("box_fill_secret", {"name": "rut", "target": "e5"}, {"content": [{"type": "text", "text": '{"filled": "rut"}'}],
                                                          "isError": False}),
    ("box_note", {"box": "work", "note": f"Signed in as {EMAIL}, RUT {RUT}"},
     {"content": [{"type": "text", "text": "{}"}], "isError": False}),
    ("browser_take_screenshot", {}, {"content": [{"type": "image", "mimeType": "image/png", "data": "iVBORw0KGgo="}],
                                     "isError": False}),
]


def test_nothing_private_is_ever_written(data):
    for tool, args, result in SENSITIVE_CALLS:
        assert activity.record(box="work", session="ab12cd34", client=f"agent of {EMAIL} {RUT}", tool=tool,
                               args=args, result=result, ms=42) is not None
    text = stored()
    for forbidden in (EMAIL, "juana", RUT, "12345678", TYPED, PASSWORD, "Juana Perez", "4,500", "4500", "/account",
                      "?", "#frag", "token=abc", "user:pass", "compose", "checkout", "contract.pdf", "/data/boxes",
                      "deadbeef", "document.cookie", "sessionid", "iVBOR", "Signed in"):
        assert forbidden not in text, forbidden
    lines = [json.loads(x) for x in text.splitlines()]
    assert len(lines) == len(SENSITIVE_CALLS)
    by_tool = {x["tool"]: x for x in lines}
    assert by_tool["browser_navigate"]["origin"] == "https://bank.example.com:8443"
    assert by_tool["browser_type"]["origin"] == "https://mail.example.com" and by_tool["browser_type"]["role"] == "textbox"
    assert by_tool["browser_click"]["role"] == "button"
    assert by_tool["browser_file_upload"]["files"] == 1
    assert by_tool["box_fill_secret"]["secret"] == "rut"
    for line in lines:
        assert set(line) <= set(activity.FIELDS) and line["result"] == "ok" and line["ms"] == 42
        assert line["client"].startswith("agent of [email]")


def test_stored_secret_values_are_scrubbed_even_from_allowed_fields(data):
    vault.backend().put("work", "rut", RUT, ["https://app.example.com"])
    activity.record(box="work", session="ab12cd34", client=f"bot {RUT}", tool="browser_snapshot", args={},
                    result=page("https://app.example.com/"), ms=1)
    assert RUT not in stored()


def test_origins():
    o = activity.origin
    assert o("https://User:Pw@Mail.Example.COM./a?b#c") == "https://mail.example.com"
    assert o("http://127.0.0.1:8080/x") == "http://127.0.0.1:8080"
    assert o("http://[::1]:3000/") == "http://[::1]:3000"
    assert o("data:text/html,<b>" + EMAIL) == "data:"
    assert o("about:blank") == "about:" and o("javascript:alert(1)") == "javascript:"
    assert o("blob:https://app.example.com/550e8400") == "https://app.example.com"
    assert o("chrome://settings/passwords") == "chrome://settings"
    assert o("file:///home/me/secret.txt") == "file:"
    assert o("not a url") is None and o(None) is None and o("https://") is None


def test_roles_come_from_a_fixed_list():
    assert activity.role("Submit button") == "button"
    assert activity.role(f"Link to {EMAIL}") == "link"
    assert activity.role(f"{EMAIL}") is None and activity.role(None) is None


def test_errors_and_cancellations_keep_only_the_code(data):
    activity.record(box="work", session="ab12cd34", client="c", tool="browser_navigate",
                    args={"url": "https://x.example.com/"}, result={"isError": True, "content": []}, ms=5,
                    code="page_not_allowed")
    activity.record(box="work", session="ab12cd34", client="c", tool="Bad Tool!", args={}, result=None, ms=1)
    activity.record(box="work", session="ab12cd34", client="c", tool="browser_click", args={}, result=None, ms=1,
                    code=f"weird {EMAIL}")
    lines = [json.loads(x) for x in stored().splitlines()]
    assert lines[0]["result"] == "error" and lines[0]["code"] == "page_not_allowed"
    assert len(lines) == 2 and lines[1]["result"] == "ok" and EMAIL not in stored()


def test_off_globally_or_per_box(data):
    settings.set_value("activity.enabled", False, box="quiet")
    activity.record(box="quiet", session=None, client="c", tool="box_info", args={}, result=None, ms=1)
    activity.record(box="work", session=None, client="c", tool="box_info", args={}, result=None, ms=1)
    assert [json.loads(x)["box"] for x in stored().splitlines()] == ["work"]
    settings.set_value("activity.enabled", False)
    activity.record(box="work", session=None, client="c", tool="box_info", args={}, result=None, ms=1)
    assert len(stored().splitlines()) == 1


def test_rotation_keeps_the_total_under_the_cap(data, monkeypatch):
    monkeypatch.setattr(activity, "MIN_CHUNK", 2000)
    settings.set_value("activity.max_mb", 1)
    cap = 1024 * 1024
    monkeypatch.setattr(activity.Log, "_cap", staticmethod(lambda: 16000))
    for i in range(1500):
        activity.record(box="work", session="ab12cd34", client="c", tool="browser_snapshot", args={},
                        result=page(f"https://site{i}.example.com/"), ms=i)
    lg = activity.default()
    assert lg.size() <= 16000 < cap and 2 <= len(lg.chunks()) <= activity.CHUNKS + 1
    lines = list(lg.lines())
    assert lines[0]["origin"] == "https://site1499.example.com", "the newest stay"
    assert lines[-1]["ms"] > 1000, "the oldest went first"
    for p in lg.chunks():
        assert (p.stat().st_mode & 0o777) == 0o600


def test_lines_older_than_max_days_go(data):
    settings.set_value("activity.max_days", 2)
    lg = activity.default()
    activity.record(box="work", session=None, client="c", tool="box_info", args={}, result=None, ms=1)
    old = lg.chunks()[0]
    os.utime(old, (time.time() - 3 * 86400, time.time() - 3 * 86400))
    lg.prune()
    assert not old.exists() and list(lg.lines()) == []
    activity.record(box="work", session=None, client="c", tool="box_release", args={}, result=None, ms=1)
    assert [x["tool"] for x in lg.lines()] == ["box_release"]


def test_concurrent_writers_never_mix_lines(data, monkeypatch):
    monkeypatch.setattr(activity, "MIN_CHUNK", 4000)
    monkeypatch.setattr(activity.Log, "_cap", staticmethod(lambda: 10 ** 9))

    def worker(n: int) -> None:
        for i in range(200):
            activity.record(box="work", session=f"{n:08x}", client=f"c{n}", tool="browser_click",
                            args={"element": "OK button"}, result=None, ms=i)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    raw = stored().splitlines()
    assert len(raw) == 1600 and all(json.loads(x)["tool"] == "browser_click" for x in raw)


def test_query_filters_and_clear(data):
    for box, tool, code in (("work", "browser_click", None), ("work", "browser_navigate", "timeout"),
                            ("shop", "browser_click", None)):
        activity.record(box=box, session="ab12cd34", client="codex 1.0", tool=tool, args={}, result=None, ms=3,
                        code=code)
    q = activity.query
    assert len(q()["entries"]) == 3 and q()["tools"] == ["browser_click", "browser_navigate"]
    assert [x["box"] for x in q(box="shop")["entries"]] == ["shop"]
    assert [x["tool"] for x in q(errors=True)["entries"]] == ["browser_navigate"]
    assert len(q(agent="codex 1.0")["entries"]) == 3 and len(q(agent="ab12cd34")["entries"]) == 3
    assert q(since=time.time() + 60)["entries"] == []
    assert activity.default().clear("work") == 2 and [x["box"] for x in q()["entries"]] == ["shop"]
    assert activity.default().clear() == 1 and q()["entries"] == []


def test_parse_since():
    now = time.time()
    assert abs(activity.parse_since("10m") - (now - 600)) < 2
    assert activity.parse_since("2026-12-12T10:00:00Z") == 1797069600.0
    assert activity.parse_since("2026-12-12T07:00:00-03:00") == 1797069600.0
    with pytest.raises(ValueError):
        activity.parse_since("yesterday")


# ---------------------------------------------------------------------- through MCP, the panel and the CLI

@pytest.mark.asyncio
async def test_mcp_calls_are_recorded_and_the_panel_shows_them(http):  # noqa: F811
    await setup(http, {"name": "work"})
    c = Hub(http, name=f"tester {EMAIL}")
    await c.initialize()
    await c.tool("box_info", {"box": "work"})
    assert not (await c.tool("box_note", {"box": "work", "note": f"Account of {TYPED}"}))["isError"]
    await c.tool("box_update", {"box": "nope", "purpose": TYPED})
    await c.tool("boxes_list")
    login = await http.post("/api/login", json={"password": "correct horse battery"})
    assert login.status == 200
    got = await (await http.get("/api/activity")).json()
    tools = [x["tool"] for x in got["entries"]]
    assert tools == ["boxes_list", "box_update", "box_note", "box_info"]
    failed = got["entries"][1]
    assert failed["result"] == "error" and failed["code"] == "unknown_box" and "box" not in failed
    assert all(x["session"] and x["client"].startswith("tester [email]") for x in got["entries"])
    on_disk = stored()
    assert EMAIL not in on_disk and TYPED not in on_disk and "Account of" not in on_disk and "private" not in on_disk
    assert [x["tool"] for x in (await (await http.get("/api/activity?errors=1")).json())["entries"]] == ["box_update"]
    r = await http.get("/api/activity.jsonl?box=work")
    assert r.status == 200 and "attachment" in r.headers["Content-Disposition"]
    assert [json.loads(x)["tool"] for x in (await r.text()).splitlines()] == ["box_info", "box_note"]
    assert (await http.delete("/api/activity?box=work")).status == 200
    assert [x["tool"] for x in (await (await http.get("/api/activity")).json())["entries"]] == ["boxes_list", "box_update"]


def test_cli_activity(data, capsys):
    activity.record(box="work", session="ab12cd34", client="codex 1.0", tool="browser_navigate",
                    args={"url": "https://a.example.com/x?y"}, result=None, ms=7, code="timeout")
    activity.record(box="shop", session="ab12cd34", client="codex 1.0", tool="box_info", args={}, result=None, ms=2)
    cli.main(["activity"])
    out = capsys.readouterr().out
    assert "https://a.example.com" in out and "ERROR timeout" in out and "box_info" in out and "?y" not in out
    cli.main(["activity", "--box", "shop", "--json"])
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [x["box"] for x in lines] == ["shop"]
    cli.main(["activity", "--errors", "--since", "1h"])
    assert "box_info" not in capsys.readouterr().out


def test_a_call_whose_result_names_no_page_takes_the_last_known_origin(data):
    line = activity.record(box="work", session="ab12cd34", client="c", tool="browser_click",
                           args={"element": "OK button"}, result={"content": [{"type": "text", "text": "changed"}]},
                           ms=1, last_origin="https://app.example.com/path?q=1")
    assert line["origin"] == "https://app.example.com"
    line = activity.record(box="work", session="ab12cd34", client="c", tool="box_info", args={}, result=None, ms=1,
                           last_origin="https://app.example.com")
    assert "origin" not in line
