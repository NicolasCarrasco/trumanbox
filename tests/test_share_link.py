"""The link to watch (setting ``share_link``) and the hint about a site another box lists (tools._owner_hint).

No browser: ``tools._run`` and the box's cookies are replaced. The same lines through the real HTTP endpoint are
in test_mcp_hub.py.
"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from trumanbox import config, memory, settings
from trumanbox.mcp import tools


@pytest.fixture
def boxes(monkeypatch, tmp_path):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    for s in settings.SPEC:
        if s.env:
            monkeypatch.delenv(s.env, raising=False)
    settings._cache.clear()
    cfg = config.Config()
    for name in ("personal", "redsalud", "apollo"):
        config.add_box(cfg, name)
    config.save(cfg)
    memory._last_written.clear()
    return config.load().boxes


def set_share_link(value: str) -> None:
    p = settings.path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"share_link": value}))
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))


def ok(text: str = "done") -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": False}


class FakeSession:
    """What ``tools.call`` and ``tools._owner_hint`` touch of a box session."""

    def __init__(self, box: config.Box, scope=None):
        self.box, self.scope, self.busy, self.id = box, scope, 0, "s1"
        self.gateway = SimpleNamespace(runtime=None)

    def touch(self) -> None:
        pass


@pytest.fixture
def run(monkeypatch):
    """``tools.call`` with the tool itself replaced: every call answers ``answers.get(name, ok())``."""
    answers: dict[str, dict] = {}

    async def fake_run(session, name, args):
        return json.loads(json.dumps(answers.get(name, ok())))

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(tools, "_run", fake_run)
    monkeypatch.setattr(tools, "_wake", nothing)
    monkeypatch.setattr(tools.vault, "prefetch_linked", nothing)
    return answers


def last(result: dict) -> str:
    return result["content"][-1]["text"]


# ---------------------------------------------------------------------- the link to watch

@pytest.mark.asyncio
async def test_first_call_in_a_box_carries_its_viewer_link_once(boxes, run):
    s = FakeSession(boxes["redsalud"])
    first = await tools.call(s, "browser_navigate", {"url": "https://example.org"})
    viewer = tools.viewer_url(config.load(), boxes["redsalud"])
    assert last(first) == (f"First time in box 'redsalud' this session: give the person this link once so they "
                           f"can watch: {viewer}")
    assert viewer.endswith("/viewer/redsalud")
    again = await tools.call(s, "browser_snapshot", {})
    assert len(again["content"]) == 1, "said once per session and box"
    assert len((await tools.call(s, "screen_capture", {}))["content"]) == 1


@pytest.mark.asyncio
async def test_screen_calls_count_and_errors_and_other_tools_do_not(boxes, run):
    s = FakeSession(boxes["personal"])
    run["browser_click"] = {"content": [{"type": "text", "text": '{"code": "x"}'}], "isError": True}
    assert len((await tools.call(s, "browser_click", {}))["content"]) == 1, "no line on an error"
    assert len((await tools.call(s, "box_info", {}))["content"]) == 1, "no line on a tool that is not browser/screen"
    assert "viewer/personal" in last(await tools.call(s, "screen_capture", {}))


@pytest.mark.asyncio
async def test_box_view_counts_as_given(boxes, run):
    s = FakeSession(boxes["personal"])
    await tools.call(s, "box_view", {})
    assert len((await tools.call(s, "browser_snapshot", {}))["content"]) == 1


@pytest.mark.asyncio
async def test_a_second_box_gives_the_wall_once(boxes, run):
    hub = SimpleNamespace()  # the MCP session of /mcp: one per client, whatever box it calls
    a, b, c = (FakeSession(boxes[n]) for n in ("personal", "redsalud", "apollo"))
    assert "viewer/personal" in last(await tools.call(a, "browser_navigate", {"url": "https://x.org"}, holder=hub))
    wall = last(await tools.call(b, "browser_navigate", {"url": "https://x.org"}, holder=hub))
    assert wall == (f"You now work in several boxes (personal, redsalud): give the person this link once so they "
                    f"can watch them all: {config.load().people_url}/#wall")
    assert len((await tools.call(c, "browser_snapshot", {}, holder=hub))["content"]) == 1, "the wall shows it already"
    assert len((await tools.call(b, "browser_snapshot", {}, holder=hub))["content"]) == 1
    # Another client starts over.
    assert "viewer/redsalud" in last(await tools.call(b, "browser_snapshot", {}, holder=SimpleNamespace()))


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["when_needed", "never"])
async def test_only_always_adds_the_line(boxes, run, value):
    set_share_link(value)
    s = FakeSession(boxes["personal"])
    assert len((await tools.call(s, "browser_navigate", {"url": "https://x.org"}))["content"]) == 1
    assert tools.LINK_RULES[value] in tools.instructions(boxes["personal"])


def test_the_instructions_say_the_rule_for_the_setting(boxes):
    rule = tools.LINK_RULES["always"]
    assert "If they say they don't want links, stop." in rule
    assert rule in tools.instructions(boxes["personal"])
    assert rule in tools.hub_instructions(config.load())
    assert rule in tools.hub_instructions(config.load(), scope=frozenset({"personal"}))
    set_share_link("never")
    assert tools.LINK_RULES["never"] in tools.hub_instructions(config.load()) and rule not in tools.hub_instructions(config.load())
    assert settings.for_agent("personal")["share_link"] == "never", "box_info's settings show it"
    set_share_link("sometimes")  # a wrong value falls back to the default
    assert tools.share_link() == "always"


# ---------------------------------------------------------------------- a site another box lists

GOOGLE_SIGNED_IN = [{"domain": ".google.com", "name": "SID", "value": "x", "expires": 4e9},
                    {"domain": ".google.com", "name": "NID", "value": "y", "expires": 4e9}]


@pytest.fixture
def cookies(monkeypatch):
    """The cookies of the box the session is in, as logins.read_browser would read them over CDP."""
    jar: dict = {"value": []}

    async def read_browser(port):
        if isinstance(jar["value"], Exception):
            raise jar["value"]
        return jar["value"]

    monkeypatch.setattr(tools.logins, "read_browser", read_browser)
    return jar


@pytest.mark.asyncio
async def test_signed_in_to_google_here_means_no_hint(boxes, cookies):
    """2026-12-14: box redsalud signed in to a work Google account; box personal lists google.com. Every
    navigate to docs.google.com or myaccount.google.com in redsalud said to use box personal instead."""
    memory.update(boxes["personal"], sites=["google.com"])
    cookies["value"] = GOOGLE_SIGNED_IN
    s = FakeSession(boxes["redsalud"])
    for url in ("https://docs.google.com/document/d/1/edit", "https://myaccount.google.com/"):
        assert await tools._owner_hint(s, url) is None, url


@pytest.mark.asyncio
async def test_not_signed_in_here_is_a_hint_once(boxes, cookies):
    memory.update(boxes["personal"], sites=["google.com"])
    cookies["value"] = [{"domain": ".google.com", "name": "NID", "value": "y", "expires": 4e9}]  # no sign-in
    s = FakeSession(boxes["redsalud"])
    hint = await tools._owner_hint(s, "https://docs.google.com/document/d/1/edit")
    assert hint == ('Hint from TrumanBox: box "personal" also lists google.com among its sites, and box '
                    "'redsalud' shows no sign-in there. If you meant that account, use that box; if the person "
                    "chose 'redsalud' for this, carry on here.")
    assert "instead" not in hint and "belongs to" not in hint
    assert await tools._owner_hint(s, "https://myaccount.google.com/") is None, "once per session and site"
    assert await tools._owner_hint(FakeSession(boxes["redsalud"]), "https://mail.google.com/") == hint, "a new session hears it"


@pytest.mark.asyncio
async def test_a_box_that_cannot_answer_still_gets_only_the_hint(boxes, cookies):
    memory.update(boxes["personal"], sites=["google.com"])
    cookies["value"] = OSError("no browser")
    hint = await tools._owner_hint(FakeSession(boxes["redsalud"]), "https://docs.google.com/")
    assert hint and hint.startswith("Hint from TrumanBox")


@pytest.mark.asyncio
async def test_both_boxes_list_the_site_or_this_one_learned_it(boxes, cookies):
    memory.update(boxes["personal"], sites=["google.com"])
    memory.update(boxes["redsalud"], sites=["google.com"])
    assert await tools._owner_hint(FakeSession(boxes["redsalud"]), "https://docs.google.com/") is None
    # seen_sites: a sign-in the last check found in this box, even with no sites set
    data = memory.load(boxes["apollo"])
    data["logins"] = {"checked": 1, "sites": [], "seen": [{"site": "google.com"}]}
    memory.save(boxes["apollo"], data)
    assert await tools._owner_hint(FakeSession(boxes["apollo"]), "https://docs.google.com/") is None


@pytest.mark.asyncio
async def test_two_owners_are_both_named(boxes, cookies):
    memory.update(boxes["personal"], sites=["google.com"])
    memory.update(boxes["apollo"], sites=["google.com"])
    hint = await tools._owner_hint(FakeSession(boxes["redsalud"]), "https://docs.google.com/")
    assert hint.startswith('Hint from TrumanBox: box "personal" / "apollo" also lists google.com')


@pytest.mark.asyncio
async def test_a_box_token_never_hears_about_other_boxes(boxes, cookies):
    memory.update(boxes["personal"], sites=["google.com"])
    s = FakeSession(boxes["redsalud"], scope=frozenset({"redsalud"}))
    assert await tools._owner_hint(s, "https://docs.google.com/") is None
