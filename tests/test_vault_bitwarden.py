"""Linked secrets from Bitwarden: session keys held in memory (``secret env``), a locked vault reported as
such, and the ``--bitwarden`` preset. A fake ``bw`` stands in for the real CLI (tested by hand against a
throwaway Vaultwarden: docs/secrets.md). Every value below is made up.
"""
from __future__ import annotations

import json

import pytest
from aiohttp import ClientSession, CookieJar

from trumanbox import cli, vault

from test_api import bearer, client, do_setup, fake  # noqa: F401
from test_vault import data  # noqa: F401

SESSION = "fake-session-key-0000"
PASSWORD = "test-only-Pw-7f3k"
ITEM = "ae8f346a-6e2d-4ae8-9fca-311c28e9f749"

# Behaves like bw: locked (BW_NOINTERACTION set) without the right BW_SESSION; prompts otherwise.
FAKE_BW = f"""#!/bin/sh
echo "$@" >> "$BW_LOG"
[ "$1" = sync ] && {{ echo "Syncing complete."; exit 0; }}
if [ "$BW_SESSION" != "{SESSION}" ]; then
  if [ "$BW_NOINTERACTION" = true ]; then echo "Vault is locked." >&2; exit 1; fi
  printf '? Master password: [input is hidden] ' >&2; echo; exit 0
fi
[ "$1 $2 $3" = "get password {ITEM}" ] && {{ printf %s "{PASSWORD}"; exit 0; }}
[ "$1 $2" = "unlock --raw" ] && {{ printf %s "{SESSION}"; exit 0; }}
echo "Not found." >&2; exit 1
"""


@pytest.fixture
def bw(data, tmp_path, monkeypatch):  # noqa: F811
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "bw").write_text(FAKE_BW)
    (bin_dir / "bw").chmod(0o755)
    log = tmp_path / "bw.log"
    env = tmp_path / "vault.env"
    env.write_text(f"BW_LOG={log}\n")
    env.chmod(0o600)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("TRUMANBOX_VAULT_ENV_FILE", str(env))
    vault._link_env.clear()
    yield log
    vault._link_env.clear()


def test_a_locked_bitwarden_is_reported_as_locked_without_output(bw):
    entry = {"command": ["bw", "get", "password", ITEM]}
    with pytest.raises(vault.VaultUnavailable) as locked:
        vault.run_link(entry)
    assert locked.value.locked and "locked" in str(locked.value) and "Vault is locked." not in str(locked.value)
    vault.set_link_env("BW_SESSION", SESSION)
    assert vault.run_link(entry) == PASSWORD
    vault.lock()  # `trumanbox secret lock` forgets the session keys too
    assert vault.link_env_names() == []
    with pytest.raises(vault.VaultUnavailable, match="locked"):
        vault.run_link(entry)


def test_a_cli_that_prompts_on_a_closed_stdin_counts_as_locked(bw, tmp_path):
    env = tmp_path / "interactive.env"
    env.write_text(f"BW_LOG={bw}\nBW_NOINTERACTION=false\n")
    env.chmod(0o600)
    with pytest.raises(vault.VaultUnavailable) as locked:
        vault.run_link({"command": ["bw", "get", "password", ITEM], "env_file": str(env)})
    assert locked.value.locked


def test_session_keys_are_named_for_what_they_hold(bw):
    for name in ("PATH", "LD_PRELOAD", "NODE_OPTIONS", "HOME", "bw_session", "BITWARDENCLI_APPDATA_DIR"):
        with pytest.raises(vault.VaultError):
            vault.set_link_env(name, "x" * 8)
    for value in ("", "a\nb", "x" * 5000):
        with pytest.raises(vault.VaultError):
            vault.set_link_env("BW_SESSION", value)
    vault.set_link_env("OP_SESSION_my", SESSION)
    vault.set_link_env("VAULT_TOKEN", SESSION)
    assert vault.link_env_names() == ["OP_SESSION_my", "VAULT_TOKEN"]
    assert vault.clear_link_env("VAULT_TOKEN") == ["VAULT_TOKEN"]
    assert SESSION not in json.dumps(vault.status())
    assert vault.status()["link_env"] == ["OP_SESSION_my"]


def test_bitwarden_preset_syncs_then_gets_one_field(bw):
    command = vault.bitwarden_command(ITEM)
    assert command == [f"timeout 8 bw sync >/dev/null 2>&1; exec bw get password {ITEM}"]
    assert "'it'\"'\"'s; rm -rf /'" in vault.bitwarden_command("it's; rm -rf /")[0]
    for bad in ("", "  ", "a\nb"):
        with pytest.raises(vault.VaultError):
            vault.bitwarden_command(bad)
    with pytest.raises(vault.VaultError):
        vault.bitwarden_command(ITEM, "notes")
    vault.set_link_env("BW_SESSION", SESSION)
    assert vault.run_link({"command": command, "shell": True}) == PASSWORD
    assert bw.read_text().splitlines() == ["sync", f"get password {ITEM}"]


def test_cli_links_bitwarden_and_says_how_to_unlock(bw, capsys):
    with pytest.raises(SystemExit) as refused:
        cli.main(["secret", "link", "work", "shop", "--site", "https://shop.example.com", "--bitwarden", ITEM])
    assert "not kept" in str(refused.value) and "secret env set BW_SESSION" in str(refused.value)
    assert vault.names("work") == []
    vault.set_link_env("BW_SESSION", SESSION)  # the CLI checks here: no daemon in tests (TRUMANBOX_URL is dead)
    cli.main(["secret", "link", "work", "shop", "--site", "https://shop.example.com", "--bitwarden", ITEM])
    out = capsys.readouterr().out
    assert "the command works" in out and PASSWORD not in out
    assert vault.backend().reveal("work", "shop") == PASSWORD
    vault.forget_linked("work")
    with pytest.raises(SystemExit, match="leave out --shell"):
        cli.main(["secret", "link", "work", "x", "--any-site", "--bitwarden", ITEM, "--shell"])


def test_a_failed_relink_keeps_the_working_secret(bw):
    vault.set_link_env("BW_SESSION", SESSION)
    cli.main(["secret", "link", "work", "shop", "--site", "https://shop.example.com", "--bitwarden", ITEM])
    before = vault.backend().entry("work", "shop")
    vault.clear_link_env("BW_SESSION")  # Bitwarden locked again; the re-link's check fails
    with pytest.raises(SystemExit) as refused:
        cli.main(["secret", "link", "work", "shop", "--site", "https://other.example.com", "--bitwarden", ITEM])
    assert "not kept" in str(refused.value) and "as it was before" in str(refused.value)
    assert vault.backend().entry("work", "shop") == before
    vault.set_link_env("BW_SESSION", SESSION)
    vault.forget_linked("work")
    assert vault.backend().reveal("work", "shop") == PASSWORD, "the old link still runs (its mac is intact)"


def test_cli_env_set_runs_the_unlock_command_and_sends_only_to_the_daemon(bw, monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(cli, "_call", lambda method, route, body=None: sent.append((method, route, body)) or {})
    monkeypatch.setenv("BW_SESSION", SESSION)  # the fake bw unlocks only with it; the real one asks on the terminal
    monkeypatch.setattr(vault, "_BASE_ENV", vault._BASE_ENV + ("BW_SESSION",))
    cli.main(["secret", "env", "set", "BW_SESSION", "--run", "bw unlock --raw"])
    assert sent == [("PUT", "/api/vault/env/BW_SESSION", {"value": SESSION})]
    assert SESSION not in capsys.readouterr().out
    with pytest.raises(SystemExit, match="SESSION, TOKEN"):
        cli.main(["secret", "env", "set", "PATH", "--run", "bw unlock --raw"])


@pytest.mark.asyncio
async def test_env_and_check_routes_are_for_the_person_only(client, tmp_path):  # noqa: F811
    await do_setup(client, boxes=({"name": "work"},))
    r = await client.put("/api/vault/env/BW_SESSION", json={"value": SESSION})
    assert r.status == 200 and SESSION not in await r.text()
    assert (await r.json())["link_env"] == ["BW_SESSION"]
    assert (await client.put("/api/vault/env/LD_PRELOAD", json={"value": "/tmp/x.so"})).status == 400
    assert (await client.put("/api/vault/env/BW_SESSION", json={"value": SESSION},
                             headers={"Origin": "http://evil.example"})).status == 403
    status = await client.get("/api/vault")
    assert SESSION not in await status.text() and (await status.json())["link_env"] == ["BW_SESSION"]
    env = tmp_path / "check.env"
    env.write_text("")
    env.chmod(0o600)
    vault.backend().link("work", "ok", ["/bin/sh", "-c", 'printf %s "$BW_SESSION"'], any_site=True,
                         env_file=str(env))
    vault.backend().link("work", "locked", ["/bin/sh", "-c", "echo 'Vault is locked.' >&2; exit 1"],
                         any_site=True, env_file=str(env))
    ok = await client.post("/api/boxes/work/vault/ok/check", json={})
    assert ok.status == 200 and SESSION not in await ok.text()
    locked = await client.post("/api/boxes/work/vault/locked/check", json={})
    assert locked.status == 424 and (await locked.json())["locked"] is True
    async with ClientSession(base_url=str(client.make_url("/")), cookie_jar=CookieJar(unsafe=True)) as anon:
        assert (await anon.put("/api/vault/env/BW_SESSION", json={"value": "x" * 8}, headers=bearer())).status == 401
        assert (await anon.delete("/api/vault/env", headers=bearer())).status == 401
        assert (await anon.post("/api/boxes/work/vault/ok/check", json={}, headers=bearer())).status == 401
    gone = await client.delete("/api/vault/env")
    assert (await gone.json())["removed"] == ["BW_SESSION"] and vault.link_env_names() == []
    vault.forget_linked("work")
