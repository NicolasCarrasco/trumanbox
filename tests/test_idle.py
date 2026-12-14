"""The daemon's idle loop: who sleeps, who stays awake, who is woken. No browser, no container."""
from __future__ import annotations

import pytest

from trumanbox import api, config, daemon, runtime


class Recorder:
    def __init__(self):
        self.browser_up = {"work": True, "qa": True}
        self.clients = {"work": 0, "qa": 0}
        self.sessions: dict[str, list[dict]] = {}
        self.calls: list[tuple] = []
        self.slept: list[str] = []
        self.why: dict[str, str] = {}
        self.memory = {"used_mb": 1000.0, "limit_mb": 4096.0, "percent": 24.4}
        self.children = 0  # idle Playwright processes the gateway could stop

    async def cdp_version(self, box, timeout=3):
        return {"Browser": "x"} if self.browser_up[box.name] else None

    async def sleep(self, box, why="idle"):
        self.calls.append(("sleep", box.name))
        self.why[box.name] = why
        self.browser_up[box.name] = False
        box.state_dir.mkdir(parents=True, exist_ok=True)
        (box.state_dir / "asleep").write_text('{"why": "%s", "freed_mb": 300.0}' % why)
        return True

    async def ensure_up(self, box):
        self.calls.append(("ensure_up", box.name))
        self.browser_up[box.name] = True
        (box.state_dir / "asleep").unlink(missing_ok=True)


@pytest.fixture
def rec(monkeypatch, tmp_path):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    r = Recorder()
    for name in ("cdp_version", "sleep", "ensure_up"):
        monkeypatch.setattr(runtime, name, getattr(r, name))
    monkeypatch.setattr(runtime, "screen_clients", lambda box: r.clients[box.name])
    monkeypatch.setattr(api, "sessions", lambda name: r.sessions.get(name, []))

    async def box_slept(name):
        r.slept.append(name)

    async def person_focus(name, who, minutes):
        r.calls.append(("focus", name, who, minutes > 0))

    async def retire_idle(min_idle_s=120):
        stopped, r.children = r.children, 0
        if stopped:
            r.calls.append(("retire", stopped))
        return stopped

    monkeypatch.setattr(runtime, "container_memory", lambda: r.memory)
    monkeypatch.setattr(api, "retire_idle", retire_idle)
    monkeypatch.setattr(daemon, "_pressure_acted", float("-inf"))
    monkeypatch.setattr(daemon, "_pressure_stuck", False)
    monkeypatch.setattr(daemon, "PRESSURE_EVERY_S", 0)
    monkeypatch.setattr(api, "box_slept", box_slept)
    monkeypatch.setattr(api, "person_focus", person_focus)
    daemon._rdp_passes.clear()
    runtime._activity.clear()
    runtime._person_activity.clear()
    api.ws_box.clear()
    return r


def cfg_with(**settings) -> config.Config:
    cfg = config.Config()
    config.add_box(cfg, "work")
    config.add_box(cfg, "qa")
    for name, value in settings.items():
        config.update_box(cfg, name, idle_sleep_minutes=value)
    return cfg


def idle_for(name: str, minutes: float) -> None:
    runtime._activity[name] = runtime.time.time() - minutes * 60


@pytest.mark.asyncio
async def test_a_box_sleeps_after_its_idle_minutes(rec):
    cfg = cfg_with(qa=5)
    assert await daemon.idle_check(cfg) == [], "the clock starts when the daemon first sees the box"
    idle_for("work", 29), idle_for("qa", 6)
    done = await daemon.idle_check(cfg)
    assert rec.calls == [("sleep", "qa")] and rec.slept == ["qa"] and len(done) == 1
    idle_for("work", 31)
    await daemon.idle_check(cfg)
    assert rec.calls == [("sleep", "qa"), ("sleep", "work")], "the default is 30 minutes"
    assert len(await daemon.idle_check(cfg)) == 0, "a sleeping box is left asleep"


@pytest.mark.asyncio
async def test_zero_disables_sleep_globally_or_per_box(rec):
    cfg = cfg_with(work=0)
    idle_for("work", 10_000), idle_for("qa", 10_000)
    await daemon.idle_check(cfg)
    assert rec.calls == [("sleep", "qa")]
    rec.calls.clear()
    cfg = cfg_with(qa=None)
    cfg.idle_sleep_minutes = 0
    (cfg.boxes["qa"].state_dir / "asleep").unlink()
    rec.browser_up["qa"] = True
    idle_for("qa", 10_000)
    assert await daemon.idle_check(cfg) == [] and rec.calls == []


@pytest.mark.asyncio
async def test_people_and_working_sessions_keep_a_box_awake(rec):
    cfg = cfg_with()
    for reason in ("client", "busy", "windows"):
        idle_for("work", 500)
        rec.clients["work"] = 1 if reason == "client" else 0
        rec.sessions["work"] = [{"id": "s1", "busy": reason == "busy", "windows": 1 if reason == "windows" else 0}]
        await daemon.idle_check(cfg)
        assert ("sleep", "work") not in rec.calls, reason
        assert runtime.idle_seconds(cfg.boxes["work"]) < 1, "being in use resets the idle clock"
    # A session that lingers with no windows and no call running (its client left without DELETE)
    # never keeps the box awake.
    rec.clients["work"] = 0
    rec.sessions["work"] = [{"id": "s1", "busy": False, "windows": 0}]
    idle_for("work", 31)
    await daemon.idle_check(cfg)
    assert ("sleep", "work") in rec.calls


@pytest.mark.asyncio
async def test_a_client_on_the_screen_wakes_a_sleeping_box(rec):
    cfg = cfg_with()
    idle_for("work", 31)
    await daemon.idle_check(cfg)
    assert runtime.asleep(cfg.boxes["work"])
    rec.calls.clear()
    assert await daemon.idle_check(cfg) == [] and rec.calls == []
    rec.clients["work"] = 1  # somebody connected over RDP
    done = await daemon.idle_check(cfg)
    assert rec.calls == [("ensure_up", "work")] and "woken" in done[0]


@pytest.mark.asyncio
async def test_a_person_on_rdp_holds_the_screen_like_one_in_the_viewer(rec):
    cfg = cfg_with()
    rec.clients["work"] = 1
    await daemon.idle_check(cfg)
    assert rec.calls == [], "one sighting is not enough: a wrong password shows up for a moment too"
    await daemon.idle_check(cfg)
    assert rec.calls == [("focus", "work", "rdp", True)]
    await daemon.idle_check(cfg)
    assert rec.calls[-1] == ("focus", "work", "rdp", True), "renewed while they stay"
    rec.clients["work"] = 0
    await daemon.idle_check(cfg)
    assert rec.calls[-1] == ("focus", "work", "rdp", False), "and given back when they leave"
    n = len(rec.calls)
    await daemon.idle_check(cfg)
    assert len(rec.calls) == n

    # A web viewer is a client of the screen too, but it manages the focus itself.
    class Ws:
        pass
    ws = Ws()
    api.ws_box[ws] = "qa"
    rec.clients["qa"] = 1
    await daemon.idle_check(cfg), await daemon.idle_check(cfg)
    assert not [c for c in rec.calls if c[1] == "qa"]


@pytest.mark.asyncio
async def test_stopped_boxes_and_dead_browsers_are_left_alone(rec):
    cfg = cfg_with()
    work, qa = cfg.boxes["work"], cfg.boxes["qa"]
    work.state_dir.mkdir(parents=True)
    (work.state_dir / "stopped").touch()
    rec.browser_up["qa"] = False  # crashed: the supervisor's job, not a reason to mark it asleep
    idle_for("work", 500), idle_for("qa", 500)
    assert await daemon.idle_check(cfg) == [] and rec.calls == []


def short_of_memory(rec, percent: float = 91.0) -> None:
    rec.memory = {"used_mb": 40.96 * percent, "limit_mb": 4096.0, "percent": percent}


@pytest.mark.asyncio
async def test_under_memory_pressure_playwright_goes_first_then_the_box_unused_the_longest(rec):
    cfg = cfg_with()
    idle_for("work", 10), idle_for("qa", 20)
    assert await daemon.pressure_check(cfg) == [] and rec.calls == [], "24 % is no pressure"

    short_of_memory(rec)
    rec.children = 2
    done = await daemon.pressure_check(cfg)
    assert rec.calls == [("retire", 2)] and "Playwright" in done[0] and "91 %" in done[0], "the cheap thing first"

    done = await daemon.pressure_check(cfg)
    assert rec.calls[-1] == ("sleep", "qa") and rec.why["qa"] == "memory" and rec.slept == ["qa"]
    assert "qa" in done[0] and "300 MB freed" in done[0], "one box per pass: the one unused the longest"
    done = await daemon.pressure_check(cfg)
    assert rec.calls[-1] == ("sleep", "work"), "still short: the next one"
    n = len(rec.calls)
    assert "nothing can be put to sleep" in (await daemon.pressure_check(cfg))[0]
    assert await daemon.pressure_check(cfg) == [] and len(rec.calls) == n, "said once, not every pass"


@pytest.mark.asyncio
async def test_memory_pressure_never_sleeps_a_box_in_use_or_set_never_to_sleep(rec):
    cfg = cfg_with(qa=0)  # qa never sleeps
    short_of_memory(rec)
    now = runtime.time.time()
    for reason in ("just used", "busy session", "recent session", "viewer", "rdp"):
        idle_for("work", 0.5 if reason == "just used" else 30), idle_for("qa", 500)
        rec.sessions["work"] = {"busy session": [{"id": "s", "busy": True, "last_used": now - 900}],
                                "recent session": [{"id": "s", "busy": False, "last_used": now - 60}]}.get(reason, [])
        rec.clients["work"] = 1 if reason == "rdp" else 0

        class Ws:
            pass
        ws = Ws()
        if reason == "viewer":
            api.ws_box[ws] = "work"
        await daemon.pressure_check(cfg)
        assert not [c for c in rec.calls if c[0] == "sleep"], reason
        api.ws_box.clear()

    # A session that has been quiet for a while does not protect the box, even with windows open.
    rec.clients["work"] = 0
    rec.sessions["work"] = [{"id": "s", "busy": False, "windows": 2, "last_used": now - 300}]
    idle_for("work", 5)
    monkeypatch_stuck = daemon._pressure_stuck
    assert monkeypatch_stuck, "it had said that nothing could be freed"
    await daemon.pressure_check(cfg)
    assert rec.calls == [("sleep", "work")] and rec.why["work"] == "memory"


@pytest.mark.asyncio
async def test_memory_pressure_can_be_turned_off_and_waits_between_actions(rec, monkeypatch):
    cfg = cfg_with()
    idle_for("work", 10), idle_for("qa", 20)
    short_of_memory(rec, 99)
    cfg.memory_pressure_percent = 0
    assert await daemon.pressure_check(cfg) == [] and rec.calls == []
    cfg.memory_pressure_percent = 80
    rec.memory = {"used_mb": None, "limit_mb": None, "percent": None}
    assert await daemon.pressure_check(cfg) == [], "memory that cannot be read is not pressure"

    short_of_memory(rec, 85)
    monkeypatch.setattr(daemon, "PRESSURE_EVERY_S", 60)
    await daemon.pressure_check(cfg), await daemon.pressure_check(cfg)
    assert rec.calls == [("sleep", "qa")], "the numbers are read again before the next box goes"


@pytest.mark.asyncio
async def test_a_handoff_waiting_for_the_person_keeps_its_box_awake(rec):
    """The person may be mid sign-in on the box's screen from a phone, with the viewer closed for a moment:
    neither the idle sleep nor memory pressure may reload the page under them. Once answered, sleep resumes."""
    from trumanbox import handoff
    cfg = cfg_with()
    item = handoff.create("work", "takeover", "Sign in to x.com", session="s1")
    idle_for("work", 500), idle_for("qa", 10)
    await daemon.idle_check(cfg)
    assert ("sleep", "work") not in rec.calls and ("sleep", "qa") not in rec.calls

    short_of_memory(rec)
    done = await daemon.pressure_check(cfg)
    assert ("sleep", "work") not in rec.calls, "pressure picks another box, even one used more recently"
    assert rec.calls[-1] == ("sleep", "qa") and "qa" in done[0]

    handoff.answer(item["id"], "done")
    idle_for("work", 500)
    rec.memory = {"used_mb": 1000.0, "limit_mb": 4096.0, "percent": 24.4}
    await daemon.idle_check(cfg)
    assert ("sleep", "work") in rec.calls, "answered: the box sleeps by the usual rules"


@pytest.mark.asyncio
async def test_an_agent_cannot_put_to_sleep_a_box_with_a_pending_handoff(rec):
    from trumanbox import handoff
    cfg = cfg_with()
    handoff.create("work", "code", "SMS code", session="s1")
    slept, reason = await api.sleep_box(cfg.boxes["work"])
    assert not slept and "handoff" in reason and rec.calls == []
