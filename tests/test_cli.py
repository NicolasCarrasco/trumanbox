"""The ``trumanbox`` command against the real API (the box runtime is the recorder of test_api).

``setup`` and ``connect-info`` are what an agent runs through ``docker exec`` to install TrumanBox for
somebody without a browser; their JSON is a contract (docs/ARCHITECTURE.md, "Command line").
"""
from __future__ import annotations

import asyncio
import json

import pytest

from trumanbox import cli, config, secrets

from test_api import client, fake  # noqa: F401


async def run(client, capsys, *argv: str, stdin: str | None = None) -> tuple[int, str]:
    """Run the command in a thread (it is synchronous) and return (exit code, stdout or the error)."""
    def call() -> tuple[int, str]:
        try:
            cli.main(list(argv))
        except SystemExit as exc:
            if isinstance(exc.code, str):
                return 1, exc.code
            return int(exc.code or 0), ""
        return 0, ""

    code, error = await asyncio.get_running_loop().run_in_executor(None, call)
    return code, error or capsys.readouterr().out


@pytest.fixture
def url(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TRUMANBOX_URL", str(client.make_url("")).rstrip("/"))
    return client


@pytest.mark.asyncio
async def test_setup_generates_a_password_and_prints_everything_once(url, fake, capsys):  # noqa: F811
    code, out = await run(url, capsys, "connect-info", "--json")
    assert code == 1 and "setup has not been done" in out

    code, out = await run(url, capsys, "setup", "--generate", "--boxes", "work, personal", "--json")
    assert code == 0, out
    info = json.loads(out)
    assert list(info) == ["admin_password", "setup_done", "panel_url", "agent_token", "mcp_url", "commands", "boxes"]
    assert secrets.password_generated(), "nobody chose it: the panel offers to replace it"
    assert secrets.check_admin_password(info["admin_password"]) and len(info["admin_password"]) >= 20
    assert info["setup_done"] is True and info["panel_url"] == "http://bay.test:16900"
    assert info["agent_token"] == secrets.agent_token()
    assert [b["name"] for b in info["boxes"]] == ["work", "personal"] == list(config.load().boxes)
    work = info["boxes"][0]
    assert [b["purpose"] for b in info["boxes"]] == ["Work accounts: company mail, documents and tools",
                                                    "Personal accounts"], "well-known names say what they are for"
    assert set(work) == {"name", "purpose", "autonomy", "up", "viewer_url", "rdp"}
    assert work["up"] is True, "it waited for the boxes"
    assert work["viewer_url"] == "http://bay.test:16900/viewer/work"
    assert work["rdp"] == {"host": "bay.test", "port": 13390, "address": "bay.test:13390", "username": "work",
                           "password": secrets.box_password("work")}
    assert info["mcp_url"] == "http://bay.test:16900/mcp"
    assert info["commands"]["claude"] == (
        "claude mcp add --transport http -s user trumanbox http://bay.test:16900/mcp "
        f'--header "Authorization: Bearer {info["agent_token"]}"'), "one server for every box comes first"
    assert info["commands"]["codex"].startswith('[mcp_servers.trumanbox]\nurl = "http://bay.test:16900/mcp"')
    assert info["commands"]["claude_headless"] == '--allowedTools "mcp__trumanbox"'
    assert info["commands"]["plugin"].startswith("claude plugin marketplace add ")
    assert info["commands"]["codex_env"] == f"export TRUMANBOX_TOKEN={info['agent_token']}"
    assert ("start_asleep", "work") in fake.calls and ("start_asleep", "personal") in fake.calls

    code, out = await run(url, capsys, "setup", "--generate")
    assert code == 1 and "already done" in out, "a second setup changes nothing"
    assert secrets.check_admin_password(info["admin_password"])

    code, out = await run(url, capsys, "connect-info", "--json")
    later = json.loads(out)
    assert code == 0 and "admin_password" not in later, "the password is shown once, when it is generated"
    for box in info["boxes"]:
        del box["up"]
    assert later == {key: value for key, value in info.items() if key != "admin_password"}

    code, out = await run(url, capsys, "connect-info")
    assert code == 0 and "box work" in out and "http://bay.test:16900/viewer/personal" in out
    assert info["agent_token"] in out and info["admin_password"] not in out


@pytest.mark.asyncio
async def test_setup_reads_the_password_from_a_file_and_refuses_a_bad_one(url, fake, capsys, tmp_path):  # noqa: F811
    short = tmp_path / "short"
    short.write_text("abc\n")
    code, out = await run(url, capsys, "setup", "--admin-password-file", str(short))
    assert code == 1 and "at least 8 characters" in out and not secrets.setup_done()

    code, out = await run(url, capsys, "setup", "--admin-password-file", str(tmp_path / "missing"))
    assert code == 1 and "cannot read the admin password" in out

    good = tmp_path / "good"
    good.write_text("correct horse battery\nignored second line\n")
    code, out = await run(url, capsys, "setup", "--admin-password-file", str(good), "--boxes", "Not_A_Name")
    assert code == 1 and "lowercase" in out and not secrets.setup_done(), "nothing is written on a bad box name"

    code, out = await run(url, capsys, "setup", "--admin-password-file", str(good), "--wait", "0",
                          "--boxes", "work=Company mail and docs, shop , qa")
    assert code == 0 and secrets.check_admin_password("correct horse battery")
    assert "admin password" not in out, "a password the caller chose is not echoed"
    assert "box work" in out
    assert {name: box.purpose for name, box in config.load().boxes.items()} == {
        "work": "Company mail and docs", "shop": "", "qa": "Clean browser with no logins, for testing"}

    code, out = await run(url, capsys, "add", "personal")
    assert code == 0 and config.load().boxes["personal"].purpose == "Personal accounts"


def test_setup_creates_one_box_named_work_by_default():
    assert cli._box_specs("work") == [{"name": "work", "purpose": "Work accounts: company mail, documents and tools"}]
    assert cli._box_specs("") == [] and cli._box_specs(" , ") == []


@pytest.mark.asyncio
async def test_status_says_asleep_not_down(url, fake, capsys, monkeypatch):  # noqa: F811
    from trumanbox import runtime
    from test_api import do_setup
    await do_setup(url)
    code, out = await run(url, capsys, "status")
    assert code == 0 and "display=ok browser=ok rdp=ok" in out

    async def sleeping(box):
        return {"display": True, "browser": False, "rdp": True}

    monkeypatch.setattr(runtime, "status", sleeping)
    monkeypatch.setattr(runtime, "asleep", lambda box: True)
    code, out = await run(url, capsys, "status")
    assert "display=ok browser=asleep rdp=ok" in out and "(asleep: wakes on use)" in out and "DOWN" not in out
    code, out = await run(url, capsys, "sleep", "work")
    assert "work: display=ok browser=asleep rdp=ok" in out

    monkeypatch.setattr(runtime, "asleep", lambda box: False)
    code, out = await run(url, capsys, "status")
    assert "browser=DOWN" in out, "a browser that is down without being asleep still says so"


@pytest.mark.asyncio
async def test_default_purposes_follow_the_language(url, fake, capsys):  # noqa: F811
    code, out = await run(url, capsys, "setup", "--generate", "--boxes", "work,personal,shop=Tienda", "--lang", "es",
                          "--json")
    assert code == 0, out
    assert [b["purpose"] for b in json.loads(out)["boxes"]] == [
        "Cuentas de trabajo: correo, documentos y herramientas de la empresa", "Cuentas personales", "Tienda"]
    code, out = await run(url, capsys, "add", "qa", "--lang", "es")
    assert code == 0 and config.load().boxes["qa"].purpose == "Navegador limpio, sin sesiones iniciadas, para pruebas"
    assert "trumanbox-qa" not in out and "no new server" in out
    code, out = await run(url, capsys, "connect-info")
    assert "MCP (every box)  http://bay.test:16900/mcp" in out


@pytest.mark.asyncio
async def test_box_tokens_and_reset_from_the_command_line(url, fake, capsys):  # noqa: F811
    await run(url, capsys, "setup", "--generate", "--boxes", "work,personal", "--wait", "0", "--json")
    code, out = await run(url, capsys, "token", "add", "work", "--label", "shop agent", "--json")
    assert code == 0, out
    made = json.loads(out)
    assert made["boxes"] == ["work"] and secrets.grant(made["token"]).boxes == {"work"}
    assert f"Bearer {made['token']}" in made["commands"]["claude"]
    code, out = await run(url, capsys, "token", "add", "nope")
    assert code == 1 and "no box named 'nope'" in out
    code, out = await run(url, capsys, "token", "list")
    assert code == 0 and made["id"] in out and "shop agent" in out and made["token"] not in out
    code, out = await run(url, capsys, "token")
    assert code == 0 and out.strip() == secrets.agent_token(), "plain `token` still prints the installation's"
    code, out = await run(url, capsys, "token", "revoke", made["id"])
    assert code == 0 and secrets.grant(made["token"]) is None
    code, out = await run(url, capsys, "token", "revoke", made["id"])
    assert code == 1 and "no box token" in out

    fake.calls.clear()
    code, out = await run(url, capsys, "reset", "work")
    assert code == 0 and "box work reset" in out, out
    assert fake.calls[:2] == [("reset", "work"), ("start_asleep", "work")]


@pytest.mark.asyncio
async def test_box_memory_from_the_command_line(url, fake, capsys):  # noqa: F811
    assert (await run(url, capsys, "setup", "--generate", "--boxes", "personal", "--json"))[0] == 0
    code, out = await run(url, capsys, "memory", "personal", "--sites", "mail.google.com, github.com",
                          "--notes", "Personal Gmail and GitHub", "--json")
    assert code == 0, out
    data = json.loads(out)
    assert data["sites"] == ["mail.google.com", "github.com"] and data["notes"] == "Personal Gmail and GitHub"
    code, out = await run(url, capsys, "memory", "personal")
    assert code == 0 and "sites       mail.google.com, github.com" in out and "Personal Gmail and GitHub" in out
    code, out = await run(url, capsys, "memory", "personal", "--notes", "pin: 4821!x")
    assert code == 1 and "never hold passwords" in out
    code, out = await run(url, capsys, "memory", "personal", "--site-note", "accounts.google.com",
                          "Pick ana@example.com in the account chooser", "--site-note", "github.com", "Signed in")
    assert code == 0 and "site note   accounts.google.com: Pick ana@example.com" in out, out
    code, out = await run(url, capsys, "memory", "personal", "--site-note", "github.com", "", "--json")
    assert json.loads(out)["site_notes"] == {"accounts.google.com": "Pick ana@example.com in the account chooser"}
    assert (await run(url, capsys, "memory", "nope"))[0] == 1
