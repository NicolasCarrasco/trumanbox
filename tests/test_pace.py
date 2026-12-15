"""Natural pace (trumanbox/mcp/pace.py): the pauses, the setting, and what the agent is told.

The pacer runs on a fake clock: its sleep moves the clock and records how long it was asked to wait, and
"random" draws are fixed, so every number below is exact.
"""
from __future__ import annotations

import asyncio
import types

import pytest

from trumanbox import config
from trumanbox.mcp import pace, tools
from trumanbox.mcp.windows import BoxError


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(round(seconds, 3))
        self.now += seconds


def pacer(clock: Clock, draw: str = "low") -> pace.Pacer:
    """A pacer whose random draws are always the low end of each range (or the high end)."""
    return pace.Pacer(clock=clock, sleep=clock.sleep, uniform=lambda lo, hi: lo if draw == "low" else hi)


@pytest.fixture(autouse=True)
def natural_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("TRUMANBOX_PACE", raising=False)  # tests/mcp_support.py sets it for the browser tests
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))


@pytest.mark.asyncio
async def test_navigations_on_a_box_are_spaced_and_a_gap_already_passed_costs_nothing():
    clock = Clock()
    p = pacer(clock)
    assert (await p.before("browser_navigate", "natural"))["waited_s"] == 0  # the first one goes at once
    clock.now += 0.5
    assert (await p.before("browser_navigate", "natural"))["waited_s"] == pace.NAV_GAP_S[0] - 0.5
    clock.now += 10  # the agent read the page for a while: no pause at all
    assert (await p.before("browser_navigate_back", "natural"))["waited_s"] == 0
    assert clock.slept == [pace.NAV_GAP_S[0] - 0.5]


@pytest.mark.asyncio
async def test_navigations_started_together_queue_up():
    clock = Clock()
    p = pacer(clock, draw="high")
    starts = []

    async def go():
        await p.before("browser_navigate", "natural")
        starts.append(clock.now)

    await asyncio.gather(go(), go(), go())
    gap = pace.NAV_GAP_S[1]
    assert sorted(starts) == [1000.0, 1000.0 + gap, 1000.0 + 2 * gap]


@pytest.mark.asyncio
async def test_fast_adds_no_pause_but_counts_for_the_next_natural_navigation():
    clock = Clock()
    p = pacer(clock)
    for _ in range(3):
        assert (await p.before("browser_navigate", "fast"))["waited_s"] == 0
    assert (await p.before("browser_click", "fast"))["waited_s"] == 0
    assert (await p.before("browser_type", "fast", chars=200)) == {"waited_s": 0, "type_delay_ms": None,
                                                                   "sharing": 0}
    assert clock.slept == []
    assert (await p.before("browser_navigate", "natural"))["waited_s"] == pace.NAV_GAP_S[0]


@pytest.mark.asyncio
async def test_a_click_right_after_an_action_waits_a_moment_and_a_late_one_does_not():
    clock = Clock()
    p = pacer(clock)
    assert (await p.before("browser_click", "natural"))["waited_s"] == 0  # nothing happened before it
    p.done()
    clock.now += 0.05
    assert (await p.before("screen_click", "natural"))["waited_s"] == pytest.approx(pace.CLICK_GAP_S[0] - 0.05)
    p.done()
    clock.now += 3  # a model's turn takes longer than any jitter
    assert (await p.before("browser_click", "natural"))["waited_s"] == 0


@pytest.mark.asyncio
async def test_typing_takes_a_persons_time_and_is_capped():
    clock = Clock()
    p = pacer(clock, draw="high")
    short = await p.before("browser_type", "natural", chars=10)
    assert short["type_delay_ms"] == pace.TYPE_CHAR_MS[1] and short["waited_s"] == pytest.approx(1.2)
    long = await p.before("browser_type", "natural", chars=1000)
    assert long["waited_s"] == pytest.approx(pace.TYPE_MAX_S) and long["type_delay_ms"] == 5
    # screen_type types key by key: the pacer hands out the delay instead of sleeping
    before = list(clock.slept)
    assert (await p.before("screen_type", "natural", chars=10))["type_delay_ms"] == pace.TYPE_CHAR_MS[1]
    assert clock.slept == before
    assert (await p.before("screen_type", "fast", chars=10))["type_delay_ms"] == pace.SCREEN_TYPE_FAST_MS


def test_the_pace_of_a_call(monkeypatch):
    assert pace.effective("natural") == "natural" and pace.effective("fast") == "fast"
    assert pace.effective("natural", "fast") == "fast" and pace.effective("fast", "natural") == "natural"
    assert pace.effective(None) == "natural" and pace.effective("bogus", "bogus") == "natural"
    monkeypatch.setenv("TRUMANBOX_PACE", "fast")
    assert pace.effective("natural", "natural") == "fast"


def test_the_setting_is_saved_only_when_it_is_not_the_default():
    cfg = config.Config()
    config.add_box(cfg, "work")
    config.save(cfg)
    assert "pace" not in config.path().read_text()
    assert config.load().boxes["work"].pace == "natural"
    config.update_box(cfg, "work", pace="fast")
    config.save(cfg)
    assert 'pace = "fast"' in config.path().read_text() and config.load().boxes["work"].pace == "fast"
    with pytest.raises(ValueError):
        config.update_box(cfg, "work", pace="slow")


def test_paced_tools_offer_a_pace_argument_and_others_are_left_alone():
    listed = [{"name": "browser_navigate", "description": "Navigate to a URL",
               "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}}}},
              {"name": "browser_snapshot", "description": "Snapshot", "inputSchema": {"type": "object"}}]
    out = pace.annotate(listed)
    assert out[0]["inputSchema"]["properties"]["pace"]["enum"] == ["natural", "fast"]
    assert "Paced" in out[0]["description"] and out[1] is listed[1]
    assert "pace" not in listed[0]["inputSchema"]["properties"]  # the catalog's own copy is untouched
    hub = {t["name"]: t for t in tools.hub_tools(listed)}
    assert "pace" in hub["browser_navigate"]["inputSchema"]["properties"]
    for name in ("screen_click", "screen_type"):
        assert "pace" in hub[name]["inputSchema"]["properties"]
    assert "pace" in hub["box_update"]["inputSchema"]["properties"]


def test_the_agent_is_told_the_pace_and_that_it_may_switch(monkeypatch):
    work = config.Box(name="work", index=1, pace="natural")
    local = config.Box(name="local", index=2, pace="fast")
    one = tools.instructions(work)
    assert "Pace of this box right now: natural." in one and "do not reload or retry in a loop" in one
    cfg = config.Config(boxes={"work": work, "local": local})
    hub = tools.hub_instructions(cfg)
    assert "work natural; local fast" in hub and "box_update {pace}" in hub and "box_view" in hub
    for banned in ("stealth", "bypass", "undetect", "evade", "evasion"):
        assert banned not in (one + hub).lower(), banned
    monkeypatch.setenv("TRUMANBOX_PACE", "fast")
    assert "every box is fast" in tools.hub_instructions(cfg)


@pytest.mark.asyncio
async def test_a_call_takes_its_pace_argument_out_and_follows_the_box_setting():
    cfg = config.Config()
    config.add_box(cfg, "work")
    config.save(cfg)
    clock = Clock()
    p = pacer(clock)
    session = types.SimpleNamespace(box=cfg.boxes["work"], gateway=types.SimpleNamespace(pacer=lambda box: p))

    args = {"url": "https://example.org", "pace": "fast"}
    await tools._pace(session, "browser_navigate", args)
    assert args == {"url": "https://example.org"}  # Playwright never sees it
    await tools._pace(session, "browser_navigate", {"url": "https://example.org/x"})  # the box: natural
    assert clock.slept == [pace.NAV_GAP_S[0]]

    config.update_box(cfg, "work", pace="fast")
    config.save(cfg)
    await tools._pace(session, "browser_navigate", {"url": "https://example.org/y"})  # applies at once
    assert clock.slept == [pace.NAV_GAP_S[0]]

    with pytest.raises(BoxError):
        await tools._pace(session, "browser_click", {"target": "e1", "pace": "slow"})


# ---------------------------------------------------------------- each agent its own pacing

def test_the_site_a_url_belongs_to():
    assert pace.site_of("https://mail.google.com/u/0") == "google.com"
    assert pace.site_of("https://www.bbc.co.uk/news") == "bbc.co.uk"
    assert pace.site_of("https://app.school-example.cl/pagos") == "school-example.cl"
    assert pace.site_of("https://tramites.gob.cl/x") == "tramites.gob.cl"
    assert pace.site_of("http://127.0.0.1:8080/") == "127.0.0.1"
    assert pace.site_of("about:blank") == "" and pace.site_of(None) == ""


@pytest.mark.asyncio
async def test_agents_on_different_sites_do_not_wait_for_each_other():
    clock = Clock()
    p = pacer(clock, draw="high")
    starts = {}

    async def go(who, site):
        r = await p.before("browser_navigate", "natural", who=who, site=site)
        starts[who] = (clock.now, r["sharing"])

    await asyncio.gather(go("a", "one.org"), go("b", "two.org"), go("c", "three.org"), go("d", "four.org"))
    assert {w: t for w, (t, _) in starts.items()} == {w: 1000.0 for w in "abcd"}
    assert clock.slept == []


@pytest.mark.asyncio
async def test_agents_on_the_same_site_share_its_gap_and_are_told():
    clock = Clock()
    p = pacer(clock, draw="high")
    first = await p.before("browser_navigate", "natural", who="a", site="shop.org")
    second = await p.before("browser_navigate", "natural", who="b", site="shop.org")
    assert first["waited_s"] == 0 and first["sharing"] == 0
    assert second["waited_s"] == pace.NAV_GAP_S[1] and second["sharing"] == 1
    assert "1 other agent is loading pages of shop.org" in pace.sharing_note(1, "shop.org")
    # the same agent again: spaced, but nobody else to mention
    clock.now += 100
    p.forget("b")
    again = await p.before("browser_navigate", "natural", who="a", site="shop.org")
    assert again["sharing"] == 0


@pytest.mark.asyncio
async def test_one_agents_click_does_not_slow_another_agent():
    clock = Clock()
    p = pacer(clock)
    await p.before("browser_click", "natural", who="a")
    p.done("a")
    assert (await p.before("browser_click", "natural", who="b"))["waited_s"] == 0  # b did nothing just now
    clock.now += 0.05
    assert (await p.before("browser_click", "natural", who="a"))["waited_s"] == pytest.approx(
        pace.CLICK_GAP_S[0] - 0.05)
