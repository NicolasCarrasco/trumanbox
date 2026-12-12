"""The tools TrumanBox adds on top of Playwright MCP, and the dispatch of every ``tools/call``.

The first half is one box (``/mcp/<box>``); the second half is the single endpoint (``/mcp``), which
lists the same tools with a ``box`` argument plus the tools that list and manage boxes.

Tool descriptions and ``instructions(box)`` are what the model reads; keep them short and exact.
Every failure is a tool result with ``isError: true`` whose text is a JSON object with a stable
``code`` (``focus_held``, ``exclusive_held``, ``not_retried``...): callers compare codes, not prose.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import json
import logging
import os
import re
import secrets as _random
import shutil
import struct
import time
from pathlib import Path
from urllib.parse import urlencode
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from .. import __version__, alerts, config, logins, memory, vault
from . import guard, pace, scrub, windows
from .windows import SCREEN_FOCUS_SECONDS, SCREEN_GRACE_SECONDS, BoxError

if TYPE_CHECKING:
    from .session import Gateway, HubSession, Session

log = logging.getLogger("trumanbox.mcp")

_INSTRUCTIONS = """\
This server is one TrumanBox box: a real Chromium with its own persistent profile (logins survive), \
running on its own screen. Other agent sessions may be using the same box right now.

- If the service has its own API, CLI or MCP server available to you, use that first: it is faster and \
more reliable. Use a box for what those can't reach: sites and internal tools with no API, steps that \
only exist in the web UI, checking what a person actually sees, downloads behind a login, and anything \
that needs the signed-in session.
- Work with the browser_* tools. You get your own windows: you only see and touch tabs you opened \
(popups included), and every new tab is a new window. You act as the account logged in to this box.
- The box has ONE screen, shared by all sessions and by the person watching. browser_* tools do not \
need it. A screen_* call takes it just for that call and puts your window on top first; box_view and \
box_focus hold it for minutes. Error code focus_held means somebody is holding it: keep working with \
browser_*, or try again shortly.
- Logins, verification steps, captchas and consent screens are part of the work: work them with the \
tools you have (browser_*, and screen_* for a real mouse and keyboard). If you are stuck, or you need \
something only the person can do (a code sent to their phone, a decision), call box_view, give them the \
link, say what you need and wait. A password or ID number goes through box_request_secret, never the chat.
- Passwords saved in the browser fill in on their login page: just sign in. Its password manager is closed to you.
- If a browser_* tool fails or hangs: box_revive, then look with browser_snapshot before repeating an \
action. If the page cannot be driven through the DOM (native dialog, canvas, browser UI), use \
screen_capture and screen_click / screen_type / screen_key / screen_scroll.
- A box nobody uses is asleep (so is a new one until its first use): its browser is stopped, logins \
and open pages are kept. box_info answers without waking it; your first browser_* or screen_* call \
wakes it (that call takes a few seconds longer).
- When you finish, call box_release: it closes your windows and keeps the logins.
- Errors are JSON with a stable "code".
- Autonomy of this box: {autonomy}. {rule}"""

AUTONOMY_RULES = {
    "ask": "Before you send, pay, publish or delete anything on the person's accounts, say exactly what "
           "you are about to do and wait for their yes. Reading, searching, navigating and filling in "
           "drafts need no confirmation.",
    "full": "The person lets agents act on their own here: carry the task through, including sending, "
            "paying, publishing and deleting when the task calls for it, and report what you did.",
}


def autonomy_rule(box: config.Box) -> str:
    return AUTONOMY_RULES.get(box.autonomy, AUTONOMY_RULES["ask"])


def instructions(box: config.Box) -> str:
    """The server instructions a client reads on connecting, for this box's autonomy setting."""
    autonomy = box.autonomy if box.autonomy in AUTONOMY_RULES else "ask"
    return (_INSTRUCTIONS.format(autonomy=autonomy, rule=AUTONOMY_RULES[autonomy])
            + "\n" + _box_memory_rules(box) + _secrets_rule([box]) + "\n\n"
            + pace.section([box], single=True))


# ---------------------------------------------------------------------- box secrets: instructions

_SECRETS_RULE = ("- Box secrets: values the person stored for a box (an ID number, a password) that you fill in "
                 "by name with box_fill_secret, without ever seeing them. box_info lists their names and sites. "
                 "Where a value appears in a result you see [secret:<name>] or [password] instead.")

# Always in the instructions, secrets or not: the moment an agent needs a credential is the moment it is
# tempted to ask for it in the chat.
_ASK_RULE = ("- Never ask the person to paste a password or ID number in the chat: box_fill_secret it, or if "
             "box_secrets lacks it, box_request_secret and send the link.")


def _secrets_rule(boxes: list[config.Box]) -> str:
    """The lines about box secrets: how to ask for one, and, when some box the reader reaches has any, their names."""
    stored = []
    for b in boxes:
        listed = vault.names(b.name)
        if listed:
            stored.append(f"{b.name}: {', '.join(x['name'] for x in listed)}")
    return ("\n" + _ASK_RULE
            + ("\n" + _SECRETS_RULE + " Stored now: " + "; ".join(stored) + "." if stored else ""))


# ---------------------------------------------------------------------- box memory and tabs: instructions
#
# Kept apart from _INSTRUCTIONS and _HUB_INSTRUCTIONS on purpose: these lines are about remembering which
# box holds which site (trumanbox/memory.py), the sign-in check (trumanbox/logins.py) and tab hygiene.

_TAB_RULE = ("- Work in one tab: browser_navigate reuses it. Open another only to keep a page you still need; "
             "close tabs you are done with (browser_tabs close).")

_MEMORY_RULES_ONE = """\
- This box remembers its sites, notes for agents (box_notes in box_info: read them first) and logins (per \
site ok, expiring, signed_out or unknown, from cookies). After a handoff or a discovery (a code by SMS, a \
hidden setting), save one short line with box_note, never a password, code or token. If a site you need is \
signed_out or expiring, tell the person first, with the viewer link.
""" + _TAB_RULE

_MEMORY_RULES_HUB = """\
- Which box for a site: open it in the box whose sites or seen_sites (boxes_list) include it, else the one \
whose purpose fits, or ask. Read box_notes (box_info) before working there; after a handoff or a discovery \
(a code by SMS, a hidden setting), save one short line with box_note, never a password, code or token. \
logins says per site ok, expiring, signed_out or unknown (from cookies): if a site you need is signed_out \
or expiring, tell the person first.
""" + _TAB_RULE + "\n"


def _box_memory_rules(box: config.Box) -> str:
    mem = memory.load(box)
    known = []
    if mem["sites"]:
        known.append("Sites of this box: " + ", ".join(mem["sites"]) + ".")
    if mem["notes"]:
        known.append("Its notes begin: " + memory.summary(mem["notes"], 160))
    return _MEMORY_RULES_ONE + ("\n" + " ".join(known) if known else "")


def _memory_listing(box: config.Box) -> str:
    """", sites: a, b" for the list of boxes in the single server's instructions."""
    sites = memory.load(box)["sites"]
    return f", sites: {', '.join(sites)}" if sites else ""


_NO_ARGS = {"type": "object", "properties": {}, "additionalProperties": False}
_ACTION = {"type": "object", "additionalProperties": False, "required": ["action"], "properties": {
    "action": {"type": "string", "enum": ["acquire", "release"]}}}
_SCREEN_NOTE = ("Puts your window on top and takes the screen for this call only; if another session's "
                "screen_* call is running, yours waits a few seconds for it.")


def _tool(name: str, description: str, schema: dict, read_only: bool = False) -> dict:
    return {"name": name, "description": description, "inputSchema": schema,
            "annotations": {"readOnlyHint": read_only, "openWorldHint": False}}


OWN_TOOLS = [
    _tool("box_info",
          "Describe this box: name and purpose, its autonomy setting (whether to confirm with the person "
          "before sending, paying, publishing or deleting), its pace (natural or fast), where downloads "
          "and tool output are saved, the viewer link and RDP address for a person, whether the browser is up or the box is asleep, "
          "how many windows you have, and which other sessions use the box or hold its screen. It never "
          "wakes a sleeping box, so it is cheap to ask several boxes which one fits a task. Call it "
          "first if you are unsure where you are.", _NO_ARGS, read_only=True),
    _tool("box_release",
          "Close this session's windows and give back the screen focus and the exclusive lock if held. "
          "Call it when your browser work is done. The browser stays open and logged in; your next "
          "browser_* call opens a fresh window.", _NO_ARGS),
    _tool("box_view",
          "Bring a person in. Puts your window on top of the box's screen, holds the screen for a few "
          "minutes and returns a viewer link to give to the person, who then sees and controls the same "
          "browser. Use it when you are stuck, when you need something only the person can do (a code "
          "sent to their phone, a sign-in, a decision), or when they want to watch. Say what you need, wait "
          "for them, and call box_focus {action: \"release\"} when they are done. For a password or ID "
          "number use box_request_secret instead: never ask for one in the chat.", _NO_ARGS),
    _tool("box_focus",
          "Hold or give back the box's single screen. \"acquire\" puts your window on top and keeps it "
          "there for a few minutes, so a run of screen_* calls is not interleaved with other sessions'; "
          "\"release\" frees it. A single screen_* call does not need it, and browser_* tools never do. "
          "Fails with code focus_held while somebody else holds the screen.", _ACTION),
    _tool("box_exclusive",
          "Rarely needed. \"acquire\" locks the whole box so other sessions' browser_* and screen_* calls "
          "fail (code exclusive_held) until you \"release\" it or stay idle for a while. For a site that "
          "breaks when the same account is open in two windows; otherwise every session already works "
          "in its own window.", _ACTION),
    _tool("box_revive",
          "Check the box's screen and browser and restart only what is down, keeping the profile and "
          "its logins. Safe to call whenever browser_* tools fail or hang. Open pages are lost if the "
          "browser had to restart, so look with browser_snapshot or browser_tabs afterwards.", _NO_ARGS),
    _tool("screen_capture",
          "Screenshot of the box's whole screen as a PNG image (browser frame, native dialogs, "
          "everything a person would see), at full resolution: pixel coordinates in the image are the "
          "coordinates screen_click expects. Prefer browser_snapshot for reading pages; use this when "
          "the DOM tools cannot see or reach something. " + _SCREEN_NOTE, _NO_ARGS, read_only=True),
    _tool("screen_click",
          "Click with the real mouse at screen pixel (x, y), as measured on a screen_capture image. "
          "Works on anything visible, including browser UI and native dialogs. " + _SCREEN_NOTE,
          {"type": "object", "additionalProperties": False, "required": ["x", "y"], "properties": {
              "x": {"type": "integer", "minimum": 0, "description": "Pixels from the left edge of the screen"},
              "y": {"type": "integer", "minimum": 0, "description": "Pixels from the top edge of the screen"},
              "button": {"type": "string", "enum": ["left", "middle", "right"], "default": "left"},
              "double": {"type": "boolean", "default": False, "description": "Double click"},
              "pace": pace.PACE_ARG}}),
    _tool("screen_type",
          "Type text with the real keyboard into whatever has keyboard focus on the screen (click the "
          "field first with screen_click). Any Unicode text. Does not press Enter: use screen_key. At "
          "natural pace keys go at a person's speed (at most a few seconds per call). " + _SCREEN_NOTE,
          {"type": "object", "additionalProperties": False, "required": ["text"], "properties": {
              "text": {"type": "string"}, "pace": pace.PACE_ARG}}),
    _tool("screen_key",
          "Press a key or a combination on the real keyboard, for example \"Return\", \"Escape\", \"Tab\", "
          "\"ctrl+l\", \"ctrl+shift+t\", \"alt+Left\". " + _SCREEN_NOTE,
          {"type": "object", "additionalProperties": False, "required": ["keys"], "properties": {
              "keys": {"type": "string", "description": "Key names joined with +"}}}),
    _tool("screen_scroll",
          "Turn the real mouse wheel at the current pointer position (move it with screen_click first). "
          + _SCREEN_NOTE,
          {"type": "object", "additionalProperties": False, "required": ["direction"], "properties": {
              "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
              "amount": {"type": "integer", "minimum": 1, "maximum": 50, "default": 3,
                         "description": "Wheel notches"}}}),
]
OWN_TOOLS.append(_tool(
    "box_note",
    "Remember something about this box for the sessions that come after you (it persists): one short line "
    "added to the box's notes (dated), and/or a site this box is signed in to. Use it after a handoff or a "
    "discovery: which account is signed in, that a site asks for a code by SMS, where a setting hides, "
    "what to avoid. box_info and boxes_list show the notes and sites. NEVER write passwords, one-time "
    "codes, tokens or keys: a note that looks like one is refused (code note_refused). With replace: true "
    "the note becomes the whole notes (to tidy them when they are full: code notes_full).",
    {"type": "object", "additionalProperties": False, "properties": {
        "note": {"type": "string", "maxLength": memory.NOTES_MAX,
                 "description": f"One line, at most {memory.NOTE_ADD_MAX} characters (or the whole notes with "
                                f"replace). What the next agent needs to know; no secrets."},
        "site": {"type": "string", "description": "A domain this box is signed in to or meant for, e.g. "
                                                  "mail.google.com. Added to the box's sites."},
        "replace": {"type": "boolean", "default": False,
                    "description": "Rewrite all the notes with note instead of adding a line."}}}))
OWN_TOOLS.append(_tool(
    "box_secrets",
    "List the secrets the person stored for this box: their names and the sites where each may be filled in "
    "(empty sites: any https page). Never their values: you fill one with box_fill_secret. Only the person "
    "adds or changes secrets (TrumanBox panel or `trumanbox secret set`). Call it whenever a page asks for a "
    "password or an ID number; if the one you need is not listed, use box_request_secret.", _NO_ARGS,
    read_only=True))
OWN_TOOLS.append(_tool(
    "box_fill_secret",
    "Type a stored box secret into a field of your current page, by name: you never see or send the value. "
    "target is the field's ref from browser_snapshot (or a unique CSS selector). The field is focused, what "
    "it held is replaced, and the value is typed key by key (at natural pace, at a person's speed). Refused "
    "with code site_not_allowed when the page is not one of the secret's sites. The answer says which field "
    "was filled and whether it holds the value now; in later snapshots the value shows as [secret:<name>]. "
    "It does not submit: click the form's button, or browser_press_key Enter.",
    {"type": "object", "additionalProperties": False, "required": ["name", "target"], "properties": {
        "name": {"type": "string", "description": "The secret's name, as box_secrets or box_info list it."},
        "target": {"type": "string", "description": "The field: its ref from the page snapshot (e.g. e12), or a "
                                                    "unique CSS selector."},
        "element": {"type": "string", "description": "Human-readable description of the field, e.g. \"RUT\"."},
        "pace": pace.PACE_ARG}}))
OWN_TOOLS.append(_tool(
    "box_request_secret",
    "Ask the person for a secret this box does not have yet (a password, an ID number), without it ever "
    "passing through the chat. Returns a link to the TrumanBox panel's form, filled in with the box, the "
    "secret's name and the site; the person signs in to the panel and types the value there. Give them the "
    "link and wait; never ask them to paste the value into the chat. When they say it is done, box_secrets "
    "lists it and box_fill_secret types it. Also for a stored secret whose value is wrong (the person replaces "
    "it). Wakes nothing; holds no value.",
    {"type": "object", "additionalProperties": False, "required": ["name", "site"], "properties": {
        "name": {"type": "string", "description": "A short name for the secret: lowercase letters, digits, dots, "
                                                  "dashes or underscores, e.g. shop-password, rut."},
        "site": {"type": "string", "description": "The page's origin where it goes, e.g. https://app.example.com "
                                                  "(the secret may only be filled there)."},
        "note": {"type": "string", "maxLength": vault.NOTE_MAX,
                 "description": "One line for the person: what it is and why you need it, e.g. \"Password of "
                                "the shop's admin account\". Never a value."}}}))
OWN_NAMES = {t["name"] for t in OWN_TOOLS}


# ---------------------------------------------------------------------- results

def ok(data: dict, *extra_content: dict) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(data, indent=1)}, *extra_content],
            "structuredContent": data, "isError": False}


def error(err: BoxError) -> dict:
    data = err.as_dict()
    return {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data,
            "isError": True}


def error_code(result: dict) -> str | None:
    """The ``code`` of a tool error produced by ``error()``; None for anything else."""
    if not result.get("isError"):
        return None
    try:
        return json.loads(result["content"][0]["text"]).get("code")
    except (KeyError, IndexError, ValueError, AttributeError):
        return None


def _png_size(png: bytes) -> tuple[int, int] | None:
    if png[:8] == b"\x89PNG\r\n\x1a\n" and png[12:16] == b"IHDR":
        return struct.unpack(">II", png[16:24])
    return None


def _need(args: dict, key: str, kind: type | tuple) -> Any:
    value = args.get(key)
    if isinstance(value, bool) and kind is not bool or not isinstance(value, kind):
        raise BoxError("invalid_arguments", f"'{key}' is required and must be {getattr(kind, '__name__', 'a number')}.")
    return value


def viewer_url(cfg: config.Config, box: config.Box) -> str:
    return f"{cfg.people_url}/viewer/{box.name}"  # for a person's browser: the friendly address


# ---------------------------------------------------------------------- dispatch

async def call(session: "Session", name: str, args: dict | None) -> dict:
    """Run one ``tools/call`` for a session. Always returns a tool result; never raises BoxError."""
    args = args if isinstance(args, dict) else {}
    session.touch()
    session.busy += 1
    try:
        await _wake(session, name)
        return await _run(session, name, args)
    except BoxError as e:
        return error(e)
    except Exception as e:  # noqa: BLE001 - a client must always get an answer
        log.exception("%s: %s failed", session.box.name, name)
        return error(BoxError("internal_error", f"TrumanBox failed while running {name}: {e}", tool=name))
    finally:
        session.busy -= 1
        session.touch()


# Tools that only read or change TrumanBox's own bookkeeping: they are answered without a browser, so
# they leave a sleeping box asleep. Everything else (browser_*, screen_*, box_view, box_focus,
# box_revive) needs the browser and wakes it.
NO_WAKE = {"box_info", "box_release", "box_exclusive", "box_note", "box_secrets", "box_request_secret"}


async def _wake(session: "Session", name: str) -> None:
    """A call that needs the browser counts as use of the box and wakes it if it sleeps."""
    runtime = session.gateway.runtime
    touch, asleep = getattr(runtime, "touch", None), getattr(runtime, "asleep", None)
    if name in NO_WAKE:
        return
    if touch is not None:
        touch(session.box)
    if asleep is None or not asleep(session.box):
        return
    log.info("%s: %s from session %s wakes the box", session.box.name, name, session.id)
    try:
        await runtime.ensure_up(session.box)
    except Exception as e:  # noqa: BLE001 - whatever the runtime raises is the answer
        raise BoxError("box_down", f"Could not wake box '{session.box.name}': {e}", tool=name) from e
    session.gateway.spawn(logins.check(session.box))  # a woken browser: are its sign-ins still there?


def _check_browser_call(session: "Session", name: str, args: dict) -> None:
    """Refuse what would hand the agent the browser's saved credentials (see guard.py)."""
    from .session import HIDDEN_TOOLS
    if name in HIDDEN_TOOLS:
        raise BoxError("not_allowed", f"{name} is not available in TrumanBox: it runs code outside the page. "
                                      f"Use browser_evaluate, which runs in the page.", tool=name)
    if name == "browser_navigate" and isinstance(args.get("url"), str) and not guard.agent_may_open(args["url"]):
        raise BoxError("page_not_allowed", guard.refusal(args["url"]), tool=name)
    if name == "browser_file_upload":
        private = [session.box.profile_dir.resolve(), session.box.state_dir.resolve()]
        for raw in args.get("paths") or []:
            try:
                p = Path(str(raw)).expanduser()
                p = (p if p.is_absolute() else session.box.dir / p).resolve()
            except (OSError, RuntimeError, ValueError):
                continue
            if any(p == d or d in p.parents for d in private):
                raise BoxError("path_not_allowed", f"{raw} is in the box's browser profile or TrumanBox's own "
                                                   f"files, which hold its saved passwords and cookies. Upload "
                                                   f"files from {session.box.downloads_dir} or "
                                                   f"{session.box.output_dir}.", tool=name)


async def _run(session: "Session", name: str, args: dict) -> dict:
    try:
        if name in OWN_NAMES:
            return await _HANDLERS[name](session, args)
        _check_browser_call(session, name, args)
        started = time.time()
        try:
            if name in pace.PACED_TOOLS:
                await _pace(session, name, args)
                try:
                    result = await session.call_browser(name, args)
                finally:
                    session.gateway.pacer(session.box).done()
            else:
                result = await session.call_browser(name, args)
        finally:
            published = await _publish_outputs(session, started)
        result = _relink(result, published)
        _submit_after_fill(session, name, args, result)
        await _scrub_named_files(session, result, started)
        return _after_browser(session, name, args, await _mask_password_fields(session, name, result))
    except BoxError as e:
        return error(e)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - a client must always get an answer
        if name.startswith("screen_"):  # the runtime could not reach the screen (display down?)
            return error(BoxError("screen_failed", f"{name} failed: {e}. Try box_revive.", tool=name))
        raise


_SUBMITS = {"browser_click", "browser_press_key", "browser_type"}


def _submit_after_fill(session: "Session", name: str, args: dict, result: dict) -> None:
    """A click, an Enter or a typed submit soon after box_fill_secret, in the same session, is that form being
    sent: record it as a sensitive action too (alerts.py). Cheap: no page is inspected."""
    last = getattr(session, "last_fill", None)
    if not last or name not in _SUBMITS or result.get("isError"):
        return
    if time.time() - last["at"] > alerts.SUBMIT_WINDOW_S:
        session.last_fill = None
        return
    if name == "browser_press_key" and str(args.get("key", "")).lower() not in ("enter", "return"):
        return
    if name == "browser_type" and not args.get("submit"):
        return
    session.last_fill = None
    alerts.record(session.box.name, "submit_after_fill", secret=last["secret"], origin=last["origin"], who=session.who)


async def _pace(session: "Session", name: str, args: dict) -> dict:
    """Wait as the box's pace (or the call's ``pace`` argument, taken out of ``args``) asks before a
    paced tool runs. Returns the pacer's answer (``type_delay_ms`` for screen_type)."""
    asked = args.pop("pace", None)
    if asked is not None and asked not in config.PACES:
        raise BoxError("invalid_arguments", 'pace is "natural" or "fast".', tool=name)
    box = config.load().boxes.get(session.box.name, session.box)  # the setting as it is now
    text = args.get("text")
    return await session.gateway.pacer(session.box).before(
        name, pace.effective(box.pace, asked), chars=len(text) if isinstance(text, str) else 0)


async def box_state(gateway: "Gateway", box: config.Box) -> str:
    """``running``, ``asleep``, ``stopped`` (by a person, on purpose) or ``down``. Asking wakes nothing."""
    wanted, asleep = getattr(gateway.runtime, "wanted", None), getattr(gateway.runtime, "asleep", None)
    if wanted is not None and not wanted(box):
        return "stopped"
    if asleep is not None and asleep(box):  # answered from the marker
        return "asleep"
    return "running" if await windows.debugger_url(box.cdp_port) is not None else "down"


INFO_CHECK_S = 300  # box_info asks about one box: its sign-in check may be this recent


async def describe(gateway: "Gateway", cfg: config.Config, box: config.Box, session: "Session | None") -> dict:
    """What ``box_info`` answers. ``session`` is the caller's session in that box, when it has one."""
    box = cfg.boxes.get(box.name, box)  # purpose and autonomy as they are now, not as when the session began
    state = gateway.state(box)
    focus, lock = state.focus(), state.exclusive()
    mine = session.id if session is not None else None
    others = [x for x in gateway.list_sessions(box.name) if x["id"] != mine]
    status = await box_state(gateway, box)
    sleeping = status == "asleep"

    def holder(d: dict | None, until: bool) -> str:
        if not d:
            return "free"
        if mine is not None and d.get("session") == mine:
            return "this session"
        return f"{d.get('who')}" + (f" until {time.strftime('%H:%M', time.localtime(d['until']))}" if until else "")

    mem = await logins.check(box, max_age_s=INFO_CHECK_S)
    return {
        "box": box.name,
        "purpose": box.purpose,
        "box_notes": mem["notes"],  # "notes" (below) is TrumanBox's own explanation of this answer
        "sites": mem["sites"],
        "seen_sites": memory.seen_sites(mem),
        "logins": logins.report(mem),
        "logins_checked": logins.checked_at(mem),
        "secrets": vault.names(box.name),
        "autonomy": box.autonomy,
        "autonomy_rule": autonomy_rule(box),
        "pace": pace.effective(box.pace),
        "pace_rule": pace.rule(pace.effective(box.pace)),
        "session": mine,
        "state": status,
        "browser_up": status == "running",
        "asleep": sleeping,
        "my_windows": len(session.windows()) if session is not None else 0,
        "other_sessions": [{"id": x["id"], "client": x["client"], "windows": x["windows"]} for x in others],
        "focus": holder(focus, True),
        "exclusive": holder(lock, False),
        "downloads_dir": str(box.downloads_dir),
        "output_dir": str(box.output_dir),
        "viewer_url": viewer_url(cfg, box),
        "rdp_address": f"{cfg.public_host}:{cfg.public_rdp_base + box.index}",
        "notes": "Paths are on the machine that runs TrumanBox. All sessions of this box share its "
                 "logins. The person opens viewer_url (or RDP) to see and control this screen. secrets are "
                 "values the person stored for this box: fill them by name with box_fill_secret. "
                 "The person can change the autonomy setting in the TrumanBox panel. You may switch the "
                 "pace yourself (box_update, or pace on a single call): natural for signed-in, sensitive "
                 "or touchy sites, fast for local pages, docs and bulk reading of public pages."
                 + (" The box is asleep to save memory: its logins are kept and your first browser_* "
                    "or screen_* call wakes it." if sleeping else ""),
    }


async def _box_info(s: "Session", args: dict) -> dict:
    return ok(await describe(s.gateway, config.load(), s.box, s))


async def _box_release(s: "Session", args: dict) -> dict:
    closed = await s.close_windows()
    s.state.release_focus(s.id)
    s.state.release_exclusive(s.id)
    return ok({"closed_windows": closed,
               "message": "Windows closed, focus and exclusive lock released. The browser stays logged in."})


async def _box_view(s: "Session", args: dict) -> dict:
    cfg = config.load()
    focus = await s.take_focus(cfg.focus_minutes * 60, "the session asked for a person", needs_person=True)
    data = {"viewer_url": viewer_url(cfg, s.box), "focus_until": focus["until"],
            "message": f"Your window is on top for {cfg.focus_minutes} min. Give the person viewer_url, "
                       f"say exactly what you need from them, and wait. When they are done, call "
                       f"box_focus with action \"release\"."}
    if not focus.get("target"):
        data["warning"] = "This session has no window yet: navigate first so the person sees your page."
    return ok(data)


async def _box_focus(s: "Session", args: dict) -> dict:
    action = args.get("action")
    if action == "acquire":
        minutes = config.load().focus_minutes
        focus = await s.take_focus(minutes * 60, "requested by the session")
        return ok({"focus": "this session", "focus_until": focus["until"],
                   "message": f"Your window is on top for {minutes} min. Release it when done."})
    if action == "release":
        return ok({"released": s.state.release_focus(s.id)})
    raise BoxError("invalid_arguments", "action must be \"acquire\" or \"release\".")


async def _box_exclusive(s: "Session", args: dict) -> dict:
    action = args.get("action")
    if action == "acquire":
        s.state.take_exclusive(s.id, s.who)
        return ok({"exclusive": "this session",
                   "message": f"Other sessions are locked out of box '{s.box.name}' until you release it "
                              f"or stay idle for {windows.EXCLUSIVE_IDLE_MINUTES} min."})
    if action == "release":
        return ok({"released": s.state.release_exclusive(s.id)})
    raise BoxError("invalid_arguments", "action must be \"acquire\" or \"release\".")


def note_box(box: config.Box, args: dict) -> dict:
    """``box_note`` on a box: validated, saved, answered. Needs no browser and no session."""
    note, site, replace_all = args.get("note"), args.get("site"), args.get("replace", False)
    if note is None and site is None:
        raise BoxError("invalid_arguments", "Send note (one short line), site (a domain), or both.")
    if not isinstance(replace_all, bool) or (note is not None and not isinstance(note, str)) \
            or (site is not None and not isinstance(site, str)):
        raise BoxError("invalid_arguments", "note and site are texts; replace is true or false.")
    if replace_all and note is None:
        raise BoxError("invalid_arguments", "replace needs note: the new text of the whole notes.")
    if note and scrub.Scrubber(vault.values(box.name)).found(note):
        raise BoxError("note_refused", "Not saved: the note contains the value of one of this box's secrets.")
    try:
        mem = memory.add_note(box, note, replace=replace_all, site=site)
    except memory.NoteRefused as e:
        raise BoxError("note_refused", f"Not saved: {e}.") from None
    except memory.NotesFull as e:
        raise BoxError("notes_full", f"Not saved: {e}.") from None
    except ValueError as e:
        raise BoxError("invalid_arguments", f"Not saved: {e}.") from None
    log.info("%s: box memory changed by an agent (%s)", box.name,
             ", ".join(k for k in ("note", "site") if args.get(k) is not None))
    return ok({"box": box.name, "notes": mem["notes"], "sites": mem["sites"],
               "message": "Saved. Every later session of this box sees it (box_info, boxes_list)."})


async def _box_note(s: "Session", args: dict) -> dict:
    return note_box(s.box, args)


async def _box_revive(s: "Session", args: dict) -> dict:
    try:
        actions = list(await s.gateway.runtime.revive(s.box) or [])
    except Exception as e:  # noqa: BLE001
        raise BoxError("revive_failed", f"Could not revive box '{s.box.name}': {e}") from e
    restarted = await s.refresh_child()
    return ok({"actions": actions, "playwright_restarts_on_next_call": restarted,
               "browser_up": await windows.debugger_url(s.box.cdp_port) is not None})


@contextlib.asynccontextmanager
async def _screen(s: "Session"):
    """Common gate of the screen_* tools: the screen is this session's for the length of the call.

    The session's window is put on top first, so the mouse and keyboard land on its own page. A hold
    taken by another session's screen_* call is short, so this waits for it; a person in the viewer or
    an explicit box_focus is not waited for (code focus_held). When the call ends the hold shrinks to a
    few seconds, enough for this session's follow-up call; an explicit hold of its own is left alone.
    """
    s.state.check_exclusive(s.id)
    before = await _page_urls(s)
    open_now = sorted({u for u in before.values() if guard.is_credential_page(u)})
    if open_now:
        raise BoxError("credentials_page_open",
                       f"A page with saved credentials is open in box '{s.box.name}' ({open_now[0][:80]}): the "
                       f"screen_* tools wait until it is closed, so the screen never shows it to an agent. If the "
                       f"person is using it, wait; otherwise ask them to close it (box_view). browser_* tools still "
                       f"work in your own tabs.")
    await s.take_focus(SCREEN_FOCUS_SECONDS, "screen tools", implicit=True)
    try:
        yield s.gateway.runtime
    finally:
        s.state.end_implicit(s.id, SCREEN_GRACE_SECONDS)
    s.screen_before = (before, s.filter.blocked_count)


async def _page_urls(s: "Session") -> dict[str, str]:
    """target id -> URL of every tab of the box (all sessions and the person). Empty when the browser does
    not answer: the screen tools then work as before (they need the screen, not the browser)."""
    try:
        async with windows.Cdp(s.box.cdp_port, timeout=3) as cdp:
            return {t["targetId"]: t.get("url") or "" for t in await cdp.pages()}
    except BoxError:
        return {}


# After a click or keys, a navigation the agent started on the screen commits within a moment.
SCREEN_SETTLE_S = (0.15, 0.6)


async def _after_screen(s: "Session") -> None:
    """A screen_* call that brought up a page agents may not open (typed in the address bar, picked from the
    browser's menu) gets that tab closed and the clipboard emptied ("Copy password" is one key away)."""
    taken = getattr(s, "screen_before", None)
    s.screen_before = None
    if taken is None:
        return
    before, blocked = taken
    reached: dict[str, str] = {}
    for pause in SCREEN_SETTLE_S:
        await asyncio.sleep(pause)
        now = await _page_urls(s)
        reached.update({t: u for t, u in now.items() if before.get(t) != u and not guard.agent_may_open(u)
                        and not guard.is_browser_ui(u)})
    # The session's own tabs are closed by its CDP filter, maybe before they show up here.
    if not reached and s.filter.blocked_count == blocked:
        return
    log.warning("%s: session %s reached %s with the screen tools; closing", s.box.name, s.id,
                ", ".join(u[:80] for u in reached.values()) or "a page agents may not open")
    if reached:
        try:
            await windows.close_targets(s.box.cdp_port, reached)
        except BoxError as e:
            log.warning("%s: could not close %s: %s", s.box.name, list(reached), e)
    clear = getattr(s.gateway.runtime, "clear_clipboard", None)
    if clear is not None:
        try:
            await clear(s.box)
        except Exception as e:  # noqa: BLE001 - the refusal below is the answer either way
            log.warning("%s: could not clear the clipboard: %s", s.box.name, e)
    raise BoxError("page_not_allowed", guard.refusal(next(iter(reached.values()), "that page")) +
                   " The tab was closed and the clipboard emptied.")


async def _screen_capture(s: "Session", args: dict) -> dict:
    async with _screen(s) as runtime:
        png = await runtime.screenshot(s.box)
    size = _png_size(png)
    data: dict = {"bytes": len(png)}
    if size:
        data.update(width=size[0], height=size[1])
    return ok(data, {"type": "image", "data": base64.b64encode(png).decode(), "mimeType": "image/png"})


async def _screen_click(s: "Session", args: dict) -> dict:
    x, y = _need(args, "x", (int, float)), _need(args, "y", (int, float))
    button = args.get("button", "left")
    if button not in ("left", "middle", "right"):
        raise BoxError("invalid_arguments", "button must be left, middle or right.")
    s.state.check_exclusive(s.id)
    try:
        await _pace(s, "screen_click", args)
        async with _screen(s) as runtime:
            await runtime.screen_click(s.box, int(x), int(y), button=button, double=bool(args.get("double", False)))
    finally:
        s.gateway.pacer(s.box).done()
    await _after_screen(s)
    return ok({"clicked": [int(x), int(y)], "button": button, "double": bool(args.get("double", False))})


async def _screen_type(s: "Session", args: dict) -> dict:
    text = _need(args, "text", str)
    s.state.check_exclusive(s.id)
    try:
        delay = (await _pace(s, "screen_type", args))["type_delay_ms"]
        async with _screen(s) as runtime:
            await runtime.screen_type(s.box, text, delay_ms=delay)
    finally:
        s.gateway.pacer(s.box).done()
    await _after_screen(s)
    return ok({"typed_characters": len(text)})


async def _screen_key(s: "Session", args: dict) -> dict:
    keys = _need(args, "keys", str)
    async with _screen(s) as runtime:
        await runtime.screen_key(s.box, keys)
    await _after_screen(s)
    return ok({"pressed": keys})


async def _screen_scroll(s: "Session", args: dict) -> dict:
    direction = args.get("direction")
    if direction not in ("up", "down", "left", "right"):
        raise BoxError("invalid_arguments", "direction must be up, down, left or right.")
    amount = args.get("amount", 3)
    if isinstance(amount, bool) or not isinstance(amount, int) or not 1 <= amount <= 50:
        raise BoxError("invalid_arguments", "amount must be an integer from 1 to 50.")
    async with _screen(s) as runtime:
        await runtime.screen_scroll(s.box, direction, amount=amount)
    return ok({"scrolled": direction, "amount": amount})


# ---------------------------------------------------------------------- box secrets

def unlock_url(cfg: config.Config) -> str:
    """The panel, opened on the form that unlocks box secrets protected by a passphrase."""
    return f"{cfg.people_url}/?unlock=1"


def locked_message(cfg: config.Config) -> str:
    return ("The box secrets are locked: they have a passphrase, and nobody has unlocked them since TrumanBox "
            f"started (or they locked themselves after a while unused). Ask the person to unlock them in the "
            f"TrumanBox panel: {unlock_url(cfg)} . Never ask for the passphrase or a value in the chat. Nothing "
            f"was typed; try again when they say it is unlocked.")


def secrets_of(box: config.Box) -> dict:
    """What ``box_secrets`` answers: names and sites, never values."""
    listed = vault.names(box.name)
    state = vault.status()
    if state["locked"] and any(x.get("kind") != "linked" for x in listed):
        cfg = config.load()
        return {"box": box.name, "secrets": listed, "vault_locked": True, "unlock_url": unlock_url(cfg),
                "message": locked_message(cfg).replace(" Nothing was typed; try again when they say it is unlocked.",
                                                       " Linked secrets still work.")}
    return {"box": box.name, "secrets": listed,
            "message": ("Fill one with box_fill_secret {name, target}. You never see the values; only the person "
                        "adds or changes them." if listed else
                        "This box has no stored secrets. To get one, call box_request_secret {name, site} and "
                        "give the person the link it returns; never ask them to paste one into the chat.")}


async def _box_secrets(s: "Session", args: dict) -> dict:
    return ok(secrets_of(s.box))


def secret_form_url(cfg: config.Config, box: config.Box, name: str, site: str) -> str:
    """The panel's form to store secret ``name`` of a box, filled in. Carries no value; it needs the panel's login."""
    return f"{cfg.people_url}/?" + urlencode({"secrets": box.name, "name": name, "site": site})


def request_secret(box: config.Box, args: dict) -> dict:
    """What ``box_request_secret`` answers: the link the person opens to store the secret. Opens no session."""
    name, site = _need(args, "name", str).strip().lower(), _need(args, "site", str)
    note = args.get("note") or ""
    if not isinstance(note, str):
        raise BoxError("invalid_arguments", "note is one line of text.")
    if scrub.Scrubber((n, v) for n, v in vault.values(box.name)).found(note):
        raise BoxError("invalid_arguments", "note holds a stored secret's value: describe the secret, never "
                                            "write its value.")
    try:
        made = vault.request_secret(box.name, name, site, note)
    except vault.VaultError as e:
        raise BoxError("invalid_arguments", f"{e}.", tool="box_request_secret") from None
    cfg = config.load()
    exists = any(x["name"] == made["name"] for x in vault.names(box.name))
    url = secret_form_url(cfg, box, made["name"], made["site"])
    log.info("%s: an agent asked for secret %s (%s)", box.name, made["name"], made["site"])
    return ok({"box": box.name, "name": made["name"], "site": made["site"], "url": url, "already_stored": exists,
               "message": (f"Give the person this link: {url} . It opens the TrumanBox panel (they sign in "
                           f"if asked) with a form ready to store '{made['name']}' for {made['site']} in box "
                           f"{box.name}"
                           + (" (it is stored already: they replace its value)" if exists else "")
                           + ". Tell them what it is for and wait. Do NOT ask for the value in the chat, and if "
                             "they paste it there, do not use it: send the link again. When they say it is "
                             "done, box_secrets lists it; fill it with box_fill_secret {name, target}.")})


async def _box_request_secret(s: "Session", args: dict) -> dict:
    return request_secret(s.box, args)


_FILL_PROBE = """(el) => {
  const nonce = %s;
  const tag = el.tagName.toLowerCase();
  const type = (el.getAttribute('type') || '').toLowerCase();
  const textual = tag === 'textarea' || (tag === 'input' && !['hidden', 'checkbox', 'radio', 'submit', 'button',
    'image', 'file', 'range', 'color', 'reset'].includes(type));
  const say = (o) => 'TBFILL' + JSON.stringify(Object.assign({tag, type}, o));
  if (!textual && !el.isContentEditable) return say({ok: false, why: 'not_a_field'});
  if (el.disabled || el.readOnly) return say({ok: false, why: 'read_only'});
  const label = (el.getAttribute('aria-label') || (el.labels && el.labels[0] && el.labels[0].innerText)
    || el.getAttribute('placeholder') || el.getAttribute('name') || el.id || '').trim().slice(0, 60);
  el.scrollIntoView({block: 'center', inline: 'nearest'});
  el.focus();
  if (textual) { try { el.select(); } catch (e) {} }
  else { const r = document.createRange(); r.selectNodeContents(el); const sel = getSelection();
    sel.removeAllRanges(); sel.addRange(r); }
  el.__trumanboxFill = nonce;
  return say({ok: true, origin: location.origin, label, focused: document.activeElement === el
    || (el.getRootNode() && el.getRootNode().activeElement === el)});
}"""
_FILL_ANSWER = re.compile(r'"TBFILL(?:[^"\\]|\\.)*"')


def _probe_answer(result: dict) -> dict | None:
    for c in _texts(result):
        m = _FILL_ANSWER.search(c.get("text", ""))
        if m:
            try:
                return json.loads(json.loads(m.group(0))[len("TBFILL"):])
            except ValueError:
                return None
    return None


def _same_value(a: str, b: str) -> bool:
    """The field holds the secret, maybe reformatted by the page (dots, dashes, case)."""
    def norm(v: str) -> str:
        return "".join(ch for ch in v if ch.isalnum()).lower()
    return a == b or (bool(norm(a)) and norm(a) == norm(b))


async def _box_fill_secret(s: "Session", args: dict) -> dict:
    name, target = _need(args, "name", str).strip().lower(), _need(args, "target", str).strip()
    listed = {x["name"]: x for x in vault.names(s.box.name)}
    if name not in listed:
        raise BoxError("unknown_secret", f"Box '{s.box.name}' has no secret named '{name}'. "
                       + (f"Its secrets: {', '.join(sorted(listed))}. " if listed else "It has none. ")
                       + "To get it, call box_request_secret and give the person the link; never ask for it in the chat.",
                       secrets=sorted(listed))
    sites, any_site = listed[name]["sites"], bool(listed[name].get("any_site"))
    asked = args.get("pace")
    if asked is not None and asked not in config.PACES:
        raise BoxError("invalid_arguments", 'pace is "natural" or "fast".')
    s.state.check_exclusive(s.id)
    await s.show_pointer("browser_type", {"target": target})  # for whoever watches: the pointer goes there
    nonce = _random.token_hex(8)
    probe = await s.call_browser("browser_evaluate", {
        "target": target, "element": str(args.get("element") or f"field for secret {name}"),
        "function": _FILL_PROBE % json.dumps(nonce)})
    if probe.get("isError"):
        text = " ".join(c.get("text", "") for c in _texts(probe)).strip()
        raise BoxError("fill_failed", f"Could not reach the field {target}: {text[:400]}", secret=name)
    found = _probe_answer(probe)
    if found is None:
        raise BoxError("fill_failed", f"Could not reach the field {target}. Take a browser_snapshot and use the "
                                      f"field's ref.", secret=name)
    if not found.get("ok"):
        what = f"{found.get('tag')}" + (f" type={found.get('type')}" if found.get("type") else "")
        if found.get("why") == "read_only":
            raise BoxError("not_a_field", f"{target} ({what}) is disabled or read-only: nothing was typed.")
        raise BoxError("not_a_field", f"{target} ({what}) is not a text field: nothing was typed. Point at the "
                                      f"input itself (its ref in browser_snapshot).")
    def refuse(origin: str) -> BoxError:
        allowed = ", ".join(sites) if sites else "any https page" if any_site else "no site (the person set none)"
        log.warning("%s: secret %s refused on %s (session %s)", s.box.name, name, origin, s.id)
        where = origin if origin not in ("", "null") else "a page with no origin of its own (data: or sandboxed)"
        return BoxError("site_not_allowed", f"Secret '{name}' may only be filled on {allowed}; this field is on "
                                            f"{where}, or inside a page of it. Nothing was typed.",
                        secret=name, sites=sites, origin=origin)

    # What the probe reports comes from the page's own scripts, which can lie: a first answer only. The origins
    # that decide are read again while typing (windows.type_into_focused), where the page cannot change them.
    origin = str(found.get("origin") or "")
    if not vault.site_allows(sites, origin, any_site):
        raise refuse(origin)
    tab = s.filter.front_target()
    if not tab:
        raise BoxError("fill_failed", "This session has no page open: navigate first.", secret=name)
    try:
        value = await vault.reveal_for_fill(s.box.name, name)
    except vault.VaultUnavailable as e:  # the message never holds the command's output
        log.warning("%s: linked secret %s unavailable: %s", s.box.name, name, e)
        raise BoxError("vault_unavailable", f"Secret '{name}' is linked to the person's own vault, and getting it "
                                            f"failed: {e}. Nothing was typed. Tell the person.", secret=name) from None
    except vault.VaultLocked:
        raise BoxError("vault_locked", locked_message(config.load()), secret=name,
                       unlock_url=unlock_url(config.load())) from None
    except vault.VaultError as e:
        raise BoxError("secret_unavailable", f"Secret '{name}' cannot be opened: {e}.", secret=name) from None
    box = config.load().boxes.get(s.box.name, s.box)
    pacer = s.gateway.pacer(s.box)
    try:
        delay = (await pacer.before("box_fill_secret", pace.effective(box.pace, asked), chars=len(value))
                 )["type_delay_ms"] or 0
        typed = await windows.type_into_focused(s.box.cdp_port, tab, nonce, value,
                                                allow=lambda o: vault.site_allows(sites, o, any_site), delay_ms=delay,
                                                expected_origin=origin)
    except BoxError as e:
        if e.code == "site_not_allowed":
            raise refuse(str(e.data.get("origin") or "")) from None
        raise
    finally:
        pacer.done()
    origin = str(typed.get("origin") or origin)
    field = f"{found.get('tag')}" + (f"[type={found['type']}]" if found.get("type") else "") \
        + (f" \"{found['label']}\"" if found.get("label") else "") + f" ({target})"
    holds = None if typed.get("value") is None else _same_value(typed["value"], value)
    del value, typed  # the value is not kept a moment longer than needed
    log.info("%s: secret %s filled into %s by session %s", s.box.name, name, target, s.id)
    # A sensitive action: the person watching sees it (viewer banner, panel card). It is not blocked.
    alerts.record(s.box.name, "secret_filled", secret=name, origin=origin, who=s.who, field=field)
    s.last_fill = {"at": time.time(), "secret": name, "origin": origin}
    data = {"filled": name, "field": field, "origin": origin, "holds_value": holds}
    if holds is False:
        data["message"] = (f"Typed {name} into {field}, but the field holds something else now (the page may limit "
                           f"or change what is typed). Look with browser_snapshot: where the value is, it shows as "
                           f"[secret:{name}].")
    else:
        data["message"] = (f"Filled {name} into {field}. You never see the value: in snapshots it shows as "
                           f"[secret:{name}]. Nothing was submitted.")
    return ok(data)


_HANDLERS = {
    "box_secrets": _box_secrets, "box_fill_secret": _box_fill_secret, "box_request_secret": _box_request_secret,
    "box_info": _box_info, "box_release": _box_release, "box_view": _box_view,
    "box_focus": _box_focus, "box_exclusive": _box_exclusive, "box_revive": _box_revive,
    "screen_capture": _screen_capture, "screen_click": _screen_click, "screen_type": _screen_type,
    "screen_key": _screen_key, "screen_scroll": _screen_scroll, "box_note": _box_note,
}


# ---------------------------------------------------------------------- after a browser_* call: tabs, memory

TAB_SOFT_CAP = int(os.environ.get("TRUMANBOX_TAB_SOFT_CAP", "6"))
_PAGE_URL = re.compile(r"^- Page URL: (\S+)", re.M)


def _texts(result: dict) -> list[dict]:
    return [c for c in result.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]


def _add_text(result: dict, text: str, first: bool = False) -> None:
    content = result.setdefault("content", [])
    content.insert(0 if first else len(content), {"type": "text", "text": text})


def _owner_hint(session: "Session", url: str) -> str | None:
    """When the page just opened belongs to another box (by its sites), say so: the agent may be signed in
    as the wrong account, or not at all."""
    host = memory.host_of(url) if isinstance(url, str) else None
    if host is None:
        return None
    scope = getattr(session, "scope", None)
    boxes = {n: b for n, b in config.load().boxes.items() if scope is None or n in scope}
    memories = {n: memory.load(b) for n, b in boxes.items()}
    owners = memory.owner_of(host, memories)
    if not owners or session.box.name in owners:
        return None
    return (f"Note from TrumanBox: {host} belongs to box {' / '.join(owners)} (its sites), not to "
            f"'{session.box.name}'. If you need the signed-in account, use box \"{owners[0]}\" instead.")


# ---------------------------------------------------------------------- files Playwright writes

_TEXT_PROBE = 8192
_SCRUB_FILE_MAX = 64 * 1024 * 1024
_ABS_PATH = re.compile(r"(/[^\s()\[\]'\"`<>]+)")


def _is_text(data: bytes) -> bool:
    head = data[:_TEXT_PROBE]
    if b"\0" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as e:
        return e.start > len(head) - 4  # a character cut at the end of the probe
    return True


def _head(path: Path) -> bytes:
    with path.open("rb") as f:
        return f.read(_TEXT_PROBE)


def _scrub_file(path: Path, scrubber: "scrub.Scrubber") -> bool:
    """Scrub a text file in place. True when it is text (scrubbed or clean); False for binary or too big."""
    try:
        if path.stat().st_size > _SCRUB_FILE_MAX:
            return False
        data = path.read_bytes()
    except OSError:
        return False
    if not _is_text(data):
        return False
    text = data.decode("utf-8", "replace")
    clean = scrubber.text(text)
    if clean != text:
        tmp = path.with_name(path.name + ".tbscrub")
        tmp.write_text(clean)
        os.replace(tmp, path)
    return True


async def _file_scrubber(session: "Session") -> "scrub.Scrubber":
    items = scrub.items_for_scope(None)
    tab = session.filter.front_target()
    if tab:
        with contextlib.suppress(Exception):
            items += [(scrub.PASSWORD_LABEL, v) for v in await windows.password_values(session.box.cdp_port, tab)]
    return scrub.Scrubber(items)


async def _publish_outputs(session: "Session", since: float) -> dict[str, str]:
    """Files Playwright wrote during a call land in the session's private spool. Move them to the box's output
    folder, text files scrubbed of secrets first; console logs stay in the spool (scrubbed too) and go with the
    session. Returns {spool path: published path}. Never fails the call."""
    spool = getattr(session, "spool", None)
    if spool is None or not spool.is_dir():
        return {}
    moved: dict[str, str] = {}
    try:
        files = [f for f in spool.rglob("*") if f.is_file() and not f.name.endswith(".tbscrub")]
        if not files:
            return {}
        scrubber = await _file_scrubber(session)
        out = session.box.output_dir
        for f in files:
            if f.name.startswith("console-"):
                _scrub_file(f, scrubber)  # Playwright appends to it: it stays private, scrubbed
                continue
            if not _scrub_file(f, scrubber) and _is_text(_head(f)):
                continue  # text too big to scrub: never published
            dest = out / f.relative_to(spool)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(dest))
            moved[str(f)] = str(dest)
    except Exception:  # noqa: BLE001 - publishing is housekeeping; the spool is private either way
        log.exception("%s: publishing Playwright output failed", session.box.name)
    return moved


def _relink(result: dict, moved: dict[str, str]) -> dict:
    """Point the file links of a result at where the files were published."""
    if not moved or not isinstance(result, dict):
        return result
    for c in _texts(result):
        text = c.get("text", "")
        for old, new in moved.items():
            text = text.replace(old, new)
        c["text"] = text
    return result


async def _scrub_named_files(session: "Session", result: dict, since: float) -> None:
    """A tool given an explicit file name writes outside the spool (relative names go to the box's folder). Scrub
    the text files a result links to that were written during the call."""
    if not isinstance(result, dict):
        return
    paths = {m for c in _texts(result) for m in _ABS_PATH.findall(c.get("text", ""))}
    box_dir = session.box.dir.resolve()
    scrubber = None
    for raw in paths:
        p = Path(raw.split("#", 1)[0])
        try:
            if not p.is_file() or p.stat().st_mtime < since - 1 or box_dir not in p.resolve().parents:
                continue
        except OSError:
            continue
        scrubber = scrubber or await _file_scrubber(session)
        _scrub_file(p, scrubber)


_TEXTBOX_VALUE = re.compile(r"textbox[^\n]*\]: \S")
# Tools whose answer may carry a field's value even without a snapshot.
_VALUE_TOOLS = frozenset({"browser_evaluate", "browser_run_code_unsafe", "browser_console_messages",
                          "browser_network_request", "browser_network_requests"})


async def _mask_password_fields(session: "Session", name: str, result: dict) -> dict:
    """Take the values of the page's password fields out of a browser_* result (they show in snapshots
    as the textbox's value). Asks the page only when the result could hold one. Never fails the call."""
    if not isinstance(result, dict):
        return result
    text = "".join(c.get("text", "") for c in _texts(result))
    if not text or (name not in _VALUE_TOOLS and not _TEXTBOX_VALUE.search(text)):
        return result
    tab = session.filter.front_target()
    if not tab:
        return result
    try:
        found = await windows.password_values(session.box.cdp_port, tab)
    except Exception as e:  # noqa: BLE001 - the result still goes out; the stored secrets are scrubbed anyway
        log.info("%s: could not read password fields after %s: %s", session.box.name, name, e)
        return result
    return scrub.passwords(found).result(result) if found else result


def _after_browser(session: "Session", name: str, args: dict, result: dict) -> dict:
    """What TrumanBox adds to a successful browser_* result: the host is remembered for this box
    (seen_sites), a page that belongs to another box is pointed out, browser_tabs says whose tabs it lists,
    and a session with too many tabs is told to close some. Never fails the call."""
    if not isinstance(result, dict) or result.get("isError"):
        return result
    try:
        for c in _texts(result):
            for url in _PAGE_URL.findall(c.get("text", "")):
                memory.record_visit(session.box, url)
        if name == "browser_navigate":
            hint = _owner_hint(session, args.get("url", ""))
            if hint:
                _add_text(result, hint)
        mine = len(session.windows())
        if name == "browser_tabs":
            _add_text(result, f"Your tabs in box '{session.box.name}': {mine}. Other sessions' tabs are not "
                              f"listed and cannot be touched. (current) is the tab browser_* tools act in; "
                              f"browser_navigate reuses it.", first=True)
        warned = getattr(session, "tabs_warned", 0)
        if mine > TAB_SOFT_CAP and mine != warned:
            _add_text(result, f"Note from TrumanBox: you have {mine} tabs open in box '{session.box.name}'. "
                              f"Work in one tab: close the ones you are done with (browser_tabs action "
                              f"\"close\") and navigate in your current tab instead of opening new ones.")
            session.tabs_warned = mine
        elif mine <= TAB_SOFT_CAP:
            session.tabs_warned = 0
    except Exception:  # noqa: BLE001 - extras only: the page result must reach the agent as it is
        log.exception("%s: after %s", session.box.name, name)
    return result


# ====================================================================== the single endpoint (/mcp)
#
# One server for the whole installation: tools to see and manage the boxes, plus every per-box tool
# with a ``box`` argument. A client's HubSession opens an ordinary session in each box it touches.

_HUB_INSTRUCTIONS = """\
This server is TrumanBox: browser boxes for agents. A box is a real Chromium with its own persistent \
profile (logins survive) on its own screen. Every box is a different identity, with a purpose.

- Choose the box: boxes_list shows every box with its purpose, autonomy and state, and wakes nothing. \
Pick by purpose; pass its name as the "box" argument of every browser_*, screen_* and box_* tool. \
If no box fits, create one with box_create (ask the person when it is unclear whose accounts go there); \
it works at once.
- If the service has its own API, CLI or MCP server available to you, use that first: it is faster and \
more reliable. Use a box for what those can't reach: sites and internal tools with no API, steps that \
only exist in the web UI, checking what a person actually sees, downloads behind a login, and anything \
that needs the signed-in session.
- Work with the browser_* tools. In each box you get your own windows: you only see and touch tabs you \
opened (popups included). You act as the account logged in to that box. Others may be using it.
- A box has ONE screen, shared by all sessions and by the person watching. browser_* tools do not need \
it; a screen_* call takes it just for that call; box_view and box_focus hold it for minutes. Error code \
focus_held means somebody is holding it: keep working with browser_*, or try again shortly.
- The person signs in through the box's viewer_url (boxes_list, box_info). Logins, verification steps \
and captchas are part of the work: use browser_*, and screen_* for a real mouse and keyboard. If stuck or you \
need a code or decision only the person has, call box_view, give them the link, say what you \
need and wait. Browser-saved passwords fill on their login page; the password manager is closed to you.
- If a browser_* tool fails or hangs: box_revive, then look with browser_snapshot before repeating an \
action.
- A box nobody uses is asleep (so is a new one until its first use): logins and open pages are kept and \
your first browser_* or screen_* call wakes it. Listing and box_info never do.
- Autonomy is set per box and returned by boxes_list and box_info (autonomy, autonomy_rule): follow the \
rule of the box you act in. "ask": before you send, pay, publish or delete anything on the person's \
accounts, say exactly what you are about to do and wait for their yes. "full": carry the task through \
and report what you did.
- When you finish, call box_release (closes your windows, keeps logins).
- You can create, describe, tune, wake and sleep boxes. Deleting a box, and its passwords, stay \
with the person (the TrumanBox panel): deleting a box destroys its saved logins.
- To update TrumanBox, the person asks you to run the installer again (see the docs); never do it in the \
middle of someone's task (boxes restart; logins are kept).
- Errors are JSON with a "code".
{boxes}"""


def scoped(cfg: config.Config, scope: frozenset | None) -> config.Config:
    """``cfg`` as a box token sees it: only the boxes it reaches (``scope`` None: all of them)."""
    if scope is None:
        return cfg
    return replace(cfg, boxes={n: b for n, b in cfg.boxes.items() if n in scope})


def _cfg(hub: "HubSession") -> config.Config:
    return scoped(config.load(), getattr(hub, "scope", None))


_SCOPED_NOTE = ("This connection uses a box token: it reaches only the boxes listed here, and it cannot "
                "create boxes. To use another box, the person gives you a token for it (TrumanBox panel "
                "or `trumanbox token add`).")


def hub_instructions(cfg: config.Config, scope: frozenset | None = None) -> str:
    """The instructions of the single server: how to choose a box, and which boxes exist right now.
    With a box token (``scope``), ``cfg`` is already limited to its boxes (``scoped``)."""
    boxes = sorted(cfg.boxes.values(), key=lambda b: b.index)
    if scope is not None:
        listing = ("Boxes this connection reaches (boxes_list has the current state): " + "; ".join(
            f"{b.name} ({b.purpose or 'no purpose set'}, autonomy {b.autonomy}{_memory_listing(b)})"
            for b in boxes) + ". "
            if boxes else "None of the boxes this connection's token was made for exists right now. ")
        return (_HUB_INSTRUCTIONS.format(boxes=_MEMORY_RULES_HUB + listing + _SCOPED_NOTE)
                + _secrets_rule(boxes) + "\n\n" + pace.section(boxes))
    if not boxes:
        listing = ("There are no boxes yet: call box_create (name, purpose) to make the first one. Until then "
                   "only the management tools are listed; the browser_* and screen_* tools appear when a box "
                   "exists.")
    else:
        listing = _MEMORY_RULES_HUB + "Boxes right now (boxes_list has the current state): " + "; ".join(
            f"{b.name} ({b.purpose or 'no purpose set'}, autonomy {b.autonomy}{_memory_listing(b)})"
            for b in boxes) + "."
    return _HUB_INSTRUCTIONS.format(boxes=listing) + _secrets_rule(boxes) + "\n\n" + pace.section(boxes)


_BOX_ARG = {"type": "string", "description": "Name of the box to act in, as listed by boxes_list."}
_AUTONOMY_ARG = {"type": "string", "enum": list(config.AUTONOMY),
                 "description": "\"ask\": agents confirm with the person before sending, paying, publishing or "
                                "deleting. \"full\": agents carry tasks through on their own."}

MANAGE_TOOLS = [
    _tool("boxes_list",
          "List every box of this TrumanBox: name, purpose (what it is for and whose accounts live there), "
          "autonomy and its rule, state (running, asleep, stopped or down), memory in use, which agent "
          "sessions are using it, who holds its screen, the viewer link where a person signs in and "
          "watches, and the RDP address. It wakes nothing and starts no browser. Call it first to "
          "choose the box for a task.", _NO_ARGS, read_only=True),
    _tool("box_create",
          "Create a new box: a separate Chromium with its own profile, logins and screen. It starts "
          "asleep (a few MB) and wakes on its first browser_* call; it is usable at once, in this "
          "session. Give it a purpose that says whose accounts or which kind of work it is for: agents "
          "choose boxes by it. The person signs in to their sites through the viewer_url returned. "
          "Error codes: invalid_name, box_exists, too_many_boxes. There is no tool to delete a box: "
          "that destroys saved logins and stays with the person (the TrumanBox panel).",
          {"type": "object", "additionalProperties": False, "required": ["name"], "properties": {
              "name": {"type": "string",
                       "description": "Letters, digits and dashes, starting with a letter; up to 24. Stored "
                                      "lowercase, with dashes for spaces (\"My Shop\" becomes my-shop)."},
              "purpose": {"type": "string", "maxLength": 200,
                          "description": "What the box is for, in one line, e.g. \"Personal accounts\". "
                                         "Leave it out when the person gave none: do not make one up."},
              "autonomy": {**_AUTONOMY_ARG, "default": "ask"},
              "pace": {**pace.BOX_PACE_ARG, "default": "natural"}}}),
    _tool("box_update",
          "Change a box's purpose, autonomy, pace or idle limit. Only the properties sent change. Change "
          "autonomy only when the person asked for it: it is their setting. Pace you may switch yourself "
          "when the work calls for it.",
          {"type": "object", "additionalProperties": False, "required": ["box"], "properties": {
              "box": _BOX_ARG,
              "purpose": {"type": "string", "maxLength": 200},
              "autonomy": _AUTONOMY_ARG,
              "pace": pace.BOX_PACE_ARG,
              "idle_sleep_minutes": {"type": ["integer", "null"], "minimum": 0,
                                     "maximum": config.MAX_IDLE_SLEEP_MINUTES,
                                     "description": "Minutes without use before the box sleeps; 0 never "
                                                    "sleeps; null goes back to the default."}}}),
    _tool("box_sleep",
          "Put a box to sleep now to free its memory: the browser stops, logins and open pages are kept, "
          "and the next use wakes it. Fails with code box_in_use while a person is on its screen or a "
          "session (yours included: box_release first) has windows open there.",
          {"type": "object", "additionalProperties": False, "required": ["box"], "properties": {"box": _BOX_ARG}}),
    _tool("box_wake",
          "Start a sleeping or stopped box's browser now. Rarely needed: any browser_* or screen_* call "
          "wakes a sleeping box by itself. Useful before sending a person to the viewer.",
          {"type": "object", "additionalProperties": False, "required": ["box"], "properties": {"box": _BOX_ARG}}),
]
MANAGE_NAMES = {t["name"] for t in MANAGE_TOOLS}

_HUB_RELEASE = (
    "Close your windows in a box and give back its screen focus and exclusive lock if held. Call it when "
    "your browser work is done. Without \"box\" it does so in every box this session used. The browsers "
    "stay open and logged in; your next browser_* call there opens a fresh window.")


def with_box(tool: dict, required: bool = True) -> dict:
    """A per-box tool as the single endpoint lists it: the same, plus the ``box`` argument."""
    tool = copy.deepcopy(tool)
    schema = tool.get("inputSchema")
    if not isinstance(schema, dict):
        schema = tool["inputSchema"] = {"type": "object"}
    schema["properties"] = {"box": _BOX_ARG, **{k: v for k, v in (schema.get("properties") or {}).items() if k != "box"}}
    wanted = [r for r in schema.get("required") or [] if r != "box"]
    if required:
        wanted.insert(0, "box")
    if wanted:
        schema["required"] = wanted
    return tool


_hub_tools: tuple[int, list[dict]] | None = None  # (id of the catalog's tool list, what was built from it)


def hub_tools(playwright_tools: list[dict], full: bool = True) -> list[dict]:
    """What the single endpoint answers to ``tools/list``. Without any box (``full`` false) only the
    management tools: there is nothing the others could act on."""
    global _hub_tools
    if not full:
        return MANAGE_TOOLS
    if _hub_tools is None or _hub_tools[0] != id(playwright_tools):
        own = []
        for tool in OWN_TOOLS:
            tool = with_box(tool, required=tool["name"] != "box_release")
            if tool["name"] == "box_release":
                tool["description"] = _HUB_RELEASE
            own.append(tool)
        _hub_tools = (id(playwright_tools), [*MANAGE_TOOLS, *own, *(with_box(t) for t in pace.annotate(playwright_tools))])
    return _hub_tools[1]


def _names(cfg: config.Config) -> str:
    names = [b.name for b in sorted(cfg.boxes.values(), key=lambda b: b.index)]
    return ", ".join(names) if names else "none yet: create one with box_create"


def _the_box(cfg: config.Config, args: dict, tool: str) -> config.Box:
    """Take ``box`` out of the arguments and return that box."""
    name = args.pop("box", None)
    if not isinstance(name, str) or not name.strip():
        raise BoxError("invalid_arguments", f"{tool} needs \"box\": the name of the box to act in. "
                                            f"Boxes: {_names(cfg)}.", tool=tool, boxes=sorted(cfg.boxes))
    box = cfg.boxes.get(name.strip())
    if box is None:
        raise BoxError("unknown_box", f"There is no box named '{name.strip()}'. Boxes: {_names(cfg)}.",
                       tool=tool, boxes=sorted(cfg.boxes))
    return box


async def hub_call(hub: "HubSession", name: str, args: dict | None) -> dict:
    """Run one ``tools/call`` of the single endpoint. Always returns a tool result."""
    args = dict(args) if isinstance(args, dict) else {}
    hub.touch()
    hub.busy += 1
    try:
        if name in MANAGE_NAMES:
            return await _MANAGE[name](hub, args)
        cfg = _cfg(hub)
        if name == "box_release":
            target = _the_box(cfg, args, name).name if args.get("box") is not None else None
            closed = await hub.release(target)
            return ok({"closed_windows": sum(closed.values()), "boxes": closed,
                       "message": "Windows closed, focus and exclusive lock released. The browsers stay logged in."})
        box = _the_box(cfg, args, name)
        if name == "box_info" and hub.existing(box) is None:
            return ok(await describe(hub.gateway, cfg, box, None))  # asking opens no session in the box
        if name == "box_note":
            return note_box(box, args)  # nor does writing a note
        if name == "box_secrets":
            return ok(secrets_of(box))  # nor does listing the names of its secrets
        if name == "box_request_secret":
            return request_secret(box, args)  # nor does asking the person for one
        return await call(hub.session(box), name, args)
    except BoxError as e:
        return error(e)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - a client must always get an answer
        log.exception("%s failed", name)
        return error(BoxError("internal_error", f"TrumanBox failed while running {name}: {e}", tool=name))
    finally:
        hub.busy -= 1
        hub.touch()


async def _listed(hub: "HubSession", cfg: config.Config, box: config.Box) -> dict:
    """One box as ``boxes_list`` (and the management tools) show it."""
    gateway = hub.gateway
    mine = hub.existing(box)
    focus = gateway.state(box).focus()
    memory_mb = getattr(gateway.runtime, "memory_mb", None)
    used = await memory_mb(box) if memory_mb is not None else None
    if focus and mine is not None and focus.get("session") == mine.id:
        screen = "this session"
    else:
        screen = str(focus.get("who")) if focus else "free"
    mem = await logins.check(box)
    return {
        "box": box.name,
        "purpose": box.purpose,
        "sites": mem["sites"],
        "seen_sites": [s["site"] for s in memory.seen_sites(mem, 5)],
        "note": memory.summary(mem["notes"]),
        "logins": logins.report(mem),
        "secrets": [x["name"] for x in vault.names(box.name)],
        "autonomy": box.autonomy,
        "autonomy_rule": autonomy_rule(box),
        "pace": pace.effective(box.pace),
        "state": await box_state(gateway, box),
        "memory_mb": round(used, 1) if isinstance(used, (int, float)) else None,
        "idle_sleep_minutes": cfg.idle_sleep(box),
        "sessions": [{"id": x["id"], "client": x["client"], "windows": x["windows"], "busy": x["busy"],
                      "yours": mine is not None and x["id"] == mine.id}
                     for x in gateway.list_sessions(box.name)],
        "screen": screen,
        "viewer_url": viewer_url(cfg, box),
        "rdp_address": f"{cfg.public_host}:{cfg.public_rdp_base + box.index}",
    }


async def _boxes_list(hub: "HubSession", args: dict) -> dict:
    cfg = _cfg(hub)
    ordered = sorted(cfg.boxes.values(), key=lambda b: b.index)
    await asyncio.gather(*(logins.check(box) for box in ordered))  # all boxes at once; _listed then reads them
    boxes = [await _listed(hub, cfg, box) for box in ordered]
    data: dict = {"version": __version__, "boxes": boxes,
                  "notes": "Pass a box's name as \"box\" to the browser_*, screen_* and box_* tools. A sleeping "
                           "box wakes on its first browser_* call. The person signs in to sites, and watches, "
                           "at viewer_url. For a site, use the box whose sites or seen_sites include it; "
                           "logins says whether its sign-in is ok, expiring, signed_out or unknown."}
    if getattr(hub, "scope", None) is not None:
        data["notes"] += " " + _SCOPED_NOTE
    elif not boxes:
        data["notes"] = "There are no boxes yet. Create one with box_create (name, purpose)."
    return ok(data)


async def _box_create(hub: "HubSession", args: dict) -> dict:
    if getattr(hub, "scope", None) is not None:
        raise BoxError("not_allowed", "This connection uses a box token, which cannot create boxes. Ask the "
                                      "person to create the box in the TrumanBox panel and to give you a "
                                      "token that reaches it.")
    manager = hub.gateway.manager
    asked, purpose = args.get("name"), args.get("purpose", "")
    name = config.slug(asked) if isinstance(asked, str) else ""
    if not config.NAME_RE.match(name):
        raise BoxError("invalid_name", "A box name is letters, digits and dashes, starting with a "
                                       "letter, up to 24 characters (for example \"downloads\").")
    if not isinstance(purpose, str):
        raise BoxError("invalid_arguments", "purpose is a text: what the box is for.")
    cfg = config.load()
    if name in cfg.boxes:
        raise BoxError("box_exists", f"A box named '{name}' already exists: use it, or pick another name.",
                       boxes=sorted(cfg.boxes))
    limit = getattr(manager, "MAX_BOXES", 10)
    if len(cfg.boxes) >= limit:
        raise BoxError("too_many_boxes", f"This TrumanBox holds at most {limit} boxes. The person can remove "
                                         f"one in the panel.", boxes=sorted(cfg.boxes))
    item = {"name": name, "purpose": purpose}
    for key in ("autonomy", "pace"):
        if args.get(key) is not None:
            item[key] = args[key]
    try:
        cfg, box = await manager.new_box(item)
    except ValueError as e:
        exists = type(e).__name__ == "BoxExists"
        raise BoxError("box_exists" if exists else "too_many_boxes" if "limited to" in str(e)
                       else "invalid_arguments", f"Could not create the box: {e}.") from e
    try:
        await manager.start_new([box])
    except Exception as e:  # noqa: BLE001 - the box exists; its first use starts whatever is missing
        log.warning("%s: created, but it did not start cleanly: %s", box.name, e)
    log.info("%s: box created by %s (session %s)", box.name, hub.client, hub.id)
    data = {"created": await _listed(hub, cfg, box)}
    if box.name != asked:
        data["note"] = (f"You asked for '{asked}'; the box is stored as '{box.name}' (names are lowercase, "
                        f"with dashes for spaces). Use \"{box.name}\" as the box argument.")
    return ok({**data,
               "message": f"Box '{box.name}' exists and is asleep until its first use. Use it now by passing "
                          f"box \"{box.name}\" to the browser_* tools (if they are not in your tool list yet, "
                          f"this server's tools need a reload: they are listed once a box exists). To sign in "
                          f"to sites there, the person opens viewer_url."})


async def _box_update(hub: "HubSession", args: dict) -> dict:
    box = _the_box(_cfg(hub), args, "box_update")
    unknown = sorted(set(args) - {"purpose", "autonomy", "pace", "idle_sleep_minutes"})
    if unknown or not args:
        raise BoxError("invalid_arguments", "Send any of purpose, autonomy, pace, idle_sleep_minutes"
                       + (f"; unknown: {', '.join(unknown)}." if unknown else "."))
    try:
        cfg, box = await hub.gateway.manager.change_box(box.name, args)
    except KeyError:
        raise BoxError("unknown_box", f"There is no box named '{box.name}' any more.") from None
    except ValueError as e:
        raise BoxError("invalid_arguments", f"Could not change the box: {e}.") from e
    log.info("%s: %s changed by %s (session %s)", box.name, ", ".join(sorted(args)), hub.client, hub.id)
    return ok({"updated": await _listed(hub, cfg, box)})


async def _box_sleep(hub: "HubSession", args: dict) -> dict:
    cfg = _cfg(hub)
    box = _the_box(cfg, args, "box_sleep")
    try:
        slept, reason = await hub.gateway.manager.sleep_box(box)
    except Exception as e:  # noqa: BLE001 - whatever the runtime raises is the answer
        raise BoxError("box_down", f"Could not put box '{box.name}' to sleep: {e}") from e
    if reason:
        raise BoxError("box_in_use", f"Box '{box.name}' is in use ({reason}), so it was left awake. If the "
                                     f"windows are yours, call box_release for it first.", box=box.name)
    return ok({"box": box.name, "slept": slept, "state": await box_state(hub.gateway, box),
               "message": "Asleep: logins and open pages are kept, the next use wakes it." if slept
               else "Nothing to do: the box was not running."})


async def _box_wake(hub: "HubSession", args: dict) -> dict:
    box = _the_box(_cfg(hub), args, "box_wake")
    try:
        await hub.gateway.manager.wake_box(box)
    except Exception as e:  # noqa: BLE001 - whatever the runtime raises is the answer
        raise BoxError("box_down", f"Could not wake box '{box.name}': {e}", box=box.name) from e
    return ok({"box": box.name, "state": await box_state(hub.gateway, box)})


_MANAGE = {"boxes_list": _boxes_list, "box_create": _box_create, "box_update": _box_update,
           "box_sleep": _box_sleep, "box_wake": _box_wake}
