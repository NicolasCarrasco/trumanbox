"""settings.json (trumanbox/settings.py): precedence, validation that never crashes, hot reload, per-box pins,
the panel routes (person only), the CLI and what agents may read."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from trumanbox import api, cli, config, settings, vault
from trumanbox.mcp import guard, session as sessions

from test_api import anonymous, bearer, client, do_setup, fake  # noqa: F401
from test_mcp_hub import Hub, http, setup  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def data(monkeypatch, tmp_path):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    for s in settings.SPEC:
        if s.env:
            monkeypatch.delenv(s.env, raising=False)
    settings._cache.clear()
    return tmp_path / "data"


def write(doc) -> None:
    p = settings.path()
    p.parent.mkdir(parents=True, exist_ok=True)
    text = doc if isinstance(doc, str) else json.dumps(doc)
    p.write_text(text)
    st = p.stat()  # make sure the change is seen even within the same mtime tick
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))


def test_defaults_without_a_file(data):
    assert settings.get("pace") == "natural" and settings.get("activity.max_mb") == 15
    assert settings.resolve("activity.max_days") == (7, "default")
    assert settings.load().problems == []


def test_precedence_env_over_box_over_file_over_default(data, monkeypatch):
    write({"activity": {"enabled": False, "max_mb": 3}, "boxes": {"work": {"activity": {"enabled": True}}}})
    assert settings.resolve("activity.max_mb") == (3, "file")
    assert settings.resolve("activity.enabled") == (False, "file")
    assert settings.resolve("activity.enabled", "work") == (True, "box")
    assert settings.resolve("activity.enabled", "other") == (False, "file")
    monkeypatch.setenv("TRUMANBOX_ACTIVITY", "1")
    assert settings.resolve("activity.enabled", "other") == (True, "env")
    monkeypatch.setenv("TRUMANBOX_ACTIVITY_MAX_MB", "nope")  # a bad env value is ignored, not fatal
    assert settings.resolve("activity.max_mb") == (3, "file")


def test_bad_values_fall_back_and_unknown_keys_warn_never_crash(data, caplog):
    write({"pace": "warp", "screen": "big", "frobnicate": 1, "activity": {"max_mb": -5, "max_days": 3},
           "boxes": {"work": {"locale": "es", "pace": 7}, "BAD NAME": {}}})
    loaded = settings.load()
    levels = {p["key"]: p["level"] for p in loaded.problems}
    assert levels["frobnicate"] == "warning" and levels["boxes.work.locale"] == "warning"
    assert levels["pace"] == levels["screen"] == levels["activity.max_mb"] == "error"
    assert levels["boxes.work.pace"] == "error" and levels["boxes.BAD NAME"] == "error"
    assert settings.get("pace") == "natural" and settings.get("screen") == "1600x1000"
    assert settings.get("activity.max_mb") == 15 and settings.get("activity.max_days") == 3
    assert "settings.json" in caplog.text
    write("{ not json")
    assert settings.get("activity.max_days") == 7 and settings.load().problems[0]["level"] == "error"
    write("[1, 2]")
    assert settings.get("activity.max_days") == 7


def test_hot_reload_on_change(data):
    write({"activity": {"max_days": 2}})
    assert settings.get("activity.max_days") == 2
    write({"activity": {"max_days": 9}})
    assert settings.get("activity.max_days") == 9
    settings.path().unlink()
    assert settings.get("activity.max_days") == 7


def test_set_and_unset_keep_the_rest_of_the_file(data):
    write({"$schema": "x", "custom_note": "kept", "activity": {"max_mb": 4}})
    settings.set_value("activity.max_days", 30)
    settings.set_value("pace", "fast", box="work")
    doc = json.loads(settings.path().read_text())
    assert doc["custom_note"] == "kept" and doc["activity"] == {"max_mb": 4, "max_days": 30}
    assert doc["boxes"] == {"work": {"pace": "fast"}}
    with pytest.raises(settings.Invalid):
        settings.set_value("activity.max_days", 0)
    with pytest.raises(settings.Invalid):
        settings.set_value("locale", "es", box="work")  # not a per-box setting
    with pytest.raises(settings.Invalid):
        settings.set_value("nope", 1)
    assert settings.unset_value("pace", box="work") and "boxes" not in json.loads(settings.path().read_text())
    assert settings.unset_value("activity.max_mb") and not settings.unset_value("activity.max_mb")
    write("{ broken")
    with pytest.raises(settings.Invalid):  # a broken file is not overwritten key by key
        settings.set_value("pace", "fast")


def test_parse_value_from_a_command_line():
    by = settings.BY_KEY
    assert settings.parse_value(by["activity.enabled"], "false") is False
    assert settings.parse_value(by["activity.max_mb"], "2.5") == 2.5
    assert settings.parse_value(by["pace"], "fast") == "fast"
    assert settings.parse_value(by["agent_allow_pages"], "chrome://gpu, chrome://flags") == ["chrome://gpu", "chrome://flags"]
    assert settings.parse_value(by["vault.auto_lock_minutes"], "null") is None
    assert settings.parse_value(by["screen"], "1920x1080") == "1920x1080"
    with pytest.raises(settings.Invalid):
        settings.parse_value(by["activity.max_days"], "1.5")


def test_the_committed_schema_matches_the_table():
    committed = json.loads((ROOT / "docs" / "settings.schema.json").read_text())
    assert committed == json.loads(json.dumps(settings.json_schema())), \
        "run: python -c 'import json,trumanbox.settings as s; print(json.dumps(s.json_schema(), indent=2))' > docs/settings.schema.json"


def test_every_setting_is_documented_in_both_languages():
    for doc in (ROOT / "docs" / "settings.md", ROOT / "docs" / "es" / "settings.md"):
        text = doc.read_text()
        missing = [s.key for s in settings.SPEC if f"`{s.key}`" not in text]
        assert not missing, f"{doc} lacks {missing}"


def test_settings_json_wins_over_config_toml_and_is_not_copied_into_it(data):
    cfg = config.load()
    config.add_box(cfg, "work")
    cfg.idle_sleep_minutes = 45
    config.save(cfg)
    write({"idle_sleep_minutes": 90, "screen": "1280x800", "boxes": {"work": {"pace": "fast", "screen": "1920x1080"}}})
    cfg = config.load()
    assert cfg.idle_sleep_minutes == 90 and cfg.screen == "1280x800" and cfg.boxes["work"].pace == "fast"
    assert config.screen_of(cfg, cfg.boxes["work"]) == "1920x1080"
    config.save(cfg)  # what settings.json says stays there
    raw = config.path().read_text()
    assert "idle_sleep_minutes = 45" in raw and 'pace = "fast"' not in raw and 'screen = "1600x1000"' in raw
    settings.path().unlink()
    cfg = config.load()
    assert cfg.idle_sleep_minutes == 45 and cfg.boxes["work"].pace == "natural"


def test_top_level_box_fields_are_defaults_of_new_boxes_and_per_box_pins(data):
    write({"pace": "fast", "autonomy": "full", "show_pointer": False, "boxes": {"shop": {"autonomy": "ask"}}})
    cfg = config.load()
    work = config.add_box(cfg, "work")
    shop = config.add_box(cfg, "shop")
    assert (work.pace, work.autonomy, work.show_pointer) == ("fast", "full", False)
    assert shop.autonomy == "ask"
    config.update_box(cfg, "work", pace="natural")  # not pinned: the person or an agent may change it
    with pytest.raises(config.Pinned):
        config.update_box(cfg, "shop", autonomy="full")
    config.update_box(cfg, "shop", autonomy="ask")  # the same value is fine


def test_guard_and_hidden_tools_follow_the_settings(data, monkeypatch):
    assert not guard.agent_may_open("chrome://gpu") and "browser_run_code_unsafe" in sessions.hidden_tools()
    write({"agent_allow_pages": ["chrome://gpu", "chrome://password-manager"], "allow_run_code": True})
    assert guard.agent_may_open("chrome://gpu")
    assert not guard.agent_may_open("chrome://password-manager"), "credential pages stay closed whatever the setting"
    assert sessions.hidden_tools() == frozenset()
    write({})
    monkeypatch.setenv("TRUMANBOX_AGENT_ALLOW_PAGES", "chrome://flags")
    monkeypatch.setenv("TRUMANBOX_ALLOW_RUN_CODE", "1")  # the environment variables keep working
    assert guard.agent_may_open("chrome://flags") and sessions.hidden_tools() == frozenset()


def test_vault_auto_lock_from_settings(data, monkeypatch):
    monkeypatch.setattr(vault, "passphrase_mode", lambda: True)
    monkeypatch.setattr(vault, "_read_wrapped", lambda: {"auto_lock_minutes": 5})
    assert vault.status()["auto_lock_minutes"] == 5 and vault.status()["auto_lock_fixed"] is False
    write({"vault": {"auto_lock_minutes": 60}})
    assert vault.status()["auto_lock_minutes"] == 60 and vault.status()["auto_lock_fixed"] is True


def test_alerts_can_be_turned_off_per_box(data):
    from trumanbox import alerts
    write({"boxes": {"quiet": {"alerts": {"enabled": False}}}})
    alerts.record("quiet", "secret_filled", secret="rut")
    alerts.record("work", "secret_filled", secret="rut")
    assert alerts.recent("quiet") == [] and len(alerts.recent("work")) == 1


def test_update_check_is_on_by_default_and_can_be_turned_off(data, monkeypatch):
    assert settings.resolve("update_check") == (True, "default")
    write({"update_check": "no"})  # not a boolean: ignored, with a problem, never a crash
    assert settings.get("update_check") is True and settings.load().problems[0]["key"] == "update_check"
    write({"update_check": False})
    assert settings.resolve("update_check") == (False, "file")
    monkeypatch.setenv("TRUMANBOX_UPDATE_CHECK", "1")
    assert settings.resolve("update_check") == (True, "env")
    monkeypatch.setenv("TRUMANBOX_UPDATE_CHECK", "0")
    assert settings.resolve("update_check") == (False, "env")
    assert not settings.BY_KEY["update_check"].per_box and not settings.BY_KEY["update_check"].agent


# ---------------------------------------------------------------------- panel routes

@pytest.mark.asyncio
async def test_panel_reads_and_writes_settings_and_agents_get_401(client):  # noqa: F811
    await do_setup(client)
    doc = await (await client.get("/api/settings")).json()
    assert doc["path"].endswith("settings.json") and {s["key"] for s in doc["spec"]} >= {"pace", "activity.max_mb"}
    assert doc["effective"]["activity.max_mb"] == {"value": 15, "source": "default"}
    assert doc["boxes"]["work"]["autonomy"]["source"] == "config"

    r = await client.put("/api/settings", json={"set": {"activity.max_days": 3, "pace": "fast"}})
    assert r.status == 200, await r.text()
    got = await r.json()
    assert got["effective"]["activity.max_days"] == {"value": 3, "source": "file"}
    r = await client.put("/api/settings", json={"set": {"autonomy": "full"}, "box": "work"})
    assert r.status == 200 and (await r.json())["boxes"]["work"]["autonomy"] == {"value": "full", "source": "box"}
    assert config.load().boxes["work"].autonomy == "full"
    # pinned: the panel's box settings cannot change it any more
    r = await client.patch("/api/boxes/work", json={"autonomy": "ask"})
    assert r.status == 409 and "settings.json" in (await r.json())["error"]

    r = await client.put("/api/settings", json={"set": {"activity.max_days": 0}})
    assert r.status == 400 and settings.get("activity.max_days") == 3, "nothing is written on an error"
    r = await client.put("/api/settings", json={"set": {"activity.max_days": 4}, "unset": ["no.such.key"]})
    assert r.status == 400 and settings.get("activity.max_days") == 3, "a bad unset writes nothing either"
    r = await client.put("/api/settings", json={"set": {"pace": "fast", "activity.max_days": 4}, "box": "work"})
    assert r.status == 400 and "pace" not in settings.load().boxes.get("work", {}), \
        "a key that is not per box writes nothing"
    r = await client.put("/api/settings", json={"text": '{"pace": "warp"}'})
    body = await r.json()
    assert r.status == 400 and body["problems"][0]["key"] == "pace"
    r = await client.post("/api/settings/validate", json={"text": '{"unknown_key": 1}'})
    assert (await r.json()) == {"ok": True, "problems": [{"level": "warning", "key": "unknown_key",
                                                          "message": "unknown setting unknown_key: ignored"}]}
    r = await client.put("/api/settings", json={"text": '{"activity": {"max_mb": 2}, "mine": true}'})
    assert r.status == 200 and settings.get("activity.max_mb") == 2 and "pace" not in settings.load().values

    async with await anonymous(client) as anon:
        assert (await anon.get("/api/settings", headers=bearer())).status == 401
        assert (await anon.put("/api/settings", headers=bearer(), json={"set": {"allow_run_code": True}})).status == 401
        assert (await anon.get("/api/activity", headers=bearer())).status == 401
        assert (await anon.get("/api/activity.jsonl", headers=bearer())).status == 401
        assert (await anon.delete("/api/activity", headers=bearer())).status == 401
    assert settings.get("allow_run_code") is False


@pytest.mark.asyncio
async def test_agents_read_their_settings_but_never_security_ones_and_cannot_change_pins(http):  # noqa: F811
    await setup(http, {"name": "work"})
    write({"allow_run_code": True, "agent_allow_pages": ["chrome://gpu"], "screen": "1920x1080",
           "boxes": {"work": {"autonomy": "ask"}}})
    c = Hub(http)
    await c.initialize()
    info = (await c.tool("box_info", {"box": "work"}))["data"]
    assert info["settings"]["screen"] == "1920x1080" and info["settings"]["activity.enabled"] is True
    assert not set(info["settings"]) & {s.key for s in settings.SPEC if s.security}
    assert (await c.tool("box_update", {"box": "work", "autonomy": "full"}))["code"] == "setting_pinned"
    assert (await c.tool("box_update", {"box": "work", "pace": "fast"}))["isError"] is False, "pace stays the agent's"
    assert config.load().boxes["work"].autonomy == "ask"


# ---------------------------------------------------------------------- CLI

def test_cli_settings(data, capsys):
    cli.main(["settings", "path"])
    assert capsys.readouterr().out.strip() == str(settings.path())
    cli.main(["settings", "set", "activity.max_mb", "5"])
    cli.main(["settings", "set", "pace", "fast", "--box", "work"])
    cli.main(["settings", "get", "activity.max_mb", "--json"])
    assert capsys.readouterr().out.strip().splitlines()[-1] == "5"
    cli.main(["settings", "show", "--json"])
    shown = json.loads(capsys.readouterr().out)
    assert shown["effective"]["activity.max_mb"] == {"value": 5, "source": "file"}
    cli.main(["settings", "validate"])
    assert "ok" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["settings", "set", "activity.max_mb", "lots"])
    with pytest.raises(SystemExit):
        cli.main(["settings", "set", "nope", "1"])
    bad = data / "bad.json"
    bad.write_text('{"pace": 1}')
    with pytest.raises(SystemExit) as exc:
        cli.main(["settings", "validate", str(bad)])
    assert exc.value.code == 1
    cli.main(["settings", "unset", "pace", "--box", "work"])
    assert "removed" in capsys.readouterr().out
    cli.main(["settings", "show"])
    assert "activity.max_mb" in capsys.readouterr().out


def test_ensure_file_writes_only_the_schema_reference(data):
    settings.ensure_file()
    assert json.loads(settings.path().read_text()) == {"$schema": settings.SCHEMA_URL}
    settings.set_value("activity.max_days", 2)
    settings.ensure_file()  # never overwrites
    assert settings.get("activity.max_days") == 2


@pytest.mark.asyncio
async def test_the_panel_state_carries_update_check(client, data):  # noqa: F811
    await do_setup(client)
    assert (await (await client.get("/api/state")).json())["update_check"] is True
    settings.set_value("update_check", False)
    assert (await (await client.get("/api/state")).json())["update_check"] is False
