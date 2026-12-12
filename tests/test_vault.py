"""Box secrets: the store (trumanbox.vault), the scrubber (trumanbox.mcp.scrub), and who may write them.

No browser here: filling a field and scrubbing real tool results are in tests/test_secrets_browser.py.
Every value below is made up.
"""
from __future__ import annotations

import base64
import json
import os
import stat
from urllib.parse import quote

import pytest
from aiohttp import ClientSession, CookieJar

from trumanbox import cli, config, vault
from trumanbox.mcp import scrub, tools

from test_api import ADMIN, bearer, client, do_setup, fake  # noqa: F401

VALUE = "00.123.456-7"  # an impossible RUT: no real person's
PASSWORD = "Correct-Horse-913"


@pytest.fixture
def data(monkeypatch, tmp_path):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("TRUMANBOX_VAULT_KEY_FILE", raising=False)
    monkeypatch.delenv("TRUMANBOX_VAULT_BACKEND", raising=False)
    vault._backend = None
    cfg = config.Config()
    config.add_box(cfg, "work")
    config.add_box(cfg, "shop")
    config.save(cfg)
    return tmp_path / "data"


# ---------------------------------------------------------------------- the store

def test_values_are_encrypted_at_rest_and_private(data):
    saved = vault.backend().put("work", "rut", VALUE, ["https://app.example.com/pagos"])
    assert saved["sites"] == ["https://app.example.com"] and "value" not in saved
    raw = (data / "vault" / "work.json").read_bytes()
    for variant in (VALUE, VALUE.replace(".", "").replace("-", ""), base64.b64encode(VALUE.encode()).decode()):
        assert variant.encode() not in raw
    assert stat.S_IMODE(os.stat(data / "vault").st_mode) == 0o700
    assert stat.S_IMODE(os.stat(data / "vault" / "work.json").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(data / "vault" / "key").st_mode) == 0o600
    assert vault.backend().reveal("work", "rut") == VALUE
    assert vault.names("work") == [{"name": "rut", "sites": ["https://app.example.com"]}]
    assert vault.names("shop") == []


def test_a_value_moved_to_another_box_name_or_site_does_not_open(data):
    vault.backend().put("work", "rut", VALUE, ["https://app.example.com"])
    doc = json.loads((data / "vault" / "work.json").read_text())
    entry = doc["secrets"]["rut"]
    (data / "vault" / "shop.json").write_text(json.dumps({"v": 1, "secrets": {"rut": entry}}))
    with pytest.raises(vault.VaultError):
        vault.backend().reveal("shop", "rut")
    doc["secrets"]["rut"]["sites"] = ["https://evil.example"]  # widen the site by editing the file
    (data / "vault" / "work.json").write_text(json.dumps(doc))
    with pytest.raises(vault.VaultError):
        vault.backend().reveal("work", "rut")
    assert vault.values("work") == []  # what does not open is neither typed nor ...
    vault.backend().put("work", "rut", VALUE, ["https://app.example.com"])
    (data / "vault" / "key").write_text(base64.b64encode(os.urandom(32)).decode())
    with pytest.raises(vault.VaultError):
        vault.backend().reveal("work", "rut")


def test_the_key_can_live_off_the_volume(data, tmp_path, monkeypatch):
    monkeypatch.setenv("TRUMANBOX_VAULT_KEY_FILE", str(tmp_path / "elsewhere" / "vault.key"))
    vault.backend().put("work", "pw", PASSWORD)
    assert (tmp_path / "elsewhere" / "vault.key").exists() and not (data / "vault" / "key").exists()
    assert vault.backend().reveal("work", "pw") == PASSWORD


def test_names_values_and_limits(data):
    store = vault.backend()
    for bad in ("", "Has Space", "-dash", "x" * 41):
        with pytest.raises(vault.VaultError):
            store.put("work", bad, PASSWORD)
    with pytest.raises(vault.VaultError):
        store.put("work", "short", "abc")
    with pytest.raises(vault.VaultError):
        store.put("work", "multi", "one\ntwo")
    with pytest.raises(vault.VaultError):
        store.put("work", "site", PASSWORD, ["ftp://x.example"])
    assert store.put("work", "PW", PASSWORD)["name"] == "pw"
    assert store.remove("work", "pw") and not store.remove("work", "pw")
    assert not (data / "vault" / "work.json").exists()
    with pytest.raises(vault.VaultError):
        vault.backend().reveal("work", "pw")


def test_unknown_backend_is_refused(data, monkeypatch):
    monkeypatch.setenv("TRUMANBOX_VAULT_BACKEND", "bitwarden")
    with pytest.raises(vault.VaultError, match="only 'local'"):
        vault.backend()


@pytest.mark.parametrize("sites, origin, allowed", [
    (["https://app.example.com"], "https://app.example.com", True),
    (["https://app.example.com"], "https://app.example.com:443", True),
    (["https://app.example.com"], "https://evil.example.com", False),
    (["https://app.example.com"], "http://app.example.com", False),
    (["https://app.example.com"], "https://app.example.com.evil.net", False),
    (["https://*.example.com"], "https://pay.example.com", True),
    (["https://*.example.com"], "https://example.com", True),
    (["https://*.example.com"], "https://notexample.com", False),
    ([], "https://anything.example", True),
    ([], "http://plain.example", False),
    ([], "http://127.0.0.1:8080", True),
    ([], "null", False),
    (["http://127.0.0.1:8080"], "http://127.0.0.1:8080", True),
    (["http://127.0.0.1:8080"], "http://127.0.0.1:9090", False),
])
def test_site_allowlist(sites, origin, allowed):
    sites = [vault.normalize_site(s) for s in sites]
    assert vault.site_allows(sites, origin) is allowed


# ---------------------------------------------------------------------- the scrubber

def test_scrubber_replaces_the_value_and_its_variants():
    s = scrub.Scrubber([("[secret:rut]", VALUE), ("[secret:pw]", PASSWORD)])
    variants = [VALUE, "00123456-7", "001234567", "00 123 456 7", quote(VALUE, safe=""), VALUE.upper(),
                PASSWORD, quote(PASSWORD), json.dumps(PASSWORD)[1:-1], base64.b64encode(PASSWORD.encode()).decode(),
                PASSWORD.lower()]
    for v in variants:
        out = s.text(f"before {v} after")
        assert v not in out and "[secret:" in out, v
    assert s.text("nothing here 0012") == "nothing here 0012"
    result = {"content": [{"type": "text", "text": f"- textbox \"RUT\" [ref=e3]: {VALUE}"},
                          {"type": "image", "data": "iVBORw0KGgo=", "mimeType": "image/png"}],
              "structuredContent": {"nested": [{"v": VALUE}]}, "isError": False}
    clean = s.result(result)
    assert VALUE not in json.dumps(clean) and "[secret:rut]" in clean["content"][0]["text"]
    assert clean["content"][1]["data"] == "iVBORw0KGgo="
    assert VALUE in json.dumps(result), "the original result is not changed in place"


def test_scope_hides_the_names_of_other_boxes_secrets(data):
    vault.backend().put("work", "rut", VALUE)
    vault.backend().put("shop", "pw", PASSWORD)
    text = f"{VALUE} {PASSWORD}"
    assert scrub.for_scope(None).text(text) == "[secret:rut] [secret:pw]"
    assert scrub.for_scope(frozenset({"work"})).text(text) == "[secret:rut] [secret]"


def test_an_agent_note_with_a_stored_value_is_refused(data):
    vault.backend().put("work", "rut", VALUE)
    box = config.load().boxes["work"]
    with pytest.raises(tools.BoxError) as e:
        tools.note_box(box, {"note": f"the RUT is {VALUE.replace('.', '')}"})
    assert e.value.code == "note_refused"
    assert VALUE not in json.dumps(e.value.as_dict())


# ---------------------------------------------------------------------- MCP cannot write, agents see names

def test_no_mcp_tool_writes_or_reveals_a_secret():
    names = {t["name"] for t in [*tools.OWN_TOOLS, *tools.MANAGE_TOOLS]}
    assert {"box_secrets", "box_fill_secret"} <= names
    secret_tools = {n for n in names if "secret" in n}
    assert secret_tools == {"box_secrets", "box_fill_secret"}
    fill = next(t for t in tools.OWN_TOOLS if t["name"] == "box_fill_secret")
    assert set(fill["inputSchema"]["properties"]) == {"name", "target", "element", "pace"}, "no value argument"
    listing = next(t for t in tools.OWN_TOOLS if t["name"] == "box_secrets")
    assert listing["annotations"]["readOnlyHint"] is True


@pytest.mark.asyncio
async def test_hub_lists_names_only_and_has_no_way_to_set(data):
    vault.backend().put("work", "rut", VALUE, ["https://app.example.com"])

    class Hub:
        scope = None
        busy = 0
        gateway = None

        def touch(self):
            pass

        def existing(self, box):
            return None

    listed = await tools.hub_call(Hub(), "box_secrets", {"box": "work"})
    assert listed["structuredContent"]["secrets"] == [{"name": "rut", "sites": ["https://app.example.com"]}]
    assert VALUE not in json.dumps(listed)
    instructions = tools.hub_instructions(config.load())
    assert "box_fill_secret" in instructions and "work: rut" in instructions and VALUE not in instructions
    scoped = tools.hub_instructions(tools.scoped(config.load(), frozenset({"shop"})), scope=frozenset({"shop"}))
    assert "rut" not in scoped, "a box token is not told about secrets of boxes it does not reach"


# ---------------------------------------------------------------------- the person: API and CLI

@pytest.mark.asyncio
async def test_api_vault_routes_are_for_the_signed_in_person_only(client):  # noqa: F811
    await do_setup(client, boxes=({"name": "work"},))
    r = await client.put("/api/boxes/work/vault/rut", json={"value": VALUE, "sites": "https://app.example.com"})
    assert r.status == 200, await r.text()
    body = await r.text()
    assert VALUE not in body and json.loads(body)["secret"]["sites"] == ["https://app.example.com"]
    listed = await client.get("/api/boxes/work/vault")
    assert listed.status == 200 and VALUE not in await listed.text()
    assert (await listed.json())["secrets"][0]["name"] == "rut"
    assert (await client.put("/api/boxes/work/vault/rut", json={"value": "abc"})).status == 400
    assert (await client.put("/api/boxes/work/vault/rut", json={"value": VALUE},
                             headers={"Origin": "http://evil.example"})).status == 403
    async with ClientSession(base_url=str(client.make_url("/")), cookie_jar=CookieJar(unsafe=True)) as anon:
        assert (await anon.get("/api/boxes/work/vault", headers=bearer())).status == 401
        assert (await anon.put("/api/boxes/work/vault/x1", json={"value": VALUE}, headers=bearer())).status == 401
        assert (await anon.delete("/api/boxes/work/vault/rut", headers=bearer())).status == 401
        state = await anon.get("/api/state", headers=bearer())
        assert VALUE not in await state.text()
    assert vault.backend().reveal("work", "rut") == VALUE
    assert (await client.delete("/api/boxes/work/vault/rut")).status == 200
    assert (await client.delete("/api/boxes/work/vault/rut")).status == 404


@pytest.mark.asyncio
async def test_deleting_a_box_deletes_its_secrets(client):  # noqa: F811
    await do_setup(client, boxes=({"name": "work"}, {"name": "qa"}))
    vault.backend().put("qa", "pw", PASSWORD)
    assert (await client.delete("/api/boxes/qa")).status == 200
    assert vault.names("qa") == []


def test_cli_reads_the_value_from_stdin_and_never_prints_it(data, monkeypatch, capsys):
    import io

    class Stdin(io.StringIO):
        def isatty(self):
            return False

    monkeypatch.setattr("sys.stdin", Stdin(VALUE + "\n"))
    cli.main(["secret", "set", "work", "rut", "--site", "app.example.com"])
    out = capsys.readouterr().out
    assert "rut" in out and "https://app.example.com" in out and VALUE not in out
    assert vault.backend().reveal("work", "rut") == VALUE, "the final newline is not part of the value"
    cli.main(["secret", "list", "--json"])
    out = capsys.readouterr().out
    assert VALUE not in out and json.loads(out)["boxes"]["work"][0]["name"] == "rut"
    cli.main(["secret", "list", "work"])
    assert "rut" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["secret", "set", "nope", "rut"])
    cli.main(["secret", "rm", "work", "rut"])
    assert vault.names("work") == []
