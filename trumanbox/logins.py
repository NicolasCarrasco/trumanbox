"""Are a box's sign-ins still alive? Answered from cookies alone: no page is loaded, nothing is clicked.

For each of the box's ``sites`` (``trumanbox.memory``) the check looks at the cookies that browser would
send to that site:

- a running box is asked over CDP (``Storage.getCookies``, one call for the whole browser);
- a sleeping box is not woken: its cookie database is read from the profile, read-only (names and expiry
  dates are stored in clear; values may be encrypted and are not needed);

and says, per site, ``ok`` (a sign-in cookie is there and lasts more than ``EXPIRING_HOURS``),
``expiring`` (it ends sooner), ``signed_out`` (no cookies for the site, or the sign-in cookie of a site
it knows is missing) or ``unknown`` (cookies, but none that looks like a sign-in: the site may keep it
elsewhere). Sites it knows (Google, GitHub, Microsoft...) are judged by the cookie that carries their
sign-in; others by cookie names that look like one (``session``, ``auth``, ``token``...).

It also learns ``seen_sites``: of the hosts agents opened in the box, the ones with a sign-in, plus the
known sites signed in by the person directly. Those are judged by the same check and ``report`` lists them
after the box's own sites (marked ``"seen": true``, at most ``memory.SEEN_SHOWN``): a box signed in to Google
that nobody registered as a Google box still says so. A seen site that loses its sign-in stays listed, as
``signed_out``, while agents keep using it.

The result is kept in ``memory.json`` with the moment it was taken. It is taken again when the box's
browser has changed since (it woke up, or restarted), when its sites change, and otherwise at most every
``CHECK_MINUTES``. Nothing here signs in, refreshes or visits anything: keeping sessions alive is a
different feature.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import time
from pathlib import Path

from . import memory, profiles
from .config import Box

log = logging.getLogger("trumanbox.logins")

EXPIRING_HOURS = float(os.environ.get("TRUMANBOX_LOGIN_EXPIRING_HOURS", "48"))
CHECK_MINUTES = float(os.environ.get("TRUMANBOX_LOGIN_CHECK_MINUTES", "60"))

# Sites whose sign-in cookie is known: the site (and every host under it) -> cookie names, any of which
# means "signed in". Without one of them the site is signed out, whatever else it stored.
KNOWN: dict[str, set[str]] = {
    "google.com": {"SID", "__Secure-1PSID", "__Secure-3PSID", "SAPISID"},
    "youtube.com": {"SID", "__Secure-1PSID", "__Secure-3PSID", "SAPISID", "LOGIN_INFO"},
    "github.com": {"user_session", "__Host-user_session_same_site"},
    "microsoftonline.com": {"ESTSAUTHPERSISTENT", "ESTSAUTH"},
    "live.com": {"__Host-MSAAUTH", "MSPAuth"},
    "facebook.com": {"c_user", "xs"},
    "instagram.com": {"sessionid"},
    "x.com": {"auth_token"},
    "twitter.com": {"auth_token"},
    "linkedin.com": {"li_at"},
    "slack.com": {"d"},
    "notion.so": {"token_v2"},
    "reddit.com": {"reddit_session", "token_v2"},
    "chatgpt.com": {"__Secure-next-auth.session-token"},
    "claude.ai": {"sessionKey"},
    "atlassian.net": {"cloud.session.token", "tenant.session.token"},
    "amazon.com": {"at-main", "sess-at-main"},
}
_GENERIC = re.compile(r"(?i)sess|auth|token|login|logged|jwt|remember|^sid$|_sid$|^uid$|user_?id")
# Names that look like a sign-in but are given to every visitor (server sessions, CSRF, bot checks).
_ANONYMOUS = {"phpsessid", "jsessionid", "asp.net_sessionid", "aspsessionid", "csrftoken", "xsrf-token",
              "_csrf", "csrf_token", "__cf_bm", "cf_clearance", "aws-waf-token", "sessionid_anon"}
# Analytics and tracking cookies, also given to every visitor; some carry "session" or "user_id" in the
# name (optimizelySession, rl_session, ajs_user_id, amplitude_id...). Matched as a prefix, case ignored.
_ANALYTICS = ("optimizely", "_hj", "rl_", "ajs_", "amplitude", "amp_", "intercom-", "mp_", "_mkto",
              "_pk_", "_ga", "_gid", "_gat", "_fbp", "_fbc", "_gcl", "__utm", "__hs", "hubspot", "_clck",
              "_clsk", "_uet", "_ttp", "_tt_", "_scid", "_rdt_", "_pin_", "__qca", "_dc_gtm", "ab.storage",
              "mixpanel", "segment", "heap", "_lr_", "_vwo", "_cs_", "fs_", "drift", "__stripe_",
              "datadome", "_dd_s", "sentry", "_sp_", "s_sess", "s_vi", "s_fid", "s_cc")


def _anonymous(name: str) -> bool:
    low = name.lower()
    return low in _ANONYMOUS or low.startswith(_ANALYTICS)

_EPOCH_1601 = 11644473600  # seconds between 1601-01-01 (Chromium's cookie clock) and 1970-01-01

_locks: dict[str, asyncio.Lock] = {}
_running: set[str] = set()


# ---------------------------------------------------------------------- judging

def _cookie_domain(c: dict) -> str:
    return str(c.get("domain") or "").lstrip(".").lower()


def relevant(site: str, cookies: list[dict]) -> list[dict]:
    """The cookies the browser sends to ``site``, plus those of its own subdomains."""
    return [c for c in cookies if (d := _cookie_domain(c)) and (memory.covers(d, site) or memory.covers(site, d))]


def known_names(site: str) -> set[str] | None:
    for parent, names in KNOWN.items():
        if memory.covers(parent, site):
            return names
    return None


def judge(site: str, cookies: list[dict], now: float | None = None) -> dict:
    """What the cookies say about one site: ``{"site", "signed_in": True|False|None, "expires", "why"}``.
    ``expires`` is epoch seconds of the longest-lived sign-in cookie (None: it lasts the browser
    session). ``signed_in`` None is "cannot tell"."""
    now = now or time.time()
    mine = [c for c in relevant(site, cookies) if c.get("expires") is None or c["expires"] > now]
    if not mine:
        return {"site": site, "signed_in": False, "expires": None, "why": "no cookies for this site"}
    names = known_names(site)
    if names is not None:
        if any(c.get("name") == "logged_in" and c.get("value") == "no" for c in mine):
            return {"site": site, "signed_in": False, "expires": None, "why": "the site says it is signed out"}
        auth = [c for c in mine if c.get("name") in names]
        if not auth:
            return {"site": site, "signed_in": False, "expires": None,
                    "why": f"its sign-in cookie ({sorted(names)[0]}) is not there"}
    else:
        auth = [c for c in mine if _GENERIC.search(str(c.get("name") or ""))
                and not _anonymous(str(c.get("name") or ""))]
        if not auth:
            return {"site": site, "signed_in": None, "expires": None,
                    "why": "it has cookies, but none looks like a sign-in"}
    lasting = [c["expires"] for c in auth if c.get("expires") is not None]
    if len(lasting) < len(auth):  # a session cookie: it lasts as long as the browser keeps it
        return {"site": site, "signed_in": True, "expires": None, "why": "sign-in cookie found (no end date)"}
    return {"site": site, "signed_in": True, "expires": max(lasting), "why": "sign-in cookie found"}


def _clock(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def state_of(item: dict, now: float | None = None) -> dict:
    """One judged site as the agent and the panel see it: ``{"site", "state", "expires", "why"}``, with
    ``state`` ok, expiring, signed_out or unknown, worked out against the clock now."""
    now = now or time.time()
    expires = item.get("expires")
    if item.get("signed_in") is None:
        state, why = "unknown", item.get("why", "")
    elif not item.get("signed_in"):
        state, why = "signed_out", item.get("why", "")
    elif expires is not None and expires <= now:
        state, why = "signed_out", f"its sign-in cookie expired at {_clock(expires)}"
    elif expires is not None and expires - now < EXPIRING_HOURS * 3600:
        hours = max(1, round((expires - now) / 3600))
        state, why = "expiring", f"its sign-in cookie ends in about {hours} h"
    else:
        state, why = "ok", item.get("why", "")
    return {"site": item.get("site"), "state": state, "expires": _clock(expires) if expires else None, "why": why}


# ---------------------------------------------------------------------- reading cookies

def cookie_db(box: Box) -> Path | None:
    folder = profiles.folder(box)  # the profile agents use (a box's browser may hold several)
    for p in (folder / "Network" / "Cookies", folder / "Cookies"):
        if p.is_file():
            return p
    return None


def read_profile(db: Path) -> list[dict]:
    """The cookies of a stopped browser, from its database (read-only, never locked or changed)."""
    con = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True, timeout=2)
    try:
        rows = con.execute("SELECT host_key, name, value, expires_utc, has_expires FROM cookies").fetchall()
    finally:
        con.close()
    out = []
    for host, name, value, expires, has_expires in rows:
        out.append({"domain": host, "name": name, "value": value or None,
                    "expires": expires / 1e6 - _EPOCH_1601 if has_expires and expires else None})
    return out


# ---------------------------------------------------------------------- passwords saved in the browser

_password_hosts: dict[str, tuple[tuple, frozenset[str]]] = {}  # box -> (the files as they were, the hosts)


def password_hosts(box: Box) -> frozenset[str]:
    """The hosts the box's browser has a saved password for (``memory.host_of`` form). Only which sites:
    user names and passwords are never read. From the pinned profile's ``Login Data`` files (the device's and
    the signed-in account's), read-only; sites the person told the browser never to save for are left out.
    Empty when it cannot be read."""
    folder = profiles.folder(box)
    files = [f for f in (folder / "Login Data", folder / "Login Data For Account") if f.is_file()]
    try:
        stamp = tuple((str(f), f.stat().st_mtime_ns, f.stat().st_size) for f in files)
    except OSError:
        return frozenset()
    cached = _password_hosts.get(box.name)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    hosts: set[str] = set()
    for f in files:
        try:
            con = sqlite3.connect(f"file:{f}?mode=ro&immutable=1", uri=True, timeout=2)
            try:
                rows = con.execute("SELECT DISTINCT signon_realm FROM logins WHERE blacklisted_by_user = 0").fetchall()
            finally:
                con.close()
        except sqlite3.Error as exc:
            log.info("%s: could not read which sites have a saved password (%s): %s", box.name, f.name, exc)
            continue
        for (realm,) in rows:
            host = memory.host_of(realm) if isinstance(realm, str) and realm.startswith("http") else None
            if host:
                hosts.add(host)
    found = frozenset(hosts)
    _password_hosts[box.name] = (stamp, found)
    return found


async def read_browser(port: int) -> list[dict]:
    """Every cookie of a running browser, over CDP. Raises BoxError when it does not answer."""
    from .mcp.windows import Cdp  # here: the gateway is optional for the rest of the daemon
    async with Cdp(port, timeout=5) as cdp:
        raw = (await cdp.call("Storage.getCookies")).get("cookies", [])
    return [{"domain": c.get("domain"), "name": c.get("name"), "value": c.get("value"),
             "expires": None if c.get("session") or (c.get("expires") or -1) < 0 else float(c["expires"])}
            for c in raw]


async def _source(box: Box) -> tuple[str, str] | None:
    """Where the cookies can be read now, and what identifies them: ("browser", its websocket URL, which
    changes on every start) or ("profile", the database's modification time). None: nowhere."""
    from .mcp.windows import debugger_url
    url = await debugger_url(box.cdp_port, timeout=2)
    if url:
        return "browser", url
    db = cookie_db(box)
    if db is not None:
        try:
            return "profile", f"{db}:{db.stat().st_mtime_ns}"
        except OSError:
            return None
    return "profile", "none"  # a box whose browser never started: no cookies at all


# ---------------------------------------------------------------------- the check

def stale(data: dict, now: float | None = None, max_age_s: float | None = None) -> bool:
    rec = data.get("logins")
    if not rec or rec.get("sites") is None:
        return True
    if sorted(x.get("site") for x in rec["sites"]) != sorted(data["sites"]):
        return True
    age = (now or time.time()) - float(rec.get("checked") or 0)
    return age > (CHECK_MINUTES * 60 if max_age_s is None else max_age_s)


async def check(box: Box, *, force: bool = False, max_age_s: float | None = None) -> dict:
    """Check the box's sites now if the last check is out of date (see the module), and return the
    box's memory with the result in ``logins``. Never raises: a browser that does not answer leaves the
    last result as it was."""
    lock = _locks.setdefault(box.name, asyncio.Lock())
    async with lock:
        data = memory.load(box)
        try:
            source = await _source(box)
        except Exception:  # noqa: BLE001
            source = None
        rec = data.get("logins") or {}
        if source is None:
            return data
        if not force and rec.get("key") == source[1] and not stale(data, max_age_s=max_age_s):
            return data
        try:
            if source[0] == "browser":
                cookies = await read_browser(box.cdp_port)
            elif source[1] == "none":
                cookies = []
            else:
                cookies = await asyncio.get_running_loop().run_in_executor(None, read_profile, cookie_db(box))
        except Exception as e:  # noqa: BLE001 - a check that fails says nothing new
            log.info("%s: sign-in check failed: %s", box.name, e)
            return data
        now = time.time()
        sites = [judge(site, cookies, now) for site in data["sites"]]
        before = {x.get("site") for x in rec.get("seen") or [] if isinstance(x, dict)}
        seen = []
        for h in data["visits"]:  # opened by agents: signed in now, or signed in at the last check
            item = judge(h, cookies, now)
            if item.get("signed_in") or (h in before and item.get("signed_in") is False):
                seen.append(item)
        for parent in KNOWN:  # signed in by the person, through the viewer
            if not any(memory.covers(parent, x["site"]) for x in seen) \
                    and (item := judge(parent, cookies, now)).get("signed_in"):
                seen.append(item)
        data = memory.load(box)  # what changed while the cookies were read stays
        data["logins"] = {"checked": now, "key": source[1], "source": source[0], "sites": sites, "seen": seen}
        memory.save(box, data)
        return data


def report(data: dict, now: float | None = None, seen_limit: int = memory.SEEN_SHOWN) -> list[dict]:
    """``logins`` as boxes_list, box_info and the panel show it: one entry per site of the box, in the
    order of ``sites`` (a site the last check did not cover is ``unknown``), then up to ``seen_limit`` of
    its ``seen_sites``, most recently used first, marked ``"seen": true``. A seen site that is, contains or
    lies under one of the box's sites is the same sign-in and is not repeated."""
    rec = data.get("logins") or {}
    judged = {x.get("site"): x for x in rec.get("sites") or []}
    out = []
    for site in data["sites"]:
        item = judged.get(site)
        out.append(state_of(item, now) if item else
                   {"site": site, "state": "unknown", "expires": None, "why": "not checked yet"})
    seen = {x.get("site"): x for x in rec.get("seen") or [] if isinstance(x, dict) and x.get("site")}
    for s in memory.seen_sites(data, memory.VISITS_KEPT):
        if len(out) - len(data["sites"]) >= seen_limit:
            break
        host = s["site"]
        if any(memory.covers(site, host) or memory.covers(host, site) for site in data["sites"]):
            continue
        item = seen.get(host) or {}
        if "signed_in" not in item:  # learned before seen sites were judged: signed in at that check
            item = {"site": host, "signed_in": True, "expires": None, "why": "sign-in cookie found"}
        out.append({**state_of(item, now), "seen": True})
    return out


def checked_at(data: dict) -> str | None:
    t = (data.get("logins") or {}).get("checked")
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) if t else None


def refresh_soon(box: Box, spawn) -> None:
    """For a caller that must not wait (the panel's state document): start a check in the background
    with ``spawn`` when the last one is out of date and none is running."""
    if box.name in _running or not stale(memory.load(box)):
        return
    _running.add(box.name)

    async def run():
        try:
            await check(box)
        finally:
            _running.discard(box.name)
    spawn(run())
