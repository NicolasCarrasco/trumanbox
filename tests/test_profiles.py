"""Chrome profiles in a box (trumanbox/profiles.py): reading Local State, the pin and its migration, the
command line, sync off for one box, and what the panel's API says and accepts. The behaviour of a real Chrome
(where CDP opens new tabs) is described in docs/ARCHITECTURE.md, "Chrome profiles"."""
from __future__ import annotations

import json

import pytest

from trumanbox import api, config, profiles, runtime
from trumanbox.config import Box

from test_api import client, do_setup, fake  # noqa: F401  (fixtures)

LOCAL_STATE = {
    "profile": {
        "last_used": "Profile 1",
        "last_active_profiles": ["Profile 1"],
        "info_cache": {
            "Default": {"name": "Person 1", "user_name": "", "is_using_default_name": True,
                        "is_consented_primary_account": False},
            "Profile 1": {"name": "Person 2", "user_name": "ana@example.com", "is_using_default_name": True,
                          "is_consented_primary_account": True, "gaia_name": "Ana"},
            "Profile 3": {"name": "Gone", "user_name": "old@example.com"},  # listed, but its folder was deleted
        },
    },
    "other": {"kept": True},
}


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("TRUMANBOX_RUN", str(tmp_path / "run"))
    return tmp_path


def browser_folder(box: Box, local_state: dict | None = LOCAL_STATE, folders=("Default", "Profile 1")) -> None:
    box.profile_dir.mkdir(parents=True, exist_ok=True)
    for name in folders:
        (box.profile_dir / name).mkdir(exist_ok=True)
    if local_state is not None:
        (box.profile_dir / "Local State").write_text(json.dumps(local_state))


def saved_box(name="work", **kw) -> Box:
    cfg = config.load()
    box = config.add_box(cfg, name)
    if kw:
        box = config.update_box(cfg, name, **kw)
    config.save(cfg)
    return box


# ---------------------------------------------------------------- reading Local State

def test_profiles_are_read_from_local_state(data):
    box = Box(name="work", index=1)
    browser_folder(box)
    assert profiles.listing(box) == [
        {"dir": "Default", "name": "Person 1", "account": "", "sync": False},
        {"dir": "Profile 1", "name": "ana@example.com", "account": "ana@example.com", "sync": True},
    ], "the account stands for Chrome's default name; a profile whose folder is gone is left out"
    assert profiles.guess(box) == "Profile 1"
    assert profiles.summary(box)["account"] == "ana@example.com"
    assert profiles.short(box) == 'Chrome profile "ana@example.com" (signed in to Chrome as ana@example.com, sync on)'


def test_a_box_with_no_browser_data_has_default(data):
    box = Box(name="new", index=2)
    assert profiles.listing(box) == [] and profiles.guess(box) == "Default"
    assert profiles.summary(box) == {"dir": "Default", "name": "Default", "account": "", "sync": False}
    browser_folder(box, {"profile": {"last_used": "Profile 9"}})  # last used, but no such folder
    assert profiles.guess(box) == "Default"
    browser_folder(box, {"profile": {"last_used": "../../etc"}}, folders=())
    assert profiles.guess(box) == "Default", "only Chrome's own folder names"
    (box.profile_dir / "Local State").write_text("{not json")
    assert profiles.listing(box) == [] and profiles.guess(box) == "Default"


def test_a_pin_wins_over_what_chrome_used_last(data):
    box = Box(name="work", index=1, chrome_profile="Default")
    browser_folder(box)
    assert profiles.pinned(box) == "Default" and profiles.folder(box) == box.profile_dir / "Default"
    assert profiles.short(box) == 'Chrome profile "Person 1"'


# ---------------------------------------------------------------- config and the first pin

def test_config_keeps_the_pin_and_sync(data):
    saved_box("work", chrome_profile="Profile 1", chrome_sync=False)
    saved_box("home")
    text = config.path().read_text()
    assert 'chrome_profile = "Profile 1"' in text and "chrome_sync = false" in text
    assert text.count("chrome_") == 2, "defaults are not written"
    cfg = config.load()
    assert (cfg.boxes["work"].chrome_profile, cfg.boxes["work"].chrome_sync) == ("Profile 1", False)
    assert (cfg.boxes["home"].chrome_profile, cfg.boxes["home"].chrome_sync) == ("", True)
    for bad in ({"chrome_profile": "../x"}, {"chrome_profile": "Profile 1/.."}, {"chrome_profile": 1},
                {"chrome_profile": "Guest Profile"}, {"chrome_sync": "no"}):
        with pytest.raises(ValueError):
            config.update_box(cfg, "work", **bad)


def test_the_first_start_pins_the_profile_chrome_used_last_and_keeps_it(data):
    box = saved_box("work")
    browser_folder(box)
    assert runtime._with_profile(box).chrome_profile == "Profile 1"
    assert config.load().boxes["work"].chrome_profile == "Profile 1", "saved in config.toml"
    # the person opens the other profile by hand: Chrome now says Default was used last
    browser_folder(box, {**LOCAL_STATE, "profile": {**LOCAL_STATE["profile"], "last_used": "Default"}})
    stale = Box(name="work", index=box.index)  # what a caller that loaded the config earlier holds
    assert runtime._with_profile(stale).chrome_profile == "Profile 1", "the pin stays; it is read afresh"
    assert config.pin_chrome_profile("work", "Default").chrome_profile == "Profile 1", "never overwritten"


def test_a_new_box_is_pinned_to_default(data):
    box = saved_box("fresh")
    assert runtime._with_profile(box).chrome_profile == "Default"


# ---------------------------------------------------------------- the browser's command line and files

def test_the_command_line_names_the_profile_and_sync_off_only_when_asked(data):
    args = runtime.browser_args(Box(name="w", index=1, chrome_profile="Profile 1"), 800, 600, sandbox=True)
    assert "--profile-directory=Profile 1" in args and "--disable-sync" not in args
    args = runtime.browser_args(Box(name="w", index=1, chrome_sync=False), 800, 600, sandbox=True)
    assert "--profile-directory=Default" in args and "--disable-sync" in args
    assert not any("BrowserSignin" in a or "signin" in a.lower() for a in args), "never signs anyone out"


def test_sync_off_forbids_new_profiles_in_that_box_only(data):
    work, home = Box(name="work", index=1), Box(name="home", index=2)
    browser_folder(work)
    browser_folder(home)
    profiles.set_add_person(work, False)
    state = json.loads((work.profile_dir / "Local State").read_text())
    assert state["profile"]["add_person_enabled"] is False
    assert state["other"] == {"kept": True} and state["profile"]["info_cache"] == LOCAL_STATE["profile"]["info_cache"]
    assert "add_person_enabled" not in json.loads((home.profile_dir / "Local State").read_text())["profile"]
    profiles.set_add_person(work, True)
    assert "add_person_enabled" not in json.loads((work.profile_dir / "Local State").read_text())["profile"]
    fresh = Box(name="fresh", index=3)
    profiles.set_add_person(fresh, True)
    assert not (fresh.profile_dir / "Local State").exists(), "nothing written when there is nothing to undo"
    profiles.set_add_person(fresh, False)
    assert json.loads((fresh.profile_dir / "Local State").read_text()) == {"profile": {"add_person_enabled": False}}


def test_downloads_and_startup_go_to_the_pinned_profile(data):
    box = Box(name="work", index=1, chrome_profile="Profile 1")
    browser_folder(box)
    runtime._write_prefs(box)
    prefs = json.loads((box.profile_dir / "Profile 1" / "Preferences").read_text())
    assert prefs["download"]["default_directory"] == str(box.downloads_dir)
    assert not (box.profile_dir / "Default" / "Preferences").exists()


@pytest.mark.asyncio
async def test_keep_profile_does_nothing_without_a_record_of_this_browser(data):
    assert await runtime.keep_profile(Box(name="work", index=1)) == "unknown"


# ---------------------------------------------------------------- the panel's API

@pytest.mark.asyncio
async def test_the_state_lists_profiles_and_the_panel_changes_the_pin(client, monkeypatch):  # noqa: F811
    await do_setup(client)
    box = config.load().boxes["work"]
    browser_folder(box)
    restarted = []

    async def restart(b):
        restarted.append((b.name, b.chrome_profile, b.chrome_sync))
        return True

    monkeypatch.setattr(runtime, "restart_browser", restart)
    state = await (await client.get("/api/state")).json()
    item = state["boxes"][0]
    assert item["chrome_profile"]["dir"] == "Profile 1" and item["chrome_profile"]["account"] == "ana@example.com"
    assert [p["dir"] for p in item["chrome_profiles"]] == ["Default", "Profile 1"] and item["chrome_sync"] is True

    r = await client.patch("/api/boxes/work", json={"chrome_profile": "Default"})
    assert r.status == 200, await r.text()
    body = await r.json()
    assert body["restarted"] is True and body["box"]["chrome_profile"]["dir"] == "Default"
    assert restarted == [("work", "Default", True)] and config.load().boxes["work"].chrome_profile == "Default"
    assert (await client.patch("/api/boxes/work", json={"chrome_profile": "Profile 7"})).status == 400
    assert (await client.patch("/api/boxes/work", json={"chrome_profile": "../../x"})).status == 400
    r = await client.patch("/api/boxes/work", json={"chrome_sync": False})
    assert r.status == 200 and (await r.json())["box"]["chrome_sync"] is False
    assert restarted[-1] == ("work", "Default", False)
    restarted.clear()
    assert (await client.patch("/api/boxes/work", json={"purpose": "x"})).status == 200
    assert restarted == [], "other settings do not restart the browser"
    assert api.CHROME_KEYS == ("chrome_profile", "chrome_sync")


@pytest.mark.asyncio
async def test_devtools_http_answers_do_not_wait_for_a_close_that_never_comes(data, monkeypatch):
    """Chrome keeps the connection open whatever "Connection: close" says: the body is read by its length."""
    import asyncio
    import time

    async def serve(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b'HTTP/1.1 200 OK\r\nContent-Length:2\r\nContent-Type:application/json\r\n\r\n[]')
        await writer.drain()
        await asyncio.sleep(10)  # and never closes

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    box = Box(name="work", index=port - config.CDP_BASE)
    started = time.monotonic()
    try:
        assert await runtime._cdp_http(box, "GET", "/json/list") == b"[]"
        assert time.monotonic() - started < 1
    finally:
        server.close()
