"""Registry, focus and exclusive lock of a box (no browser)."""
from __future__ import annotations

import json
import time

import pytest

from trumanbox.mcp import windows
from trumanbox.mcp.windows import BoxError, BoxState


@pytest.fixture
def live():
    return {"a", "b", "c"}


@pytest.fixture
def state(tmp_path, live):
    return BoxState("work", tmp_path / "state", lambda sid: sid in live)


def code(fn, *args, **kwargs) -> str:
    with pytest.raises(BoxError) as e:
        fn(*args, **kwargs)
    return e.value.code


def test_registry_tracks_owners(state, live):
    state.register("T1", "a")
    state.register("T2", "a")
    state.register("T3", "b")
    assert state.owned_by("a") == {"T1", "T2"} and state.owner("T3") == "b"
    assert state.owns("a", "T1") and not state.owns("a", "T3") and state.owner("nope") is None
    state.forget(["T1"])
    assert state.owned_by("a") == {"T2"}
    saved = json.loads((state.dir / "windows.json").read_text())
    assert set(saved["windows"]) == {"T2", "T3"}


def test_orphans_are_tabs_of_sessions_that_are_gone(state, live):
    state.register("T1", "a")
    state.register("T2", "b")
    state.register("T3", "b")
    live.discard("b")
    assert state.owner("T2") is None, "a dead session owns nothing"
    assert state.orphans(live_targets={"T1", "T2"}) == ["T2"], "T3 is already gone from the browser"
    assert set(state.windows) == {"T1"}


def test_registry_survives_a_restart_so_leftovers_can_be_closed(state, tmp_path):
    state.register("T1", "a")
    again = BoxState("work", tmp_path / "state", lambda sid: False)
    assert again.orphans() == ["T1"]


def test_focus_has_one_holder_and_expires(state):
    f = state.take_focus("a", "agent a", "T1", 60, "test")
    assert f["target"] == "T1" and state.focus()["session"] == "a"
    assert state.focus_of_other("a") is None and state.focus_of_other("b")["who"] == "agent a"
    assert code(state.take_focus, "b", "agent b", "T2", 60, "test") == "focus_held"
    assert not state.release_focus("b") and state.focus()
    assert state.release_focus("a") and state.focus() is None
    state.take_focus("b", "agent b", "T2", 0.05, "test")
    time.sleep(0.1)
    assert state.focus() is None, "an expired focus is free"
    state.take_focus("a", "agent a", "T1", 60, "test")


def test_taking_focus_again_never_shortens_it(state):
    long = state.take_focus("a", "agent a", "T1", 600, "box_focus")["until"]
    again = state.take_focus("a", "agent a", "T1", 120, "screen tools")
    assert again["until"] == long and again["reason"] == "screen tools"


def test_a_screen_call_holds_the_screen_only_while_it_runs(state):
    held = state.take_focus("a", "agent a", "T1", 120, "screen tools", implicit=True)
    assert held["implicit"] and code(state.take_focus, "b", "agent b", "T2", 120, "screen tools", implicit=True) == "focus_held"
    state.end_implicit("a", 0.05)
    assert state.focus()["session"] == "a", "a short grace for the same session's next call"
    state.end_implicit("b", 600)
    assert state.focus()["until"] - time.time() < 1, "only the holder's own call can end the hold"
    time.sleep(0.06)
    assert state.focus() is None
    assert state.take_focus("b", "agent b", "T2", 120, "screen tools", implicit=True)["session"] == "b"


def test_a_screen_call_never_weakens_an_explicit_hold(state):
    explicit = state.take_focus("a", "agent a", "T1", 600, "requested by the session")["until"]
    during = state.take_focus("a", "agent a", "T9", 120, "screen tools", implicit=True)
    assert "implicit" not in during and during["until"] == explicit and during["target"] == "T9"
    state.end_implicit("a", 5)
    assert state.focus()["until"] == explicit, "box_focus acquire keeps its minutes through screen_* calls"
    assert code(state.take_focus, "b", "agent b", "T2", 120, "screen tools", implicit=True) == "focus_held"


def test_an_explicit_hold_replaces_an_implicit_one_of_the_same_session(state):
    state.take_focus("a", "agent a", "T1", 120, "screen tools", implicit=True)
    f = state.take_focus("a", "agent a", "T1", 600, "requested by the session")
    assert "implicit" not in f and f["until"] - time.time() > 500
    state.end_implicit("a", 1)
    assert state.focus()["until"] - time.time() > 500


def test_a_person_takes_the_screen_from_a_running_screen_call(state):
    state.take_focus("a", "agent a", "T1", 120, "screen tools", implicit=True)
    person = state.take_focus(None, "viewer", None, 600, "person in the viewer", force=True)
    assert "implicit" not in person
    state.end_implicit("a", 5)
    assert state.focus()["session"] is None and state.focus()["until"] - time.time() > 500


def test_box_view_marks_the_hold_as_waiting_for_a_person(state):
    f = state.take_focus("a", "agent a", "T1", 600, "the session asked for a person", needs_person=True)
    assert f["needs_person"]
    assert state.take_focus("a", "agent a", "T1", 120, "screen tools", implicit=True)["needs_person"]
    assert state.take_focus("a", "agent a", "T1", 600, "requested by the session")["needs_person"], "still waiting"
    state.release_focus("a")
    assert "needs_person" not in state.take_focus("a", "agent a", "T1", 600, "requested by the session")
    state.take_focus("a", "agent a", "T1", 600, "x", needs_person=True)
    assert "needs_person" not in state.take_focus(None, "viewer", None, 600, "person in the viewer", force=True)


def test_focus_of_a_closed_session_is_free(state, live):
    state.take_focus("a", "agent a", "T1", 600, "test")
    live.discard("a")
    assert state.focus() is None
    state.take_focus("b", "agent b", None, 60, "test")


def test_a_person_takes_the_focus_by_force_and_it_ends_with_the_daemon(state, tmp_path):
    state.take_focus("a", "agent a", "T1", 600, "test")
    f = state.take_focus(None, "admin", None, 600, "person in the viewer", force=True)
    assert f["session"] is None and state.focus_of_other("a")["who"] == "admin"
    assert code(state.take_focus, "a", "agent a", "T1", 60, "test") == "focus_held"
    assert (tmp_path / "state" / "focus.json").exists()
    assert state.release_focus(None) and state.focus() is None
    state.take_focus(None, "admin", None, 600, "person in the viewer", force=True)
    # A new daemon has no viewer connected: nobody holds the screen until one connects again.
    again = BoxState("work", tmp_path / "state", lambda sid: True)
    assert again.focus() is None
    assert not (tmp_path / "state" / "focus.json").exists()


def test_exclusive_lock(state, live, monkeypatch):
    state.check_exclusive("b")
    lock = state.take_exclusive("a", "agent a")
    assert lock["session"] == "a"
    state.check_exclusive("a")
    assert code(state.check_exclusive, "b") == "exclusive_held"
    assert code(state.take_exclusive, "b", "agent b") == "exclusive_held"
    assert not state.release_exclusive("b")
    assert state.release_exclusive("a")
    state.take_exclusive("b", "agent b")
    live.discard("b")
    state.check_exclusive("a")  # the holder is gone: free

    live.add("b")
    state.take_exclusive("b", "agent b")
    monkeypatch.setattr(windows, "EXCLUSIVE_IDLE_MINUTES", 0)
    time.sleep(0.05)
    assert state.exclusive() is None, "an idle lock frees itself"


def test_drop_session_releases_everything(state):
    state.register("T1", "a")
    state.take_focus("a", "agent a", "T1", 60, "test")
    state.take_exclusive("a", "agent a")
    state.drop_session("a")
    assert not state.windows and state.focus() is None and state.exclusive() is None


def test_error_is_structured():
    e = BoxError("focus_held", "busy", holder="x")
    assert e.as_dict() == {"code": "focus_held", "message": "busy", "holder": "x"}


# ---------------------------------------------------------------- the pointer people watch

WINDOW, VIEWPORT = (0, 0, 1600, 1000), (1585, 913, 1.0)


def _snapshot(box: str = "360,290,80,21", title: str = "Checkout") -> dict:
    text = (f"### Page\n- Page URL: https://shop.example/pay\n- Page Title: {title}\n### Snapshot\n```yaml\n"
            f'- button "Pay" [ref=e7] [cursor=pointer] [box={box}]\n- link "Help" [ref=e70] [box=10,10,40,20]:\n```')
    return {"result": {"content": [{"type": "text", "text": text}]}}


def test_where_the_pointer_goes_and_when_there_is_nowhere_to_point():
    from trumanbox.mcp.session import pointer_spot
    assert pointer_spot(_snapshot(), "e7", WINDOW, VIEWPORT) == (400, 388, "Checkout")  # 87 px of toolbars above
    assert pointer_spot(_snapshot(), "e70", (100, 50, 1600, 1000), VIEWPORT)[:2] == (130, 157)
    assert pointer_spot(_snapshot(), "e7", WINDOW, (792.5, 456.5, 2.0))[:2] == (800, 688), "a zoomed page"
    assert pointer_spot(_snapshot("360,2000,80,21"), "e7", WINDOW, VIEWPORT) is None, "below the visible part"
    assert pointer_spot(_snapshot("-90,290,80,21"), "e7", WINDOW, VIEWPORT) is None
    assert pointer_spot(_snapshot(), "e9", WINDOW, VIEWPORT) is None, "the snapshot has no such element"
    broken = {"result": {"isError": True, "content": _snapshot()["result"]["content"]}}
    assert pointer_spot(broken, "e7", WINDOW, VIEWPORT) is None
    assert pointer_spot({"error": {"message": "gone"}}, "e7", WINDOW, VIEWPORT) is None


@pytest.mark.asyncio
async def test_the_pointer_is_skipped_silently_and_the_action_goes_on(state, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from trumanbox import config
    from trumanbox.mcp import session as sessions

    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    cfg = config.Config()
    config.add_box(cfg, "work")
    config.save(cfg)
    glides, asked = [], []

    class Runtime:
        async def glide_pointer(self, box, x, y, window, title="", person=False):
            glides.append((x, y, person))
            return True

    class Child:
        reply = _snapshot()

        async def request(self, method, params, timeout=None):
            asked.append(params["name"])
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply

    child = Child()

    async def prepare():
        return child

    async def window_of(port, target_id):
        return WINDOW, VIEWPORT

    monkeypatch.setattr(sessions.windows, "window_of", window_of)
    tab = SimpleNamespace(front_target=lambda: "T1")

    s = SimpleNamespace(gateway=SimpleNamespace(runtime=Runtime()), box=cfg.boxes["work"], id="a", state=state,
                        _prepare=prepare, filter=tab)
    show = lambda name, args: sessions.Session.show_pointer(s, name, args)  # noqa: E731

    assert await show("browser_click", {"element": "Pay", "target": "e7"}) and glides == [(400, 388, False)]
    assert await show("browser_drag", {"startTarget": "e70", "endTarget": "e7"}) and glides[-1][:2] == (30, 107)
    assert asked == ["browser_snapshot"] * 2, "a whole snapshot: the agent's references stay valid"
    for name, args in (("browser_navigate", {"url": "https://example.com"}), ("browser_click", {}),
                       ("browser_press_key", {"key": "a"}), ("browser_snapshot", {"target": "e7"}),
                       ("browser_click", {"target": "f2e7"}), ("browser_click", {"target": "#pay"})):
        assert not await show(name, args), name
    assert len(glides) == 2 and len(asked) == 2, "no element of the page itself: nothing is asked of it"

    state.take_focus("b", "codex (session b)", None, 60, "requested by the session")
    assert not await show("browser_click", {"target": "e7"}), "another session holds the screen"
    state.release_focus(force=True)
    state.take_focus(None, "viewer", None, 60, "a person is in the viewer")
    assert await show("browser_click", {"target": "e7"}) and glides[-1][2] is True, "the runtime decides: is the mouse theirs?"
    state.release_focus(force=True)

    child.reply = _snapshot("360,5000,80,21")
    assert not await show("browser_hover", {"target": "e7"}), "off screen"
    child.reply = RuntimeError("the page crashed")
    assert not await show("browser_type", {"target": "e7", "text": "x"}), "an error never reaches the caller"
    child.reply = _snapshot()

    config.save(config.update_box(cfg, "work", show_pointer=False) and cfg)
    assert not await show("browser_click", {"target": "e7"}), "the box's setting is off"
    assert config.load().boxes["work"].show_pointer is False
    config.save(config.update_box(cfg, "work", show_pointer=True) and cfg)
    monkeypatch.setattr(sessions, "SHOW_POINTER", False)
    assert not await show("browser_click", {"target": "e7"}), "TRUMANBOX_SHOW_POINTER=0"
    assert len(glides) == 3


def test_a_session_waiting_for_the_person_keeps_the_screen_past_its_minutes(tmp_path, live, caplog):
    """box_view {ask}: the person may open the link long after the hold's minutes. Until the request is answered
    (or the session ends) the screen stays that session's, so another agent cannot put its window there."""
    waiting = {"a"}
    state = BoxState("work", tmp_path / "state", lambda sid: sid in live, lambda sid: sid in waiting)
    with caplog.at_level("INFO", logger="trumanbox.mcp"):
        state.take_focus("a", "agent a", "T1", 0.05, "the session asked for a person", needs_person=True)
    assert "screen: nobody -> agent a (the session asked for a person, waits for the person)" in caplog.text
    time.sleep(0.1)
    assert state.focus()["session"] == "a" and state.focus()["until"] > time.time(), "renewed while it waits"
    assert code(state.take_focus, "b", "agent b", "T2", 60, "requested by the session") == "focus_held"
    waiting.clear()  # answered
    state.focus()["until"] = time.time() - 1
    with caplog.at_level("INFO", logger="trumanbox.mcp"):
        assert state.focus() is None, "answered: the hold ends when its time does"
    assert "screen: agent a -> nobody [time ran out]" in caplog.text
    # A hold that never asked for a person runs out as always, whatever the handoffs say.
    waiting.add("b")
    state.take_focus("b", "agent b", "T2", 0.05, "requested by the session")
    time.sleep(0.1)
    assert state.focus() is None


def test_the_person_who_arrives_gets_the_window_of_the_session_that_waits(state):
    state.take_focus("a", "agent a", "T1", 600, "the session asked for a person", needs_person=True)
    person = state.take_focus(None, "viewer", None, 600, "person in the viewer", force=True)
    assert person["session"] is None and person["target"] == "T1" and person["shown_for"] == "a"
    again = state.take_focus(None, "viewer", None, 600, "person in the viewer", force=True)
    assert again["target"] == "T1", "their renewals keep it"
    # A hold that waits for nobody leaves the person no window to keep on top.
    state.release_focus(None)
    assert state.focus() is None, "nobody waits (no handoff): the screen is free when the person leaves"
    state.take_focus("b", "agent b", "T2", 600, "requested by the session")
    assert "target" not in {k: v for k, v in state.take_focus(None, "viewer", None, 600, "x", force=True).items() if v}


def test_one_screen_call_is_not_worth_a_log_line(state, caplog):
    with caplog.at_level("INFO", logger="trumanbox.mcp"):
        state.take_focus("a", "agent a", "T1", 120, "screen tools", implicit=True)
        state.end_implicit("a", 0)
        time.sleep(0.01)
        assert state.focus() is None
    assert "screen:" not in caplog.text


def test_the_person_leaves_before_answering_and_the_screen_goes_back_to_who_waits(tmp_path, live):
    waiting = {"a"}
    state = BoxState("work", tmp_path / "state", lambda sid: sid in live, lambda sid: sid in waiting)
    state.take_focus("a", "agent a", "T1", 600, "the session asked for a person", needs_person=True)
    state.take_focus(None, "viewer", None, 600, "person in the viewer", force=True)
    assert state.release_focus(None), "the viewer closed"
    f = state.focus()
    assert f["session"] == "a" and f["who"] == "agent a" and f["target"] == "T1" and f["needs_person"]
    assert code(state.take_focus, "b", "agent b", "T2", 60, "requested by the session") == "focus_held"
    # They come back, answer and leave: now it is free.
    state.take_focus(None, "viewer", None, 600, "person in the viewer", force=True)
    waiting.clear()
    assert state.release_focus(None) and state.focus() is None
