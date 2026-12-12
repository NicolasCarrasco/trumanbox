"""What a box remembers about itself, so that the next agent session does not start blind.

Per box, in ``<data>/boxes/<name>/memory.json`` (docs/ARCHITECTURE.md, "Box memory"):

- ``notes``: free text, written by the person (panel, API, CLI) and added to by agents (``box_note``):
  which account lives there, what a site needs ("asks for a code by SMS"), quirks. Never secrets: a
  note that looks like a password, a one-time code or a token is refused.
- ``sites``: the domains this box is signed in to, or meant for. Agents pick the box whose sites include
  the site they are about to open.
- ``visits``: learned, never typed: the hosts agents opened in this box and when they last did
  (``record_visit``). With the last sign-in check (``trumanbox.logins``) they become ``seen_sites``, the
  sites used here with a signed-in session.
- ``logins``: the last sign-in check of the box's sites (written by ``trumanbox.logins``).

Everything here is synchronous and small: the daemon is the only writer and runs one event loop, so a
read-modify-write without an ``await`` in the middle cannot interleave with another.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from .config import Box

NOTES_MAX = 2000         # characters in a box's notes
NOTE_ADD_MAX = 300       # characters an agent adds at once
SITES_MAX = 20
VISITS_KEPT = 40         # hosts remembered per box (the most recently used)
SEEN_SHOWN = 10          # of those, how many seen_sites lists
VISIT_WRITE_EVERY_S = 600  # a host visited again is written to disk at most this often

_HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")


def path(box: Box) -> Path:
    return box.dir / "memory.json"


def _empty() -> dict:
    return {"notes": "", "sites": [], "visits": {}, "logins": None}


def load(box: Box) -> dict:
    try:
        raw = json.loads(path(box).read_text())
    except (OSError, ValueError):
        raw = {}
    data = _empty()
    if isinstance(raw, dict):
        if isinstance(raw.get("notes"), str):
            data["notes"] = raw["notes"][:NOTES_MAX]
        if isinstance(raw.get("sites"), list):
            data["sites"] = [s for s in raw["sites"] if isinstance(s, str)][:SITES_MAX]
        if isinstance(raw.get("visits"), dict):
            data["visits"] = {h: v for h, v in raw["visits"].items() if isinstance(v, dict)}
        if isinstance(raw.get("logins"), dict):
            data["logins"] = raw["logins"]
    return data


def save(box: Box, data: dict) -> None:
    p = path(box)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # notes can be personal
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(data, indent=1))
        tmp.replace(p)
    except OSError:
        pass  # memory is a help, never a reason for a tool call to fail


# ---------------------------------------------------------------------- sites

def host_of(value: str) -> str | None:
    """``"https://Mail.Google.com/u/0"`` -> ``"mail.google.com"``; a bare domain stays a domain. Leading
    ``www.`` goes (it is the same site). None for anything that is not a public host name."""
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    if not value:
        return None
    host = urlsplit(value if "//" in value else "//" + value).hostname or ""
    host = host.rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not _HOST.match(host) or "." not in host or host.endswith(".localhost") or host == "localhost":
        return None
    if re.fullmatch(r"[\d.]+", host):  # an IP address: not a site anybody signs in to by name
        return None
    return host


def covers(site: str, host: str) -> bool:
    """A site covers a host when it is the same name or a parent domain: ``google.com`` covers
    ``mail.google.com``."""
    return host == site or host.endswith("." + site)


def clean_sites(values) -> list[str]:
    """Validated, de-duplicated sites. ``ValueError`` names the first one that is not a domain."""
    if isinstance(values, str):
        values = [v for v in re.split(r"[\s,]+", values) if v]
    if not isinstance(values, list):
        raise ValueError("sites is a list of domains, like [\"mail.google.com\", \"github.com\"]")
    out: list[str] = []
    for v in values:
        host = host_of(v) if isinstance(v, str) else None
        if host is None:
            raise ValueError(f"{v!r} is not a domain (for example mail.google.com)")
        if host not in out:
            out.append(host)
    if len(out) > SITES_MAX:
        raise ValueError(f"a box lists at most {SITES_MAX} sites")
    return out


# ---------------------------------------------------------------------- notes

_SECRET_HINTS = [
    (re.compile(r"(?i)\b(password|passwd|pwd|passcode|contrase[nñ]a|clave|senha|pin)\b\s*(is|es|=|:)\s*"
                r"\S*[\d!@#$%^&*?]\S*"), "it looks like a password"),
    (re.compile(r"(?<![\d/.:-])\d{6,8}(?![\d/.:-])"), "it contains a 6 to 8 digit number, like a one-time code"),
    (re.compile(r"\b(tb|sk|pk|rk|ghp|gho|ghs|github_pat|xox[abpr]|glpat|AKIA)[-_][A-Za-z0-9_-]{8,}"),
     "it contains what looks like an API key or token"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), "it contains what looks like a token (JWT)"),
    (re.compile(r"(?=[A-Za-z0-9+/_-]*\d)(?=[A-Za-z0-9+/_-]*[a-z])(?=[A-Za-z0-9+/_-]*[A-Z])[A-Za-z0-9+/_-]{32,}"),
     "it contains a long random string, like a key or a token"),
    (re.compile(r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY-----"), "it contains a private key"),
]


class NoteRefused(ValueError):
    """The note looks like it holds a secret."""


class NotesFull(ValueError):
    """Adding the note would pass ``NOTES_MAX``."""


def secret_reason(text: str) -> str | None:
    """Why ``text`` must not be stored as a note, or None. Cheap heuristics, not a guarantee: they catch
    the obvious slips (a code, a password, a token) and say so."""
    for pattern, why in _SECRET_HINTS:
        if pattern.search(text):
            return why
    return None


def clean_notes(text) -> str:
    if not isinstance(text, str):
        raise ValueError("notes is a text")
    text = text.strip()
    if len(text) > NOTES_MAX:
        raise ValueError(f"notes hold at most {NOTES_MAX} characters")
    why = secret_reason(text)
    if why:
        raise NoteRefused(f"notes must never hold passwords, codes or tokens, and {why}")
    return text


def summary(notes: str, width: int = 100) -> str:
    """The first line of the notes, cut to ``width``: what ``boxes_list`` shows."""
    first = next((line.strip(" -*\t") for line in notes.splitlines() if line.strip(" -*\t")), "")
    return first if len(first) <= width else first[: width - 1].rstrip() + "…"


# ---------------------------------------------------------------------- changes

def update(box: Box, *, notes=None, sites=None) -> dict:
    """The person's edit (panel, API, CLI): replace notes and/or sites. Validated; returns the memory."""
    data = load(box)
    if notes is not None:
        data["notes"] = clean_notes(notes)
    if sites is not None:
        data["sites"] = clean_sites(sites)
    save(box, data)
    return data


def add_note(box: Box, text: str | None = None, *, replace: bool = False, site: str | None = None) -> dict:
    """An agent's addition (``box_note``): one short line appended to the notes (dated), or the notes
    rewritten (``replace``), and/or one site added. ``ValueError`` with a message for the agent."""
    data = load(box)
    if text is not None:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("note is a short text")
        text = " ".join(text.split())
        limit = NOTES_MAX if replace else NOTE_ADD_MAX
        if len(text) > limit:
            raise ValueError(f"a note is at most {limit} characters: keep it to one line")
        why = secret_reason(text)
        if why:
            raise NoteRefused(f"notes must never hold passwords, codes or tokens, and {why}. Write what the site "
                             f"needs (\"asks for a code sent by SMS to the person\"), never the value")
        if replace:
            data["notes"] = text
        else:
            line = f"- {time.strftime('%Y-%m-%d')}: {text}"
            joined = f"{data['notes']}\n{line}" if data["notes"] else line
            if len(joined) > NOTES_MAX:
                raise NotesFull(f"the notes are full ({NOTES_MAX} characters). Rewrite them shorter with "
                                 f"replace: true, keeping what still matters")
            data["notes"] = joined
    if site is not None:
        host = host_of(site)
        if host is None:
            raise ValueError(f"{site!r} is not a domain (for example mail.google.com)")
        if host not in data["sites"]:
            if len(data["sites"]) >= SITES_MAX:
                raise ValueError(f"this box already lists {SITES_MAX} sites; the person can tidy them up in the panel")
            data["sites"].append(host)
    save(box, data)
    return data


_last_written: dict[tuple[str, str], float] = {}


def record_visit(box: Box, url: str, now: float | None = None) -> bool:
    """An agent's page in this box is at ``url``: remember the host and when. Written to disk when the
    host is new or was last written ``VISIT_WRITE_EVERY_S`` ago. True when something was written."""
    host = host_of(url) if isinstance(url, str) and url.startswith(("http://", "https://")) else None
    if host is None:
        return False
    now = now or time.time()
    key = (box.name, host)
    if now - _last_written.get(key, 0) < VISIT_WRITE_EVERY_S:
        return False
    data = load(box)
    visit = data["visits"].setdefault(host, {})
    visit["last_used"] = now
    if len(data["visits"]) > VISITS_KEPT:
        keep = sorted(data["visits"].items(), key=lambda kv: kv[1].get("last_used") or 0, reverse=True)[:VISITS_KEPT]
        data["visits"] = dict(keep)
    save(box, data)
    _last_written[key] = now
    return True


def forget_learned(box: Box) -> None:
    """The box was reset: what was learned about its sessions is gone with the cookies. The person's notes
    and sites stay (they say what the box is for)."""
    data = load(box)
    data["visits"], data["logins"] = {}, None
    save(box, data)
    for key in [k for k in _last_written if k[0] == box.name]:
        _last_written.pop(key, None)


# ---------------------------------------------------------------------- reading

def seen_sites(data: dict, limit: int = SEEN_SHOWN) -> list[dict]:
    """Hosts agents used in this box that had a sign-in at the last check, most recent first:
    ``[{"site", "last_used": "YYYY-MM-DD"}]``. A host never checked is left out until it is."""
    signed = {(x.get("site")) for x in ((data.get("logins") or {}).get("seen") or [])}
    out = []
    for host, v in sorted(data["visits"].items(), key=lambda kv: kv[1].get("last_used") or 0, reverse=True):
        if host in signed:
            last = v.get("last_used")
            out.append({"site": host, "last_used": time.strftime("%Y-%m-%d", time.localtime(last)) if last else None})
    for x in ((data.get("logins") or {}).get("seen") or []):  # signed in by the person, never opened by an agent
        if x.get("site") not in data["visits"] and x.get("site") not in {o["site"] for o in out}:
            out.append({"site": x["site"], "last_used": None})
    return out[:limit]


def owner_of(host: str, memories: dict[str, dict]) -> list[str]:
    """The boxes whose ``sites`` (or, failing that, ``seen_sites``) cover ``host``. ``memories`` is
    ``{box name: load(box)}``."""
    listed = [name for name, m in memories.items() if any(covers(s, host) for s in m["sites"])]
    if listed:
        return listed
    return [name for name, m in memories.items() if any(covers(s["site"], host) for s in seen_sites(m))]
