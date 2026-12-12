"""Pages an agent may not open: the browser's own password manager and the other places it keeps credentials.

The box's browser shows the passwords it saved, in clear, to whoever opens ``chrome://password-manager``: on
Linux it asks for no system password first. Its settings pages also carry private APIs (``autofillPrivate``,
``settingsPrivate``) that a script run in them can call. A person opens those pages through the viewer and
must keep being able to; an agent must not. Two rules:

- ``agent_may_open(url)``: what an agent's tabs may show. Ordinary web pages yes; of the browser's own pages
  only a short allowlist (new tab, history, downloads, version); never ``passwords.google.com``. The CDP
  filter refuses navigations to anything else and closes an agent tab that ends up there anyway.
- ``is_credential_page(url)``: the narrower set that shows saved credentials. While a person has one open,
  the screen_* tools wait (they would let the agent look at it or click "Copy password").

A managed browser policy (``URLBlocklist``) would block those pages for the person too, so the rule lives in
the MCP layer, which only agents go through.
"""
from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

from .. import config

# Browser pages an agent may open (scheme://host, compared in lowercase; a path below them is fine).
_ALLOWED_INTERNAL = (
    "about:blank", "about:srcdoc",
    "chrome://newtab", "chrome://new-tab-page", "chrome://new-tab-page-third-party",
    "chrome-search://local-ntp", "chrome-search://most-visited",
    "chrome://history", "chrome://downloads", "chrome://version",
    "chrome-error://chromewebdata",
)
# Schemes of the browser's own pages, extensions and tools. Anything else (http, https, data, blob...) is the web.
_INTERNAL_SCHEMES = {"chrome", "chrome-untrusted", "chrome-extension", "chrome-search", "chrome-error",
                     "chrome-native", "devtools", "about", "edge", "brave", "opera", "vivaldi", "view-source"}
# Web hosts that show saved passwords (Google Password Manager on the web).
_CREDENTIAL_HOSTS = {"passwords.google.com", "passwords.google"}
# Browser pages that show saved credentials, payment methods or addresses.
_CREDENTIAL_PAGES = ("chrome://password-manager", "chrome://settings/passwords", "chrome://settings/autofill",
                     "chrome://settings/payments", "chrome://settings/addresses", "chrome://settings/passkeys",
                     "chrome://settings/yourSavedInfo", "chrome://wallet")


def _extra_allowed() -> tuple[str, ...]:
    """The setting ``agent_allow_pages`` (settings.json, or TRUMANBOX_AGENT_ALLOW_PAGES separated by commas)."""
    from .. import settings
    return tuple(p.strip().lower().rstrip("/") for p in settings.get("agent_allow_pages") if p.strip())


def _normal(url: str) -> str:
    """Lowercase, ``about:x`` as Chromium shows it (``chrome://x``, except blank and srcdoc), and no
    doubled slashes or dot segments in the path."""
    u = (url or "").strip().lower()
    if u.startswith("view-source:"):
        u = u[len("view-source:"):]
    if u.startswith("about:") and not u.startswith(("about:blank", "about:srcdoc")):
        u = "chrome://" + u[len("about:"):]
    parts = urlsplit(u)
    if parts.scheme and parts.netloc:
        segs = [s for s in parts.path.split("/") if s not in ("", ".")]
        return f"{parts.scheme}://{parts.netloc}/{'/'.join(segs)}".rstrip("/")
    return u


def _under(url: str, prefixes: tuple[str, ...]) -> bool:
    return any(url == p or url.startswith(p + "/") or url.startswith(p + "?") or url.startswith(p + "#")
               for p in prefixes)


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").rstrip(".")
    except ValueError:
        return ""


def is_credential_page(url: str) -> bool:
    """A page that shows saved passwords, passkeys, payment methods or addresses."""
    u = _normal(url)
    return _under(u, _CREDENTIAL_PAGES) or _host(u) in _CREDENTIAL_HOSTS


# Every box's Chromium answers raw CDP on 127.0.0.1:<CDP_BASE + index>, with no password. A tab showing a page
# of that address may script it (same origin), and from there drive any box's browser: its cookies, its saved
# passwords, every page TrumanBox keeps from agents. No agent tab may open it, under any spelling of loopback.
# The browser's managed policy blocks the same addresses for everybody (runtime._write_policy).
CDP_PORTS = range(config.CDP_BASE + 1, config.CDP_BASE + 1000)


def _loopback(host: str) -> bool:
    host = host.strip("[]").rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:  # what a browser also reads as IPv4: 127.1, 2130706433, 0x7f.0.0.1, 0177.0.0.1
            ip = ipaddress.ip_address(socket.inet_aton(host))
        except (OSError, ValueError):
            return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_unspecified


def is_internal_service(url: str) -> bool:
    """A box's raw CDP endpoint, however the loopback address is written."""
    raw = (url or "").strip()
    if raw.lower().startswith("view-source:"):
        raw = raw[len("view-source:"):]
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https", "ws", "wss") or port not in CDP_PORTS:
        return False
    return _loopback(parts.hostname or "")


def agent_may_open(url: str) -> bool:
    """Whether an agent's tab may show ``url``. Empty URLs (a tab being created) are allowed."""
    raw = (url or "").strip()
    if not raw:
        return True
    u = _normal(raw)
    if is_credential_page(u) or is_internal_service(raw):
        return False
    if (urlsplit(u).scheme or u.split(":", 1)[0]) not in _INTERNAL_SCHEMES:
        return True
    return _under(u, _ALLOWED_INTERNAL + _extra_allowed())


def is_browser_ui(url: str) -> bool:
    """A piece of the browser's own window drawn as a page (the address bar's suggestions, side panels):
    listed among the tabs, but not a tab."""
    u = _normal(url)
    return u.split(":", 1)[0] in ("chrome", "chrome-untrusted") and _host(u).endswith(".top-chrome")


def refusal(url: str) -> str:
    """The message an agent gets when it tries to open ``url``."""
    if is_internal_service(url):
        return (f"TrumanBox: agents may not open {url.strip()[:200]}: it is a box browser's own control port, "
                f"which would give a page full control of that browser. Use the browser_* tools instead.")
    return (f"TrumanBox: agents may not open {url.strip()[:200]}. The browser's password manager, its settings "
            f"and its other internal pages (and passwords.google.com) show saved credentials, so they are for the "
            f"person, through the viewer. To sign in, open the site's login page: the browser fills what it saved.")
