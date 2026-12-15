"""The optional vault passphrase (trumanbox/vault.py, "optional passphrase"): locked after every start, unlocked
by the person (panel or CLI), never derived from the panel's password. Every value here is made up."""
from __future__ import annotations

import base64
import io
import json
import time

import pytest
from aiohttp import ClientSession, CookieJar

from trumanbox import cli, vault
from trumanbox.mcp import scrub, tools

from test_api import ADMIN, bearer, client, do_setup, fake  # noqa: F401
from test_vault import PASSWORD, VALUE, _env_file, data  # noqa: F401

PHRASE = "plum-lantern-cobalt-42"


@pytest.fixture(autouse=True)
def locked_after():
    vault.lock()
    yield
    vault.lock()


def _no_value_on_disk(root, *values):
    for p in root.rglob("*"):
        if p.is_file():
            raw = p.read_bytes()
            for v in values:
                assert v.encode() not in raw, p


def test_a_passphrase_wraps_the_key_and_locks_the_vault(data, tmp_path):  # noqa: F811
    store = vault.backend()
    store.put("work", "rut", VALUE, ["https://app.example.com"])
    env = _env_file(tmp_path / "vault.env", TB_TEST_VALUE=PASSWORD)
    store.link("work", "shop", ['printf "%s" "$TB_TEST_VALUE"'], ["https://shop.example.com"], shell=True,
               env_file=str(env))
    data_key = base64.b64decode((data / "vault" / "key").read_bytes().strip())
    with pytest.raises(vault.VaultError):
        vault.set_passphrase("short")
    vault.set_passphrase(PHRASE)
    assert not (data / "vault" / "key").exists(), "the volume alone no longer opens the secrets"
    meta = json.loads((data / "vault" / "_key.json").read_text())
    assert meta["kdf"] in ("scrypt", "pbkdf2-sha256") and base64.b64encode(data_key).decode() not in json.dumps(meta)
    assert ADMIN not in json.dumps(meta)
    _no_value_on_disk(data, VALUE, PASSWORD, PHRASE)
    assert vault.status() == {"passphrase": True, "locked": True, "auto_lock_minutes": 0,
                              "auto_lock_fixed": False, "locks_at": None, "link_env": []}
    with pytest.raises(vault.VaultLocked):
        store.reveal("work", "rut")
    with pytest.raises(vault.VaultLocked):
        store.put("work", "other", VALUE, any_site=True)
    assert store.reveal("work", "shop") == PASSWORD, "linked secrets work while locked"
    assert vault.names("work")[0]["name"] == "rut", "names stay readable"
    with pytest.raises(vault.VaultError, match="wrong passphrase"):
        vault.unlock("not-the-phrase")
    assert vault.unlock(PHRASE)["locked"] is False
    assert store.reveal("work", "rut") == VALUE
    vault.lock()
    assert ("rut", VALUE) in vault.values("work"), "the scrubber keeps what it learned while open"
    assert scrub.Scrubber(vault.values("work")).text(f"x {VALUE}") != f"x {VALUE}"

    vault.set_passphrase("a-new-passphrase-7", PHRASE)
    assert json.loads((data / "vault" / "_key.json").read_text())["link_key"] == meta["link_key"]
    with pytest.raises(vault.VaultError):
        vault.unlock(PHRASE)
    vault.unlock("a-new-passphrase-7")
    assert store.reveal("work", "rut") == VALUE, "changing the passphrase re-wraps the same data key"
    assert store.reveal("work", "shop") == PASSWORD

    vault.remove_passphrase("a-new-passphrase-7")
    assert not (data / "vault" / "_key.json").exists() and vault.status()["passphrase"] is False
    assert store.reveal("work", "rut") == VALUE and store.reveal("work", "shop") == PASSWORD


def test_auto_lock_counts_from_the_last_use(data):  # noqa: F811
    vault.backend().put("work", "rut", VALUE, ["https://app.example.com"])
    with pytest.raises(vault.VaultError):
        vault.set_auto_lock(5)  # no passphrase: nothing to lock
    vault.set_passphrase(PHRASE)
    vault.unlock(PHRASE)
    assert vault.set_auto_lock(1)["locks_at"] is not None
    assert vault.auto_lock_check() is False
    vault._unlocked["used"] = time.time() - 61
    assert vault.auto_lock_check() is True and vault.status()["locked"] is True
    with pytest.raises(vault.VaultError):
        vault.set_auto_lock(-1)


def test_agents_are_told_to_ask_for_an_unlock(data, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TRUMANBOX_PUBLIC_HOST", "bay.test")
    monkeypatch.setenv("TRUMANBOX_PUBLIC_PORT", "16900")
    vault.backend().put("work", "rut", VALUE, ["https://app.example.com"])
    vault.set_passphrase(PHRASE)
    from trumanbox import config
    listed = tools.secrets_of(config.load().boxes["work"])
    assert listed["vault_locked"] is True and listed["unlock_url"] == "http://bay.test:16900/?unlock=1"
    assert "unlock" in listed["message"] and PHRASE not in json.dumps(listed)
    message = tools.locked_message(config.load())
    assert "?unlock=1" in message and "Never ask for the passphrase" in message


@pytest.mark.asyncio
async def test_unlock_routes_are_for_the_person_and_separate_from_the_panel_password(client):  # noqa: F811
    await do_setup(client, boxes=({"name": "work"},))
    assert (await (await client.get("/api/vault")).json())["passphrase"] is False
    vault.backend().put("work", "rut", VALUE, ["https://app.example.com"])
    vault.set_passphrase(PHRASE)
    state = await (await client.get("/api/state")).json()
    assert state["vault"]["locked"] is True
    locked = await client.put("/api/boxes/work/vault/pw", json={"value": PASSWORD, "any_site": True})
    assert locked.status == 423 and (await locked.json())["locked"] is True
    async with ClientSession(base_url=str(client.make_url("/")), cookie_jar=CookieJar(unsafe=True)) as anon:
        assert (await anon.post("/api/vault/unlock", json={"passphrase": PHRASE}, headers=bearer())).status == 401
        assert (await anon.post("/api/vault/lock", json={}, headers=bearer())).status == 401
        assert "vault" not in await (await anon.get("/api/state", headers=bearer())).json()
    assert (await client.post("/api/vault/unlock", json={"passphrase": ADMIN})).status == 403, \
        "the panel's password does not open the vault"
    assert (await client.post("/api/vault/unlock", json={"passphrase": PHRASE},
                              headers={"Origin": "http://evil.example"})).status == 403
    opened = await client.post("/api/vault/unlock", json={"passphrase": PHRASE, "auto_lock_minutes": 30})
    assert opened.status == 200 and (await opened.json())["auto_lock_minutes"] == 30
    assert PHRASE not in await opened.text()
    assert (await client.put("/api/boxes/work/vault/pw", json={"value": PASSWORD, "any_site": True})).status == 200
    assert (await client.patch("/api/vault", json={"auto_lock_minutes": 0})).status == 200
    assert (await (await client.post("/api/vault/lock", json={})).json())["locked"] is True


def test_cli_passphrase_and_set_through_the_daemon(data, monkeypatch, capsys):  # noqa: F811
    class Stdin(io.StringIO):
        def isatty(self):
            return False

    monkeypatch.setattr("sys.stdin", Stdin(PHRASE + "\n"))
    cli.main(["secret", "passphrase", "set"])
    assert "locked" in capsys.readouterr().out and vault.passphrase_mode()
    cli.main(["secret", "list"])
    assert "passphrase" in capsys.readouterr().out
    sent = []
    monkeypatch.setattr(cli, "_call", lambda method, route, body=None: sent.append((method, route, body))
                        or {"secret": {"name": "rut", "sites": ["https://app.example.com"], "any_site": False}})
    monkeypatch.setattr("sys.stdin", Stdin(VALUE + "\n"))
    cli.main(["secret", "set", "work", "rut", "--site", "app.example.com"])
    assert sent == [("PUT", "/api/boxes/work/vault/rut", {"value": VALUE, "sites": ["app.example.com"]})], \
        "with a passphrase the daemon (which holds the key) stores it"
    assert VALUE not in capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", Stdin(PHRASE + "\n"))
    cli.main(["secret", "unlock", "--auto-lock", "15"])
    assert sent[-1] == ("POST", "/api/vault/unlock", {"passphrase": PHRASE, "auto_lock_minutes": 15})
    monkeypatch.setattr("sys.stdin", Stdin(PHRASE + "\n"))
    cli.main(["secret", "passphrase", "remove"])
    assert not vault.passphrase_mode()
