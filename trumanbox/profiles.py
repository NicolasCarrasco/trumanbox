"""Chrome profiles inside a box's browser data folder.

One ``--user-data-dir`` can hold several profiles (``Default``, ``Profile 1``, ...): Chrome makes a new one
when a person signs in to Google and accepts "create a profile" or adds a person. Each profile has its own
cookies, logins, bookmarks and extensions, and agents act in exactly one of them.

TrumanBox pins one profile per box (``Box.chrome_profile``) and starts the browser with
``--profile-directory=<pin>``. A box that has no pin yet gets the profile Chrome used last (``Local State``'s
``profile.last_used``) if that folder exists, else ``Default``: the browser keeps opening what it opened before.

The flag only decides how the browser starts. While it runs, the profile that new CDP targets land in is the
one of the window used last; ``runtime.keep_profile`` brings the pinned profile back to the front before an
agent opens a tab (docs/ARCHITECTURE.md, "Chrome profiles").

This module only READS ``Local State`` (the browser's list of profiles), except ``set_add_person``, which the
runtime calls while the browser is stopped.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .config import Box

DEFAULT = "Default"
# A profile folder name as Chrome makes them ("Default", "Profile 3", "Guest Profile" is not one we pin).
DIR_RE = re.compile(r"^(Default|Profile [0-9]{1,4})$")


def valid_dir(name: object) -> bool:
    return isinstance(name, str) and bool(DIR_RE.match(name))


def local_state(box: Box) -> dict:
    try:
        data = json.loads((box.profile_dir / "Local State").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _exists(box: Box, name: str) -> bool:
    return valid_dir(name) and (box.profile_dir / name).is_dir()


def guess(box: Box) -> str:
    """The profile a box without a pin gets: the one Chrome used last, if its folder exists, else Default."""
    last = (local_state(box).get("profile") or {}).get("last_used")
    return last if isinstance(last, str) and _exists(box, last) else DEFAULT


def pinned(box: Box) -> str:
    """The folder agents use in this box: its pin, or what it would be pinned to."""
    return box.chrome_profile if valid_dir(box.chrome_profile) else guess(box)


def folder(box: Box) -> Path:
    """The pinned profile's folder (cookies, Preferences, Sessions)."""
    return box.profile_dir / pinned(box)


def _entry(name: str, info: dict) -> dict:
    account = info.get("user_name") if isinstance(info.get("user_name"), str) else ""
    shown = info.get("name") if isinstance(info.get("name"), str) and info.get("name") else name
    if account and info.get("is_using_default_name"):
        shown = account  # "Person 1" says less than the account it is signed in to
    sync = bool(account) and bool(info.get("is_consented_primary_account"))
    return {"dir": name, "name": shown[:80], "account": account[:120], "sync": sync}


def listing(box: Box) -> list[dict]:
    """Every profile of the box's browser: ``{dir, name, account, sync}``, Default first.

    ``account`` is the Google account the profile is signed in to Chrome with ("" if none); ``sync`` is true
    when Chrome sync is on for it (the account consented to sync). Profiles with no folder are left out."""
    cache = (local_state(box).get("profile") or {}).get("info_cache") or {}
    out = [_entry(name, info if isinstance(info, dict) else {})
           for name, info in cache.items() if isinstance(name, str) and _exists(box, name)]
    out.sort(key=lambda p: (p["dir"] != DEFAULT, len(p["dir"]), p["dir"]))
    return out


def summary(box: Box) -> dict:
    """``chrome_profile`` of the API: the pinned folder, its name and account (for a profile Chrome has not
    listed yet, its folder name and no account)."""
    name = pinned(box)
    for p in listing(box):
        if p["dir"] == name:
            return {"dir": name, "name": p["name"], "account": p["account"], "sync": p["sync"]}
    return {"dir": name, "name": name, "account": "", "sync": False}


def short(box: Box) -> str:
    """One line for agents: which profile and account they act as."""
    p = summary(box)
    who = f" (signed in to Chrome as {p['account']}{', sync on' if p['sync'] else ''})" if p["account"] else ""
    return f"Chrome profile \"{p['name']}\"{who}"


def set_add_person(box: Box, allowed: bool, uid: int | None = None) -> None:
    """Allow or forbid adding profiles in this box's browser: ``profile.add_person_enabled`` in its
    ``Local State``, the setting the BrowserAddPersonEnabled policy controls, but for this box only (Chrome's
    policy files are shared by every box). Only while the browser is stopped: Chrome rewrites the file on exit."""
    path = box.profile_dir / "Local State"
    state = local_state(box)
    prefs = state.get("profile") if isinstance(state.get("profile"), dict) else {}
    if allowed:
        if "add_person_enabled" not in prefs:
            return
        prefs.pop("add_person_enabled")
    else:
        if prefs.get("add_person_enabled") is False:
            return
        prefs["add_person_enabled"] = False
    state["profile"] = prefs
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("Local State.trumanbox")
    tmp.write_text(json.dumps(state))
    if uid is not None:
        os.chown(tmp, uid, uid)
    tmp.replace(path)
