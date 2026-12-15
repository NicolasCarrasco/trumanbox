"""Box memory (notes, sites, learned sites) and the sign-in check, without a browser.

Cookies are made up here: what a running Chromium answers over CDP and what a stopped one keeps in its
cookie database are both reduced to ``{"domain", "name", "value", "expires"}`` before they are judged.
The same check against a real browser is in test_mcp_browser.py.
"""
from __future__ import annotations

import shutil
import sqlite3
import time
from types import SimpleNamespace

import pytest

from trumanbox import config, logins, memory
from trumanbox.mcp import tools

DAY = 86400


@pytest.fixture
def boxes(monkeypatch, tmp_path):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    cfg = config.Config()
    for name in ("work", "personal", "qa"):
        config.add_box(cfg, name)
    config.save(cfg)
    memory._last_written.clear()
    return config.load().boxes


def cookie(domain: str, name: str, expires: float | None = None, value: str = "x") -> dict:
    return {"domain": domain, "name": name, "value": value, "expires": expires}


# ---------------------------------------------------------------------- sites and notes

def test_sites_are_host_names():
    assert memory.host_of("https://Mail.Google.com/mail/u/0/#inbox") == "mail.google.com"
    assert memory.host_of("www.github.com") == "github.com"
    assert memory.host_of("notion.so/") == "notion.so"
    for bad in ("", "localhost", "http://127.0.0.1:8080/x", "not a domain", "trumanbox.localhost", "intranet"):
        assert memory.host_of(bad) is None, bad
    assert memory.clean_sites("mail.google.com, github.com mail.google.com") == ["mail.google.com", "github.com"]
    with pytest.raises(ValueError, match="not a domain"):
        memory.clean_sites(["github.com", "no way"])
    assert memory.covers("google.com", "mail.google.com") and not memory.covers("mail.google.com", "google.com")
    assert not memory.covers("hub.com", "github.com")


@pytest.mark.parametrize("text", [
    "code 482913 for the bank", "password: hunter2!", "la clave es Gato2024", "token tb_AbCdEfGh12345678",
    "key ghp_abcdefghijklmnop", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig",
    "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dE3f", "pw Hunter2-xyz!99", "login tomsmith / pw Hunter2-xyz!99",
    "pass=Tr0ub4dor&3x", "pwd: s3cret!", "contraseña Gato2024!"])
def test_notes_refuse_what_looks_like_a_secret(boxes, text):
    with pytest.raises(memory.NoteRefused):
        memory.add_note(boxes["work"], text)
    with pytest.raises(memory.NoteRefused):
        memory.update(boxes["work"], notes=text)
    assert memory.load(boxes["work"])["notes"] == ""


@pytest.mark.parametrize("text", [
    "Signed in as you@example.com; the bank asks for a code by SMS to the person",
    "password: ask the person, never guess", "Invoices are under Billing > History since 2026-12-01",
    "Use the second account (ends 4567) for the store", "pass the cookie banner first",
    "sign in with the password saved in the browser", "the password is in 1Password"])
def test_ordinary_notes_pass(boxes, text):
    memory.add_note(boxes["work"], text)
    assert text in memory.load(boxes["work"])["notes"]


def test_agents_add_dated_lines_and_a_site_and_can_rewrite_when_full(boxes):
    box = boxes["personal"]
    memory.update(box, notes="Personal Gmail and the bank", sites=["mail.google.com"])
    data = memory.add_note(box, "  The bank   asks for a code by SMS  ", site="https://www.bank.example.com/x")
    assert data["notes"] == f"Personal Gmail and the bank\n- {time.strftime('%Y-%m-%d')}: The bank asks for a code by SMS"
    assert data["sites"] == ["mail.google.com", "bank.example.com"]
    assert memory.add_note(box, site="mail.google.com")["sites"] == data["sites"], "no duplicates"
    with pytest.raises(ValueError, match="at most 300"):
        memory.add_note(box, "x" * 301)
    while len(memory.load(box)["notes"]) < memory.NOTES_MAX - 300:
        memory.add_note(box, "y" * 250)
    with pytest.raises(memory.NotesFull):
        memory.add_note(box, "z" * 290)
    assert memory.add_note(box, "Personal Gmail and the bank (code by SMS)", replace=True)["notes"] == \
        "Personal Gmail and the bank (code by SMS)"
    assert memory.summary("\n- first line here\nsecond") == "first line here"
    assert memory.summary("a" * 300).endswith("…") and len(memory.summary("a" * 300)) == 100


def test_visits_are_remembered_per_host_and_written_sparingly(boxes):
    box = boxes["work"]
    assert memory.record_visit(box, "https://mail.google.com/mail/u/0/", now=1000)
    assert not memory.record_visit(box, "https://mail.google.com/other", now=1100), "written at most every 10 min"
    assert memory.record_visit(box, "https://mail.google.com/other", now=1000 + memory.VISIT_WRITE_EVERY_S + 1)
    assert not memory.record_visit(box, "about:blank") and not memory.record_visit(box, "data:text/html,x")
    assert not memory.record_visit(box, "http://127.0.0.1:8080/")
    assert list(memory.load(box)["visits"]) == ["mail.google.com"]


def test_owner_of_a_host(boxes):
    memory.update(boxes["personal"], sites=["google.com"])
    memory.update(boxes["work"], sites=["github.com"])
    mems = {n: memory.load(b) for n, b in boxes.items()}
    assert memory.owner_of("mail.google.com", mems) == ["personal"]
    assert memory.owner_of("github.com", mems) == ["work"]
    assert memory.owner_of("example.org", mems) == []
    # learned: qa used notion.so signed in, nobody listed it
    data = mems["qa"]
    data["visits"] = {"notion.so": {"last_used": time.time()}}
    data["logins"] = {"seen": [{"site": "notion.so"}]}
    assert memory.owner_of("www.notion.so".removeprefix("www."), mems) == ["qa"]


# ---------------------------------------------------------------------- judging cookies

def test_known_sites_are_judged_by_their_sign_in_cookie():
    now = 1_800_000_000
    jar = [cookie(".google.com", "SID", now + 300 * DAY), cookie(".google.com", "NID", now + 100 * DAY),
           cookie("github.com", "_gh_sess", None), cookie(".github.com", "logged_in", now + 300 * DAY, "no"),
           cookie(".linkedin.com", "li_at", now + 20 * 3600), cookie(".x.com", "guest_id", now + DAY)]
    assert logins.state_of(logins.judge("mail.google.com", jar, now), now)["state"] == "ok"
    assert logins.state_of(logins.judge("github.com", jar, now), now)["state"] == "signed_out"
    expiring = logins.state_of(logins.judge("linkedin.com", jar, now), now)
    assert expiring["state"] == "expiring" and "20 h" in expiring["why"] and expiring["expires"]
    missing = logins.judge("x.com", jar, now)
    assert missing["signed_in"] is False and "auth_token" in missing["why"]
    assert logins.judge("notion.so", jar, now) == {"site": "notion.so", "signed_in": False, "expires": None,
                                                    "why": "no cookies for this site"}
    later = logins.judge("mail.google.com", jar, now)
    assert logins.state_of(later, now + 301 * DAY)["state"] == "signed_out", "judged against the clock now"


def test_other_sites_by_cookie_names_that_look_like_a_sign_in():
    now = 1_800_000_000
    jar = [cookie("shop.example.cl", "wordpress_logged_in_abc", now + 10 * DAY),
           cookie("app.example.org", "PHPSESSID"), cookie("app.example.org", "_ga", now + 400 * DAY),
           cookie(".tool.example.net", "session", None)]
    assert logins.state_of(logins.judge("shop.example.cl", jar, now), now)["state"] == "ok"
    unknown = logins.state_of(logins.judge("app.example.org", jar, now), now)
    assert unknown["state"] == "unknown", "a PHP session is given to every visitor"
    session = logins.state_of(logins.judge("tool.example.net", jar, now), now)
    assert session["state"] == "ok" and session["expires"] is None
    assert logins.judge("old.example.cl", [cookie("old.example.cl", "auth", now - 10)], now)["signed_in"] is False


def test_analytics_cookies_are_not_a_sign_in():
    now = 1_800_000_000
    jar = [cookie("news.example.com", "optimizelySession", None), cookie("news.example.com", "_ga", now + DAY),
           cookie("docs.example.org", "rl_session", now + DAY), cookie("docs.example.org", "ajs_user_id", now + DAY),
           cookie("lab.example.net", "amplitude_id_abc", now + DAY), cookie("lab.example.net", "_hjSessionUser_1", now + DAY),
           cookie("lab.example.net", "intercom-session-x", now + DAY), cookie("lab.example.net", "mp_x_mixpanel", now + DAY),
           cookie("work.example.com", "rl_session", now + DAY), cookie("work.example.com", "session", now + DAY)]
    for site in ("news.example.com", "docs.example.org", "lab.example.net"):
        assert logins.judge(site, jar, now)["signed_in"] is None, site
    assert logins.judge("work.example.com", jar, now)["signed_in"] is True, "a real session cookie still counts"


def _profile_db(box: config.Box, rows: list[tuple]) -> None:
    db = box.profile_dir / "Default" / "Network" / "Cookies"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE cookies (host_key TEXT, name TEXT, value TEXT, encrypted_value BLOB, "
                "expires_utc INTEGER, has_expires INTEGER)")
    for host, name, expires in rows:
        chromium = int((expires + logins._EPOCH_1601) * 1e6) if expires else 0
        con.execute("INSERT INTO cookies VALUES (?, ?, '', x'763130', ?, ?)", (host, name, chromium, int(bool(expires))))
    con.commit()
    con.close()


@pytest.mark.asyncio
async def test_a_sleeping_box_is_checked_from_its_profile_without_waking(boxes, monkeypatch):
    box = boxes["personal"]
    asked: list[int] = []

    async def no_browser(port, timeout=3):
        asked.append(port)
        return None
    monkeypatch.setattr("trumanbox.mcp.windows.debugger_url", no_browser)
    memory.update(box, sites=["mail.google.com", "github.com"])
    assert [x["state"] for x in logins.report(memory.load(box))] == ["unknown", "unknown"], "not checked yet"

    data = await logins.check(box)  # a box whose browser never started: nothing signed in
    assert [x["state"] for x in logins.report(data)] == ["signed_out", "signed_out"]

    now = time.time()
    _profile_db(box, [(".google.com", "SID", now + 30 * DAY), (".google.com", "NID", now + 30 * DAY),
                      ("github.com", "_gh_sess", None), (".instagram.com", "sessionid", now + 5 * 3600)])
    memory.record_visit(box, "https://mail.google.com/mail/u/0/")
    memory.record_visit(box, "https://docs.python.org/3/")
    data = await logins.check(box)
    assert [(x["site"], x["state"], x.get("seen", False)) for x in logins.report(data)] == [
        ("mail.google.com", "ok", False), ("github.com", "signed_out", False), ("instagram.com", "expiring", True)]
    assert data["logins"]["source"] == "profile" and asked == [box.cdp_port] * 2
    assert [s["site"] for s in memory.seen_sites(data)] == ["mail.google.com", "instagram.com"], \
        "visited and signed in, then known sites the person signed in to; never a public page"

    before = data["logins"]["checked"]
    assert (await logins.check(box))["logins"]["checked"] == before, "nothing changed: the last check stands"
    memory.update(box, sites=["mail.google.com", "github.com", "instagram.com"])
    data = await logins.check(box)
    assert data["logins"]["checked"] > before, "new sites are checked at once"
    assert logins.report(data)[2]["state"] == "expiring"


@pytest.mark.asyncio
async def test_seen_sites_are_in_logins_even_when_nobody_registered_them(boxes, monkeypatch):
    """A box signed in to Google with no sites at all: logins says so, instead of an empty list that sends
    the agent to ask the person to sign in for nothing."""
    box = boxes["work"]

    async def no_browser(port, timeout=3):
        return None
    monkeypatch.setattr("trumanbox.mcp.windows.debugger_url", no_browser)
    now = time.time()
    _profile_db(box, [(".google.com", "SID", now + 400 * DAY), ("app.example.cl", "auth_token", now + 30 * DAY),
                      ("old.example.cl", "auth", now + 30 * DAY)])
    memory.record_visit(box, "https://app.example.cl/inicio")
    memory.record_visit(box, "https://old.example.cl/")
    data = await logins.check(box)
    assert data["sites"] == []
    listed = [(x["site"], x["state"], x["seen"]) for x in logins.report(data)]
    assert sorted(listed) == [("app.example.cl", "ok", True), ("google.com", "ok", True), ("old.example.cl", "ok", True)]
    assert logins.report(data, seen_limit=1) == logins.report(data)[:1], "capped"

    # A seen site that loses its sign-in stays, as signed_out: the agent learns it must ask the person.
    shutil.rmtree(box.profile_dir / "Default")
    _profile_db(box, [(".google.com", "SID", now + 400 * DAY), ("app.example.cl", "auth_token", now + 30 * DAY)])
    data = await logins.check(box, force=True)
    states = {x["site"]: x["state"] for x in logins.report(data)}
    assert states == {"app.example.cl": "ok", "google.com": "ok", "old.example.cl": "signed_out"}

    # Registered, a seen site is listed once, as a site (the same sign-in under a parent domain too).
    memory.add_note(box, None, site="mail.google.com")
    data = await logins.check(box)
    assert [x["site"] for x in logins.report(data) if not x.get("seen")] == ["mail.google.com"]
    assert "google.com" not in [x["site"] for x in logins.report(data) if x.get("seen")]


@pytest.mark.asyncio
async def test_a_site_added_by_a_note_is_checked_at_once(boxes, monkeypatch):
    box = boxes["personal"]

    async def no_browser(port, timeout=3):
        return None
    monkeypatch.setattr("trumanbox.mcp.windows.debugger_url", no_browser)
    _profile_db(box, [("intranet.example.cl", "auth_token", time.time() + 30 * DAY)])
    data = await logins.check(box)
    before = data["logins"]["checked"]
    assert logins.report(data) == [], "not seen: no agent opened it and it is not a known site"
    memory.add_note(box, None, site="intranet.example.cl")
    data = await logins.check(box, max_age_s=300)
    assert data["logins"]["checked"] > before, "a new site is checked at once, whatever the age of the last check"
    assert [(x["site"], x["state"]) for x in logins.report(data)] == [("intranet.example.cl", "ok")]


def test_seen_sites_judged_before_they_were_stored_read_as_signed_in(boxes):
    box = boxes["qa"]
    data = memory.load(box)
    data["logins"] = {"checked": 1, "sites": [], "seen": [{"site": "notion.so"}]}
    item = logins.report(data)
    assert [(x["site"], x["state"], x["seen"]) for x in item] == [("notion.so", "ok", True)]


@pytest.mark.asyncio
async def test_reset_forgets_what_was_learned_but_keeps_notes_and_sites(boxes):
    box = boxes["work"]
    memory.update(box, notes="Company Google account", sites=["google.com"])
    memory.record_visit(box, "https://mail.google.com/")
    data = memory.load(box)
    data["logins"] = {"checked": 1, "sites": [], "seen": [{"site": "mail.google.com"}]}
    memory.save(box, data)
    memory.forget_learned(box)
    data = memory.load(box)
    assert data["notes"] == "Company Google account" and data["sites"] == ["google.com"]
    assert data["visits"] == {} and data["logins"] is None
    assert memory.path(box).stat().st_mode & 0o777 == 0o600


# ---------------------------------------------------------------------- what the agent reads after a browser_* call

class FakeSession:
    def __init__(self, box: config.Box, windows: int = 1, scope=None):
        self.box, self.n, self.scope, self.tabs_warned = box, windows, scope, 0

    def windows(self) -> set[str]:
        return {f"t{i}" for i in range(self.n)}


def result(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": False}


def test_after_a_browser_call(boxes, monkeypatch):
    monkeypatch.setattr(tools, "TAB_SOFT_CAP", 3)
    memory.update(boxes["personal"], sites=["google.com"])
    s = FakeSession(boxes["work"])

    nav = tools._after_browser(s, "browser_navigate", {"url": "https://mail.google.com/mail/u/0/"},
                               result("### Page\n- Page URL: https://mail.google.com/mail/u/0/\n- Page Title: Inbox"))
    assert "mail.google.com" in memory.load(boxes["work"])["visits"], "the page's host is remembered for this box"
    assert len(nav["content"]) == 1, "the hint about another box's site comes later, after a cookie check (test_share_link)"

    tabs = tools._after_browser(s, "browser_tabs", {"action": "list"}, result("- 0: (current) [Inbox](https://x.org)"))
    assert tabs["content"][0]["text"].startswith("Your tabs in box 'work': 1.") and "(current)" in tabs["content"][1]["text"]

    s.n = 4
    warned = tools._after_browser(s, "browser_snapshot", {}, result("snapshot"))
    assert "you have 4 tabs open" in warned["content"][-1]["text"]
    assert len(tools._after_browser(s, "browser_snapshot", {}, result("snapshot"))["content"]) == 1, "said once per count"
    s.n = 5
    assert "5 tabs" in tools._after_browser(s, "browser_click", {}, result("clicked"))["content"][-1]["text"]
    s.n = 2
    tools._after_browser(s, "browser_click", {}, result("clicked"))
    assert s.tabs_warned == 0

    failed = {"content": [{"type": "text", "text": "Error"}], "isError": True}
    assert tools._after_browser(s, "browser_navigate", {"url": "https://mail.google.com"}, failed) == failed


def test_the_instructions_carry_the_box_memory(boxes):
    memory.update(boxes["personal"], notes="Personal Gmail\nmore", sites=["mail.google.com", "github.com"])
    hub = tools.hub_instructions(config.load())
    assert "personal (no purpose set, autonomy ask, sites: mail.google.com, github.com)" in hub
    assert "box_note" in hub and "seen_sites" in hub and "work in one tab" in hub.lower()
    one = tools.instructions(boxes["personal"])
    assert "Sites of this box: mail.google.com, github.com." in one and "Its notes begin: Personal Gmail" in one
    assert "box_note" in tools.instructions(boxes["qa"]) and "Sites of this box" not in tools.instructions(boxes["qa"])


def test_the_instructions_say_where_to_click_sign_in_with_google(boxes):
    # x.com and many others lay Google's button iframe, transparent, over their own button. Playwright's click on
    # the iframe's button (the ref the snapshot offers) is ignored by Google and leaves the page's button dead for
    # every later click, a real mouse included, until the page is reloaded (measured 2026-12-14, plain Chrome too).
    for text in (tools.instructions(boxes["personal"]), tools.hub_instructions(config.load()),
                 tools.hub_instructions(config.load(), scope=frozenset({"personal"}))):
        assert "click the site's button, not the one in Google's iframe" in text and "until a reload" in text


def test_a_token_is_refused_as_a_token():
    assert memory.secret_reason("ghp_" + "a1B2" * 9) == "it contains what looks like an API key or token"
