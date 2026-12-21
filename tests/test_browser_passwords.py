"""Passwords saved in the box's own browser: agents use them (autofill) but cannot open where they are shown."""
from __future__ import annotations

import asyncio
import itertools
import json

import pytest

from mcp_support import CDP_PORT, browser_pages, browser_rig, page, rig, until  # noqa: F401
from trumanbox.mcp import guard, session, windows
from trumanbox.mcp.cdp_filter import CdpFilter

aio = pytest.mark.asyncio(loop_scope="module")


# ---------------------------------------------------------------------- the rules alone

@pytest.mark.parametrize("url", [
    "chrome://password-manager", "chrome://password-manager/passwords/http://example.com",
    "CHROME://Password-Manager/settings", "chrome://settings/passwords", "chrome://settings//passwords",
    "chrome://settings/autofill", "chrome://settings/payments", "chrome://settings/addresses",
    "about:password-manager", "about:settings/passwords", "view-source:chrome://settings/passwords",
    "https://passwords.google.com/", "https://passwords.google.com./options", "chrome://wallet",
])
def test_credential_pages_are_recognised(url):
    assert guard.is_credential_page(url)
    assert not guard.agent_may_open(url)


@pytest.mark.parametrize("url", [
    "chrome://settings", "chrome://settings/privacy", "about:settings", "chrome://password-manager-internals",
    "chrome://autofill-internals", "chrome-extension://abcdef/popup.html", "devtools://devtools/bundled/x.html",
    "chrome-untrusted://anything", "chrome://inspect",
])
def test_other_internal_pages_are_closed_to_agents(url):
    assert not guard.agent_may_open(url)


@pytest.mark.parametrize("url", [
    "", "https://example.com/login", "http://localhost:8088/", "data:text/html,hi", "about:blank",
    "chrome://newtab/", "chrome://history", "chrome://downloads?q=x", "chrome://version",
    "https://accounts.google.com/", "https://myaccount.google.com/", "https://example.com/chrome://settings",
])
def test_ordinary_pages_stay_open(url):
    assert guard.agent_may_open(url)
    assert not guard.is_credential_page(url)


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:9202/json/list", "http://127.1:9201/", "http://2130706433:9201/json", "http://0x7f.1:9201",
    "http://0.0.0.0:9203/json/version", "http://localhost:9201/", "http://box.localhost:9201/", "ws://127.0.0.1:9201/x",
    "http://[::1]:9201/", "http://[::ffff:127.0.0.1]:9201/", "view-source:http://127.0.0.1:9201/json",
    "http://LOCALHOST.:9201/devtools/inspector.html",
])
def test_raw_cdp_ports_are_closed_to_agents(url):
    assert guard.is_internal_service(url)
    assert not guard.agent_may_open(url)
    assert "control port" in guard.refusal(url)


@pytest.mark.parametrize("url", ["http://127.0.0.1:18080/", "https://example.com:9201/", "http://10.0.0.1:9201/",
                                 "http://127.0.0.1:9200/"])
def test_other_ports_and_hosts_are_not_cdp(url):
    assert not guard.is_internal_service(url)


def test_extra_pages_can_be_allowed(monkeypatch):
    monkeypatch.setenv("TRUMANBOX_AGENT_ALLOW_PAGES", "chrome-extension://abcdef, chrome://inspect")
    assert guard.agent_may_open("chrome-extension://abcdef/popup.html")
    assert guard.agent_may_open("chrome://inspect/#devices")
    assert not guard.agent_may_open("chrome-extension://other/popup.html")
    monkeypatch.setenv("TRUMANBOX_AGENT_ALLOW_PAGES", "chrome://password-manager")
    assert not guard.agent_may_open("chrome://password-manager"), "credential pages cannot be allowed"


def test_browser_ui_pages_are_not_tabs():
    assert guard.is_browser_ui("chrome://omnibox-popup.top-chrome/")
    assert not guard.is_browser_ui("chrome://settings")


# ---------------------------------------------------------------------- the CDP filter

class Raw:
    """A CDP client connected through a session's filter, as Playwright would be (errors are returned)."""

    def __init__(self, rig, session_id: str):
        self.rig, self.session_id = rig, session_id
        self.filter = CdpFilter(rig.state, session_id, CDP_PORT)
        self._ids = itertools.count(1)
        self._waiting: dict[int, asyncio.Future] = {}

    async def open(self) -> "Raw":
        self.rig.gateway.by_id[self.session_id] = object()
        url, self._withdraw = await self.rig.gateway.hub.register(self.filter)
        self.ws = await self.rig.http.ws_connect(url, max_msg_size=0)
        self._reader = asyncio.create_task(self._read())
        await self.call("Target.setDiscoverTargets", {"discover": True})
        return self

    async def _read(self) -> None:
        async for frame in self.ws:
            msg = json.loads(frame.data)
            fut = self._waiting.pop(msg.get("id"), None)
            if fut is not None:
                fut.set_result(msg)

    async def call(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
        i = next(self._ids)
        self._waiting[i] = asyncio.get_running_loop().create_future()
        msg = {"id": i, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        await self.ws.send_str(json.dumps(msg))
        return await asyncio.wait_for(self._waiting[i], 10)

    async def close(self) -> None:
        await self.ws.close()
        self._reader.cancel()
        self._withdraw()
        await windows.close_targets(CDP_PORT, self.rig.state.owned_by(self.session_id))
        self.rig.gateway.by_id.pop(self.session_id, None)
        self.rig.state.drop_session(self.session_id)


@aio
async def test_filter_refuses_navigations_to_credential_pages(browser_rig):
    raw = await Raw(browser_rig, "pw-filter").open()
    try:
        reply = await raw.call("Target.createTarget", {"url": "chrome://password-manager/passwords"})
        assert "agents may not open" in reply["error"]["message"]
        assert not any("password-manager" in p["url"] for p in (await browser_pages()).values())

        tab = (await raw.call("Target.createTarget", {"url": page("A")}))["result"]["targetId"]
        sid = (await raw.call("Target.attachToTarget", {"targetId": tab, "flatten": True}))["result"]["sessionId"]
        await raw.call("Page.enable", session=sid)
        for url in ("chrome://settings/passwords", "about:settings", "https://passwords.google.com/"):
            reply = await raw.call("Page.navigate", {"url": url}, session=sid)
            assert "agents may not open" in reply["error"]["message"], url
        assert (await browser_pages())[tab]["url"].startswith("data:")
        assert "result" in await raw.call("Runtime.evaluate", {"expression": "1"}, session=sid)
    finally:
        await raw.close()


@aio
async def test_own_tab_that_reaches_a_credential_page_is_closed(browser_rig):
    raw = await Raw(browser_rig, "pw-reach").open()
    try:
        tab = (await raw.call("Target.createTarget", {"url": page("B")}))["result"]["targetId"]
        sid = (await raw.call("Target.attachToTarget", {"targetId": tab, "flatten": True}))["result"]["sessionId"]
        await raw.call("Page.enable", session=sid)
        # Somebody else steers the agent's tab there (keys on the screen, history): not through the filter.
        async with windows.Cdp(CDP_PORT) as cdp:
            other = (await cdp.call("Target.attachToTarget", {"targetId": tab, "flatten": True}))["sessionId"]
            await cdp.call("Page.navigate", {"url": "chrome://settings/passwords"}, session_id=other)
        assert await until(lambda: any(tab in c.blocked for c in raw.filter.connections) or
                           tab not in browser_rig.state.owned_by("pw-reach"))
        reply = await raw.call("Runtime.evaluate", {"expression": "document.title"}, session=sid)
        assert "error" in reply, "nothing on that tab is read while it is being closed"
        for _ in range(50):
            if tab not in await browser_pages():
                break
            await asyncio.sleep(0.1)
        assert tab not in await browser_pages(), "the tab was closed"
    finally:
        await raw.close()


# ---------------------------------------------------------------------- the MCP tools

async def _gone(target: str) -> bool:
    return target not in await browser_pages()


@aio
async def test_navigate_to_credential_pages_is_refused(browser_rig):
    a = await browser_rig.client("pw-nav")
    for url in ("chrome://password-manager/passwords", "chrome://settings", "https://passwords.google.com"):
        r = await a.tool("browser_navigate", {"url": url})
        assert r["code"] == "page_not_allowed", (url, r["text"])
    r = await a.tool("browser_tabs", {"action": "new", "url": "chrome://settings/passwords"})
    assert r["isError"] and "agents may not open" in r["text"]
    assert not any("settings" in p["url"] for p in (await browser_pages()).values())


@aio
async def test_raw_cdp_is_refused_to_agents(browser_rig):
    a = await browser_rig.client("cdp-nav")
    for url in (f"http://127.0.0.1:{CDP_PORT}/json/list", f"http://localhost:{CDP_PORT}/json/version"):
        r = await a.tool("browser_navigate", {"url": url})
        assert r["code"] == "page_not_allowed" and "control port" in r["text"], (url, r["text"])
    r = await a.tool("browser_tabs", {"action": "new", "url": f"http://127.0.0.1:{CDP_PORT}/json/list"})
    assert r["isError"] and "agents may not open" in r["text"]
    assert not any(f":{CDP_PORT}/" in p["url"] for p in (await browser_pages()).values())


@aio
async def test_run_code_unsafe_is_not_offered(browser_rig):
    a = await browser_rig.client("pw-run")
    status, reply = await a.post("tools/list")
    assert "browser_run_code_unsafe" not in {t["name"] for t in reply["result"]["tools"]}
    assert "browser_run_code_unsafe" in session.HIDDEN_TOOLS


@aio
async def test_profile_files_cannot_be_uploaded(browser_rig):
    a = await browser_rig.client("pw-upload")
    box = browser_rig.box
    for path in (box.profile_dir / "Default" / "Login Data", "profile/Default/Cookies",
                 box.dir / "output" / ".." / "profile" / "Local State", box.state_dir / "home" / "x",
                 "/etc/passwd", "/tmp/anything.yml", box.dir / "memory.json"):
        r = await a.tool("browser_file_upload", {"paths": [str(path)]})
        assert r["code"] == "path_not_allowed", (path, r["text"])


@aio
async def test_screen_tools_wait_while_a_credential_page_is_open(browser_rig):
    a = await browser_rig.client("pw-screen")
    async with windows.Cdp(CDP_PORT) as cdp:  # the person opens the password manager in the viewer
        person = (await cdp.call("Target.createTarget", {"url": "chrome://password-manager/passwords",
                                                         "newWindow": True}))["targetId"]
    try:
        r = await a.tool("screen_capture")
        assert r["code"] == "credentials_page_open", r["text"]
        assert (await a.tool("screen_key", {"keys": "Escape"}))["code"] == "credentials_page_open"
    finally:
        await windows.close_targets(CDP_PORT, [person])
    assert await until(lambda: _gone(person))
    assert not (await a.tool("screen_capture"))["isError"]


@aio
async def test_screen_tools_close_a_credential_page_they_bring_up(browser_rig, monkeypatch):
    rig = browser_rig
    a = await rig.client("pw-keys")
    before = set(await browser_pages())
    await a.tool("browser_tabs", {"action": "new", "url": page("K")})
    tab = next(iter(set(await browser_pages()) - before))
    cleared = []

    async def keys_that_open_the_password_manager(box, keys):
        async with windows.Cdp(CDP_PORT) as cdp:  # as if ctrl+l, the address, Return
            s = (await cdp.call("Target.attachToTarget", {"targetId": tab, "flatten": True}))["sessionId"]
            await cdp.call("Page.navigate", {"url": "chrome://password-manager/passwords"}, session_id=s)

    async def clear_clipboard(box):
        cleared.append(box.name)

    monkeypatch.setattr(rig.runtime, "screen_key", keys_that_open_the_password_manager, raising=False)
    monkeypatch.setattr(rig.runtime, "clear_clipboard", clear_clipboard, raising=False)
    r = await a.tool("screen_key", {"keys": "Return"})
    assert r["code"] == "page_not_allowed" and "clipboard emptied" in r["text"], r["text"]
    assert set(cleared) == {rig.box.name}, "the clipboard was emptied"
    assert not any("password-manager" in p["url"] for p in (await browser_pages()).values())


# ---------------------------------------------------------------------- which sites have one

def _login_data(path, rows):
    import sqlite3
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS logins (signon_realm TEXT, username_value TEXT, password_value BLOB, "
                "blacklisted_by_user INTEGER)")
    con.executemany("INSERT INTO logins VALUES (?, 'someone', x'00', ?)", rows)
    con.commit()
    con.close()


def test_an_agent_is_told_once_that_a_site_has_a_saved_password(monkeypatch, tmp_path):
    """Only which sites: the device's and the account's stores, never the ones the person said never to save
    for, never a user name or a password. A session hears it the first time it lands on such a site."""
    from types import SimpleNamespace
    from trumanbox import config, logins
    from trumanbox.mcp import tools
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path))
    box = config.Box(name="bank", index=1, chrome_profile="Default")
    folder = box.profile_dir / "Default"
    assert logins.password_hosts(box) == frozenset(), "a profile with no passwords yet"
    _login_data(folder / "Login Data", [("https://login.bank.example.com/", 0), ("https://never.example.com/", 1)])
    _login_data(folder / "Login Data For Account", [("https://www.shop.example.com/", 0),
                                                    ("android://hash@com.example.app/", 0)])
    assert logins.password_hosts(box) == {"login.bank.example.com", "shop.example.com"}

    session = SimpleNamespace(box=box)
    result: dict = {"content": []}
    tools._saved_password_note(session, result, ["https://login.bank.example.com/auth?x=1", "https://other.example.com/"])
    (note,) = [c["text"] for c in result["content"]]
    assert "saved password for login.bank.example.com" in note and "someone" not in note
    tools._saved_password_note(session, result, ["https://login.bank.example.com/again"])
    assert len(result["content"]) == 1, "once per session and site"
