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
import time
from pathlib import Path, PurePosixPath
from urllib.parse import urlencode, urlsplit
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from .. import __version__, alerts, config, handoff, logins, memory, profiles, settings, updates, vault
from . import guard, lean, pace, scrub, windows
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
link, say what you need and wait. A password the person has to type is that case too: box_view with ask \
"takeover" and they type it on the box's screen; never the chat.
- Passwords saved in the browser fill in on their login page: just sign in (a result tells you when the \
site you opened has one). Its password manager is closed to you.
{work_rules}
- If a browser_* tool fails or hangs: box_revive, then look with browser_snapshot before repeating an \
action. If the page cannot be driven through the DOM (native dialog, canvas, browser UI), use \
screen_capture and screen_click / screen_type / screen_key / screen_scroll.
- A box nobody uses is asleep (so is a new one until its first use): its browser is stopped, logins \
and open pages are kept. box_info answers without waking it; your first browser_* or screen_* call \
wakes it (that call takes a few seconds longer).
- If you split work across subagents that use the same box, give each its own lane (any short name).
- When you finish, call box_release: it closes your windows and keeps the logins.
- Errors are JSON with a stable "code".
- Autonomy of this box: {autonomy}. {rule}"""

# The two habits that cost agents most time in a box, seen in real sessions: pausing a fixed number of
# seconds after every action, and finding out one at a time which sign-ins need the person.
_WORK_RULES = ("- No fixed pauses after browser_navigate or browser_click: they wait for the page; else "
               "browser_wait_for a text.\n"
               "- Several sign-ins in a task: check them all first and ask the person for all of theirs in one "
               "message.")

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
    return (_INSTRUCTIONS.format(autonomy=autonomy, rule=AUTONOMY_RULES[autonomy], work_rules=_WORK_RULES)
            + "\n" + link_rule() + "\n" + _box_memory_rules(box) + _secrets_rule([box]) + "\n\n"
            + pace.section([box], single=True))


# ---------------------------------------------------------------------- the link to watch
#
# The person's setting ``share_link`` (settings.py): with "always", the first browser_* or screen_* call of an
# MCP session in a box carries one line asking the agent to give the person the viewer link (the wall's, once,
# when the session goes on to a second box). The rule is in the instructions too, but a line in the result
# is what every model acts on.

LINK_RULES = {
    "always": ("- Your first call in a box returns its viewer link (the wall's once you use several boxes): give it "
               "to the person once, so they can watch. If they say they don't want links, stop."),
    "when_needed": ("- Give the person a box's viewer link when you need them there (a sign-in, a code, a "
                    "decision), or when they ask for it."),
    "never": ("- The person does not want viewer links unless they ask: when you need them (a sign-in, a code, a "
              "decision), say which box and what you need, and give the link only if they ask."),
}


def share_link() -> str:
    value = settings.get("share_link")
    return value if value in LINK_RULES else "always"


def link_rule() -> str:
    """The line of the instructions about the viewer link, for the person's setting now."""
    return LINK_RULES[share_link()]


def wall_url(cfg: config.Config) -> str:
    return f"{cfg.people_url}/#wall"  # the panel's wall: every awake box side by side


def _linked(holder: object) -> set:
    """Boxes whose link this MCP session was already given (and "#wall" once the wall's was)."""
    return holder.__dict__.setdefault("links_given", set())


def link_line(holder: object, box: config.Box, cfg: config.Config | None = None) -> str | None:
    """The line for the first browser_* or screen_* call of an MCP session (``holder``: the hub session, or the
    session of a box's own endpoint) in ``box``. None when the person's setting is not "always" or it was said."""
    if share_link() != "always":
        return None
    given = _linked(holder)
    if box.name in given:
        return None
    cfg = cfg or config.load()
    boxes = sorted(n for n in given if n != "#wall")
    given.add(box.name)
    if not boxes:
        return (f"First time in box '{box.name}' this session: give the person this link once so they can "
                f"watch: {viewer_url(cfg, box)}")
    if "#wall" in given:
        return None
    given.add("#wall")
    return (f"You now work in several boxes ({', '.join(boxes + [box.name])}): give the person this link once "
            f"so they can watch them all: {wall_url(cfg)}")


def _share_link(holder: object, session: "Session", name: str, result: dict) -> None:
    """Add the link line to a successful result. box_view already hands the link over. Never fails the call."""
    try:
        if not isinstance(result, dict) or result.get("isError"):
            return
        if name == "box_view":
            _linked(holder).add(session.box.name)
            return
        if name.startswith(("browser_", "screen_")):
            line = link_line(holder, session.box)
            if line:
                _add_text(result, line)
    except Exception:  # noqa: BLE001 - a courtesy line: the result goes out either way
        log.exception("%s: link line after %s", session.box.name, name)


# ---------------------------------------------------------------------- box secrets: instructions

_SECRETS_RULE = ("- Box secrets: values the person stored for a box (an ID number, a password) that you fill in "
                 "by name with box_fill_secret, without ever seeing them. box_info lists their names and sites. "
                 "Where a value appears in a result you see [secret:<name>] or [password] instead.")

# Always in the instructions, secrets or not: the moment an agent needs a credential is the moment it is
# tempted to ask for it in the chat.
_ASK_RULE = ("- Never ask the person to paste a password or ID number in the chat: box_fill_secret it; if "
             "not stored, box_view (ask \"takeover\"): they type it on screen. "
             "box_request_secret only to store one.")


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
- This box remembers its sites (box_note site adds one), notes for agents (box_notes in box_info: read them first) and logins (per \
site ok, expiring, signed_out or unknown, from cookies). After a handoff or a discovery (a code by SMS, a \
hidden setting), save one short line with box_note, never a password, code or token. If a site you need is \
signed_out or expiring, tell the person first, with the viewer link.
""" + _TAB_RULE + "\n" + "{site_rule}"

_MEMORY_RULES_HUB = """\
- Which box for a site: the one whose sites or seen_sites (boxes_list) include it, else whose purpose fits, or \
ask. Two boxes may hold one site with different accounts: the box the person named wins. Read box_notes (box_info) first; after a handoff or discovery (an SMS code, a hidden setting) save one line \
with box_note, never a secret. Register a box's site with box_note site, or box_update sites. If logins says a site you need is signed_out or expiring, tell the person first.
- Work in one tab (browser_navigate reuses it); close tabs you are done with.
{site_rule}
"""

_SITE_RULE = ("- A site's note reaches you when you open it (box_note scope \"site\" adds one). Before confirming "
              "an account chooser or sign-in, check on screen that it is the right account. Never switch Chrome "
              "profiles or turn sync on or off; if the account looks wrong, tell the person.\n"
              "- \"Sign in with Google\": click the site's button, not the one in Google's iframe (ref f...): that "
              "click is ignored and kills the button until a reload.")
_MEMORY_RULES_ONE = _MEMORY_RULES_ONE.replace("{site_rule}", _SITE_RULE)
_MEMORY_RULES_HUB = _MEMORY_RULES_HUB.replace("{site_rule}", _SITE_RULE)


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
LANE_LINE = "If you split work across subagents that use the same box, give each its own lane (any short name)."
# The ``lane`` argument of every browser_* tool and of box_release (session.Session.lane_session).
LANE_ARG = {"type": "string", "maxLength": 64,
            "description": "Optional. Your own tabs within this session: " + LANE_LINE}
_RELEASE_LANE_ARG = {"type": "string", "maxLength": 64,
                     "description": "Close only this lane's windows. Without it, every window of the session, "
                                    "all lanes included."}
_QUALITY_ARG_SCREEN = {"type": "string", "enum": list(config.QUALITIES),
                       "description": "\"low\" (1024 px), \"normal\" (1280 px JPEG) or \"high\" (full "
                                      "resolution PNG). Default: the box's setting."}
_ACTION = {"type": "object", "additionalProperties": False, "required": ["action"], "properties": {
    "action": {"type": "string", "enum": ["acquire", "release"]}}}
# The ``lane`` argument of the tools that put a window on the screen (box_view, box_focus, screen_*).
VIEW_LANE_ARG = {"type": "string", "maxLength": 64,
                 "description": "Optional. The lane whose window goes on the screen, if you work in lanes."}
VIEW_LANE_TOOLS = frozenset({"box_view", "box_focus", "screen_capture", "screen_click", "screen_type",
                             "screen_key", "screen_scroll"})
_SCREEN_NOTE = ("Puts your window on top and takes the screen for this call only; if another session's "
                "screen_* call is running, yours waits a few seconds for it.")


def _tool(name: str, description: str, schema: dict, read_only: bool = False) -> dict:
    return {"name": name, "description": description, "inputSchema": schema,
            "annotations": {"readOnlyHint": read_only, "openWorldHint": False}}


HANDOFF_WAIT_MAX = 120     # seconds box_handoff_status may hold a call waiting for the person
HANDOFF_WAIT_STEP_S = 1.0  # how often it looks while it waits
HANDOFF_PAGE_STEP_S = 2.0  # how often a wait looks at the page the person was asked to work in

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
          "browser_* call opens a fresh window. With \"lane\", only that lane's windows close.",
          {"type": "object", "properties": {"lane": _RELEASE_LANE_ARG}, "additionalProperties": False}),
    _tool("box_view",
          "Bring a person in. Puts your window on top of the box's screen, holds the screen for a few "
          "minutes and returns a viewer link to give to the person, who then sees and controls the same "
          "browser. If the person is already on the screen, it stays theirs and your window comes up for them. "
          "Use it when you are stuck, when you need something only the person can do (a code "
          "sent to their phone, a sign-in, a decision), or when they want to watch. Say what you need, wait "
          "for them, and call box_focus {action: \"release\"} when they are done. Never ask for a password "
          "in the chat: the person types it on the screen (ask \"takeover\"). With ask, the answer also has "
          "handoff_url, a page made for a phone: \"approve\" (a yes/no question), \"code\" (a short one-time "
          "code, as from an SMS or an authenticator, never a password; click the field first, the code goes into "
          "the focused field and you never see it) or \"takeover\" (the person does a step on the screen: a "
          "sign-in, a password, a captcha). Put that link in your reply to the person, "
          "then wait with box_handoff_status {id, wait: 90}. If the step turns out to have another part (a "
          "check, then a password), call box_view again with handoff_id: the same link shows the next part. "
          "The window shown is this session's; with lane, that lane's (without one, and no window of your own, "
          "the lane you used last). While the request is unanswered the screen stays yours and that window on "
          "top, whatever other sessions do.",
          {"type": "object", "additionalProperties": False, "properties": {
              "ask": {"type": "string", "enum": list(handoff.KINDS),
                      "description": "What you need from the person, for a page made for a phone."},
              "question": {"type": "string", "maxLength": handoff.TEXT_MAX,
                           "description": "One line for the person: the question to approve, which code "
                                          "(\"SMS code from the bank\"), or what to do on the screen."},
              "handoff_id": {"type": "string",
                             "description": "Continue an earlier handoff of this box instead of making a new "
                                            "one: same link, new question, pending again."},
              "lane": VIEW_LANE_ARG}}),
    _tool("box_handoff_status",
          "The person's answer to a box_view handoff: status pending, approved, denied, done or expired, "
          "and their note if they wrote one. Never a code's value. With wait, the call itself waits up to "
          "that many seconds for the answer, so you do not have to ask again and again; a request expires "
          "after 30 min. A wait also ends early, still pending, with page_moved_to when the page the person "
          "works in has moved on (they signed in and did not tap Done): look, and go on if what you asked "
          "for is there.",
          {"type": "object", "additionalProperties": False, "required": ["id"], "properties": {
              "id": {"type": "string", "description": "handoff_id from box_view."},
              "wait": {"type": "integer", "minimum": 0, "maximum": HANDOFF_WAIT_MAX,
                       "description": f"Seconds to wait for an answer while it is pending (0 to "
                                      f"{HANDOFF_WAIT_MAX}). 90 is a good default (many clients cut a call at 120 s); call again if still pending."}}},
          read_only=True),
    _tool("box_focus",
          "Hold or give back the box's single screen. \"acquire\" puts your window on top and keeps it "
          "there for a few minutes, so a run of screen_* calls is not interleaved with other sessions'; "
          "\"release\" frees it. A single screen_* call does not need it, and browser_* tools never do. "
          "Fails with code focus_held while somebody else holds the screen; to show a person on it your window, "
          "use box_view.", {**_ACTION, "properties": {**_ACTION["properties"], "lane": VIEW_LANE_ARG}}),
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
          "Screenshot of the box's whole screen (browser frame, native dialogs, everything a person would "
          "see), at most 1280 px wide as JPEG by default; full: true (or quality high) for full resolution. "
          "Pixel coordinates in the image you got are what screen_click expects: TrumanBox maps them to the "
          "screen. Prefer browser_snapshot for reading pages; use this when the DOM tools cannot see or "
          "reach something. " + _SCREEN_NOTE,
          {"type": "object", "additionalProperties": False, "properties": {
              "quality": _QUALITY_ARG_SCREEN,
              "full": {"type": "boolean", "default": False, "description": "Full resolution PNG (quality high)."}}},
          read_only=True),
    _tool("screen_click",
          "Click with the real mouse at pixel (x, y) of a screen_capture image: of your last capture, or, "
          "before any, of the image a capture would give at the box's screenshot quality. TrumanBox maps "
          "it to the screen. "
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
    "added to the box's notes (dated), and/or a site this box is signed in to (site alone registers it: "
    "agents then pick this box for it and logins checks it). Use it after a handoff or a "
    "discovery: which account is signed in, that a site asks for a code by SMS, where a setting hides, "
    "what to avoid. box_info and boxes_list show the notes and sites. With scope \"site\" and a site, the note is "
    "about that site and reaches whoever opens it. NEVER write passwords, one-time "
    "codes, tokens or keys: a note that looks like one is refused (code note_refused). With replace: true "
    "the note becomes the whole notes (to tidy them when they are full: code notes_full).",
    {"type": "object", "additionalProperties": False, "properties": {
        "note": {"type": "string", "maxLength": memory.NOTES_MAX,
                 "description": f"One line, at most {memory.NOTE_ADD_MAX} characters (or the whole notes with "
                                f"replace). What the next agent needs to know; no secrets."},
        "site": {"type": "string", "description": "A domain this box is signed in to or meant for, e.g. "
                                                  "mail.google.com. Added to the box's sites (box_update "
                                                  "sites sets the whole list)."},
        "replace": {"type": "boolean", "default": False,
                    "description": "Rewrite all the notes (or, with scope site, that site's note) with note instead "
                                   "of adding a line. With scope site an empty note removes it."},
        "scope": {"type": "string", "enum": ["box", "site"], "default": "box",
                  "description": "\"site\": the note is about site only, and is shown to every agent the first "
                                 "time it opens that site in this box (e.g. \"sign in with the password saved in "
                                 "the browser, account ana@example.com\")."}}}))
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
    "Have the person store a secret in this box (a password, an ID number) for you to fill by name, now and "
    "later, without it ever passing through the chat. Use it when the person asks to store it, or when you "
    "will need it again without them; to sign in once, hand them the screen instead (box_view {ask: "
    "\"takeover\"}): typing in the box is less work for them than a form. Returns a link to the TrumanBox panel's form, filled in with the box, the "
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
for _t in OWN_TOOLS:  # screen_* show the window of a lane too (box_view and box_focus declare it themselves)
    if _t["name"].startswith("screen_"):
        _t["inputSchema"].setdefault("properties", {})["lane"] = VIEW_LANE_ARG
OWN_NAMES = {t["name"] for t in OWN_TOOLS}

# ---------------------------------------------------------------------- Playwright's tools, as TrumanBox lists them

_QUALITY_ARG = {"type": "string", "enum": list(config.QUALITIES),
                "description": "Image size: \"low\" (1024 px long edge), \"normal\" (1280 px, JPEG; the box's "
                               "default unless the person changed it) or \"high\" (full resolution PNG). Tokens grow "
                               "with the pixels."}
_LEAN_ARGS = {
    "browser_snapshot": {
        "full": {"type": "boolean", "default": False,
                 "description": "The whole page. By default you get what is on screen now, the headings of the "
                                "rest, and long lists cut short: far fewer tokens. Refs are the same either way."},
        "changes": {"type": "boolean", "default": False,
                    "description": "Only what changed since your last snapshot of this page (a line diff)."}},
    "browser_take_screenshot": {
        "quality": _QUALITY_ARG,
        "region": {"type": "object", "additionalProperties": False, "required": ["x", "y", "width", "height"],
                   "description": "Only this rectangle of the viewport, in CSS pixels (as in snapshot boxes).",
                   "properties": {k: {"type": "number", "minimum": 0} for k in ("x", "y", "width", "height")}}},
}
_LEAN_NOTES = {
    "browser_snapshot": " TrumanBox: compact by default (on-screen elements, outline of the rest); full: true for "
                        "the whole page; changes: true for a diff against your last snapshot.",
    "browser_take_screenshot": " TrumanBox: a 1280 px JPEG by default (quality: low, normal, high). To see one "
                               "part, pass target (an element ref) or region: cheaper and sharper.",
    "browser_wait_for": " TrumanBox: browser_navigate and browser_click already wait for the page to load. Wait "
                        "for a text (text, textGone) rather than for a number of seconds.",
}
_annotated: tuple[int, list[dict]] | None = None


def annotate(playwright_tools: list[dict]) -> list[dict]:
    """Playwright's tool list as agents see it: the pace argument (pace.annotate) and TrumanBox's token-saving
    arguments. Cached per list."""
    global _annotated
    if _annotated is not None and _annotated[0] == id(playwright_tools):
        return _annotated[1]
    out = []
    for tool in pace.annotate(playwright_tools):
        tool = copy.deepcopy(tool)
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict):
            schema = tool["inputSchema"] = {"type": "object"}
        if tool.get("name") in _LEAN_NOTES:
            tool["description"] = (tool.get("description") or "").rstrip() + _LEAN_NOTES[tool["name"]]
        if tool.get("name") in _LEAN_ARGS:
            schema.setdefault("properties", {}).update(copy.deepcopy(_LEAN_ARGS[tool["name"]]))
        if str(tool.get("name", "")).startswith("browser_"):
            schema.setdefault("properties", {})["lane"] = LANE_ARG
        out.append(tool)
    _annotated = (id(playwright_tools), out)
    return out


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


def _need(args: dict, key: str, kind: type | tuple) -> Any:
    value = args.get(key)
    if isinstance(value, bool) and kind is not bool or not isinstance(value, kind):
        raise BoxError("invalid_arguments", f"'{key}' is required and must be {getattr(kind, '__name__', 'a number')}.")
    return value


def viewer_url(cfg: config.Config, box: config.Box) -> str:
    return f"{cfg.people_url}/viewer/{box.name}"  # for a person's browser: the friendly address


# ---------------------------------------------------------------------- dispatch

async def call(session: "Session", name: str, args: dict | None, holder: object = None) -> dict:
    """Run one ``tools/call`` for a session. Always returns a tool result; never raises BoxError. ``holder`` is
    the MCP session that remembers which links it was given (the hub's; by default, ``session``)."""
    args = args if isinstance(args, dict) else {}
    if holder is None:
        holder = session  # the client's session, not a lane: links and notices are given once per client
    shown = None
    try:
        lane = _lane(args, name)
        if lane and name.startswith("browser_"):
            session = session.lane_session(lane)
        elif lane and name in VIEW_LANE_TOOLS:
            shown = session.live_lanes().get(lane) if session.parent is None else None
            if shown is None:
                raise BoxError("unknown_lane", f"This session has no lane '{lane}' in box '{session.box.name}'"
                               + (f" (its lanes: {', '.join(sorted(session.live_lanes()))})"
                                  if session.live_lanes() else "")
                               + ". Open it with a browser_* call first, or leave lane out.", tool=name)
    except BoxError as e:
        return error(e)
    session.touch()
    session.busy += 1
    view = windows.VIEW_LANE.set(shown)
    try:
        await _wake(session, name)
        if name not in NO_WAKE:
            # values of linked secrets known to the scrubber before any page of this box can show one
            try:
                await vault.prefetch_linked(session.box.name)
            except Exception:  # noqa: BLE001 - the fill will say what is wrong with the link
                log.exception("%s: fetching linked secrets ahead", session.box.name)
        result = await _run(session, name, args)
        _share_link(holder, session, name, result)
        if name == "box_info" and holder is session:  # /mcp/<box>; the hub adds it in hub_call
            _update_notice(session, result)
        return result
    except BoxError as e:
        return error(e)
    except Exception as e:  # noqa: BLE001 - a client must always get an answer
        log.exception("%s: %s failed", session.box.name, name)
        return error(BoxError("internal_error", f"TrumanBox failed while running {name}: {e}", tool=name))
    finally:
        windows.VIEW_LANE.reset(view)
        session.busy -= 1
        session.touch()


def _lane(args: dict, name: str) -> str | None:
    """Take ``lane`` out of a call's arguments (box_release keeps it): its name, or None. browser_* tools run
    in the lane; the tools that put a window on the screen (``VIEW_LANE_TOOLS``) show the lane's window."""
    if not (name.startswith("browser_") or name == "box_release" or name in VIEW_LANE_TOOLS):
        return None
    lane = args.pop("lane", None) if name != "box_release" else args.get("lane")
    if lane is None:
        return None
    if not isinstance(lane, str) or len(lane.strip()) > 64:
        raise BoxError("invalid_arguments", "lane is a short name (a string of up to 64 characters).", tool=name)
    return lane.strip() or None


# Tools that only read or change TrumanBox's own bookkeeping: they are answered without a browser, so
# they leave a sleeping box asleep. Everything else (browser_*, screen_*, box_view, box_focus,
# box_revive) needs the browser and wakes it.
NO_WAKE = {"box_info", "box_release", "box_exclusive", "box_note", "box_secrets", "box_request_secret",
           "box_handoff_status"}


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
    from .session import hidden_tools
    if name in hidden_tools():
        raise BoxError("not_allowed", f"{name} is not available in TrumanBox: it runs code outside the page. "
                                      f"Use browser_evaluate, which runs in the page.", tool=name)
    if name == "browser_navigate" and isinstance(args.get("url"), str) and not guard.agent_may_open(args["url"]):
        raise BoxError("page_not_allowed", guard.refusal(args["url"]), tool=name)
    if name == "browser_file_upload":
        # Only the box's downloads and output folders: the profile and state hold its saved passwords and
        # cookies, and anything else on the machine is not the box's to send.
        allowed = [session.box.downloads_dir.resolve(), session.box.output_dir.resolve()]
        for raw in args.get("paths") or []:
            try:
                p = Path(str(raw)).expanduser()
                p = (p if p.is_absolute() else session.box.dir / p).resolve()
            except (OSError, RuntimeError, ValueError):
                p = None
            if p is None or not any(d in p.parents for d in allowed):
                raise BoxError("path_not_allowed", f"{raw} is not in the box's downloads or output folder. "
                                                   f"Upload files from {session.box.downloads_dir} or "
                                                   f"{session.box.output_dir}.", tool=name)
    _confine_filename(session, name, args)


def _confine_filename(session: "Session", name: str, args: dict) -> None:
    """A ``filename`` an agent gives a browser tool is written in the box's output folder, under its own name
    only: never elsewhere on the machine, never into the profile. The file is scrubbed after the call."""
    raw = args.get("filename")
    if name == "browser_file_upload" or not isinstance(raw, str) or not raw.strip():
        return
    base = PurePosixPath(raw.strip().replace("\\", "/")).name
    if base in ("", ".", "..") or base.startswith("."):
        raise BoxError("path_not_allowed", f"filename {raw!r} is not a plain file name. Give a name like "
                                           f"'page.yml'; it is saved in {session.box.output_dir}.", tool=name)
    # Into the session's private spool when there is one: it is published to the output folder scrubbed, like
    # every file Playwright writes on its own, so the unscrubbed copy is never where another tool could read it.
    spool = getattr(session, "spool", None)
    out = spool if isinstance(spool, Path) else session.box.output_dir
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    args["filename"] = str(out / base)


async def _run(session: "Session", name: str, args: dict) -> dict:
    try:
        if name in OWN_NAMES:
            return await _HANDLERS[name](session, args)
        _check_browser_call(session, name, args)
        started = time.time()
        if name == "browser_take_screenshot":
            shot = await _screenshot(session, args)
            if shot is not None:
                return shot
        snap = _snapshot_args(name, args)
        paced: dict = {}
        try:
            if name in pace.PACED_TOOLS:
                paced = await _pace(session, name, args)
                try:
                    result = await session.call_browser(name, args)
                finally:
                    session.gateway.pacer(session.box).done(getattr(session, "id", None))
            else:
                result = await session.call_browser(name, args)
        finally:
            published = await _publish_outputs(session, started)
        result = _relink(result, published)
        result = await _lean(session, name, args, snap, result)
        _submit_after_fill(session, name, args, result)
        await _scrub_named_files(session, result, started, args.get("filename"))
        result = _after_browser(session, name, args, await _mask_password_fields(session, name, result))
        if name == "browser_navigate" and isinstance(result, dict) and not result.get("isError"):
            try:
                hint = await _owner_hint(session, args.get("url", ""))
            except Exception:  # noqa: BLE001 - a hint only
                log.exception("%s: owner hint", session.box.name)
                hint = None
            if hint:
                _add_text(result, hint)
        _note_page_site(session, name, args, result)
        if paced.get("sharing") and isinstance(result, dict) and not result.get("isError"):
            site = pace.site_of(args.get("url")) if name == "browser_navigate" else getattr(session, "page_site", "")
            if site:
                _add_text(result, pace.sharing_note(paced["sharing"], site))
        return result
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
    site = ""
    if name == "browser_navigate":
        site = pace.site_of(args.get("url"))
    elif name == "browser_navigate_back":
        site = getattr(session, "page_site", "")
    return await session.gateway.pacer(session.box).before(
        name, pace.effective(box.pace, asked), chars=len(text) if isinstance(text, str) else 0,
        who=getattr(session, "id", None), site=site)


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
    others = [x for x in gateway.list_sessions(box.name) if x["id"] != mine and x.get("parent") != mine]
    lanes = session.live_lanes() if session is not None else {}
    status = await box_state(gateway, box)
    sleeping = status == "asleep"

    def holder(d: dict | None, until: bool) -> str:
        if not d:
            return "free"
        if mine is not None and d.get("session") == mine:
            return "this session"
        return f"{d.get('who')}" + (f" until {time.strftime('%H:%M', time.localtime(d['until']))}" if until else "")

    mem = await logins.check(box, max_age_s=INFO_CHECK_S)
    chrome = profiles.listing(box)
    return {
        "box": box.name,
        "purpose": box.purpose,
        "box_notes": mem["notes"],  # "notes" (below) is TrumanBox's own explanation of this answer
        "sites": mem["sites"],
        "site_notes": mem.get("site_notes") or {},
        "seen_sites": memory.seen_sites(mem),
        "logins": logins.report(mem),
        "logins_checked": logins.checked_at(mem),
        "image_quality": getattr(box, "image_quality", "normal"),
        "chrome_profile": profiles.summary(box),
        **({"chrome_profiles": [{k: p[k] for k in ("dir", "name", "account")} for p in chrome]}
           if len(chrome) > 1 else {}),
        "secrets": vault.names(box.name),
        "autonomy": box.autonomy,
        "autonomy_rule": autonomy_rule(box),
        "pace": pace.effective(box.pace),
        "pace_rule": pace.rule(pace.effective(box.pace)),
        "settings": settings.for_agent(box.name),  # read only: the person changes them (settings.json, panel)
        "session": mine,
        "state": status,
        "browser_up": status == "running",
        "asleep": sleeping,
        "my_windows": (len(session.windows()) + sum(len(x.windows()) for x in lanes.values())
                       if session is not None else 0),
        **({"my_lanes": {name: len(x.windows()) for name, x in sorted(lanes.items())}} if lanes else {}),
        "other_sessions": [{"id": x["id"], "client": x["client"], "windows": x["windows"]} for x in others],
        "focus": holder(focus, True),
        "exclusive": holder(lock, False),
        "downloads_dir": str(box.downloads_dir),
        "output_dir": str(box.output_dir),
        "viewer_url": viewer_url(cfg, box),
        "rdp_address": f"{cfg.public_host}:{cfg.public_rdp_base + box.index}",
        "notes": f"You act as {profiles.short(box)}: never switch Chrome profiles or turn sync on or off; if "
                 "the account looks wrong, tell the person. "
                 "Paths are on the machine that runs TrumanBox. All sessions of this box share its "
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
    lane = _lane(args, "box_release")
    if lane:
        mine = s.live_lanes().get(lane) if s.parent is None else None
        closed = await s.gateway.close(mine) if mine is not None else 0
        return ok({"closed_windows": closed, "lane": lane,
                   "message": f"Lane '{lane}' closed: its windows are gone, the other lanes and the browser's "
                              f"logins are untouched."})
    closed = 0
    for other in list(s.live_lanes().values()):
        closed += await s.gateway.close(other)
    closed += await s.close_windows()
    s.state.release_focus(s.id)
    s.state.release_exclusive(s.id)
    return ok({"closed_windows": closed,
               "message": "Windows closed, focus and exclusive lock released. The browser stays logged in."})


async def _box_view(s: "Session", args: dict) -> dict:
    cfg = config.load()
    # A person already on the screen is who this call is for: they keep it, and our window comes up for them.
    focus = await s.show_to_person()
    if focus is not None:
        data = {"viewer_url": viewer_url(cfg, s.box), "focus": "person", "focus_until": focus["until"],
                "message": "The person is on this box's screen right now and keeps it: your window was put on top "
                           "for them. Tell them exactly what you need (viewer_url if they are not looking), and "
                           "wait. The screen_* tools stay theirs until they leave; browser_* tools keep working."}
    else:
        focus = await s.take_focus(cfg.focus_minutes * 60, "the session asked for a person", needs_person=True)
        data = {"viewer_url": viewer_url(cfg, s.box), "focus": "this session", "focus_until": focus["until"],
                "message": f"Your window is on top for {cfg.focus_minutes} min. Give the person viewer_url, "
                           f"say exactly what you need from them, and wait. When they are done, call "
                           f"box_focus with action \"release\"."}
    ask = args.get("ask")
    if ask is not None or args.get("handoff_id"):
        if ask is not None and ask not in handoff.KINDS:
            raise BoxError("invalid_arguments", f"ask is one of {', '.join(handoff.KINDS)}.", tool="box_view")
        again = args.get("handoff_id")
        item = None
        if isinstance(again, str) and again:
            item = handoff.reopen(again, s.box.name, args.get("question") or "", site=_page_origin(s), kind=ask)
            if item is None:
                raise BoxError("unknown_handoff", "That handoff is gone or expired in this box: call box_view "
                                                  "with ask and no handoff_id for a new one.", tool="box_view")
        else:
            item = handoff.create(s.box.name, ask, args.get("question") or "", site=_page_origin(s),
                                  who=s.who, session=s.id)
        if item["kind"] != "approve":
            await _watch_handoff_page(s.box, item["id"], focus.get("target"))
        link = handoff_url(cfg, item["id"])
        data.update(handoff_id=item["id"], handoff_url=link, message=(
            (f"Same link as before: the page the person has open now shows this part. Tell them in one line. "
             if item["id"] == again else
             f"Put handoff_url in your reply to the person (it opens on a phone; that link is how they learn you "
             f"need them), with one line on what you need. ")
            + f"Then wait: call box_handoff_status {{id: \"{item['id']}\", wait: 90}} until it is not pending. "
            + ("The code goes into the field that has the focus: click it first if you have not. "
               if item["kind"] == "code" else "")
            + "When it is done, call box_focus with action \"release\"."))
    if not focus.get("target"):
        data["warning"] = ("This session has no window yet (in no lane either): navigate first so the person "
                           "sees your page.")
    return ok(data)


def _page_origin(s: "Session") -> str:
    """The origin of the page this session last read, for the person's handoff page ("" when unknown)."""
    lane = windows.VIEW_LANE.get()
    url = (getattr(lane or s, "last_snap", None) or {}).get("url") or ""
    parts = urlsplit(url) if isinstance(url, str) else None
    return f"{parts.scheme}://{parts.netloc}" if parts and parts.scheme in ("http", "https") and parts.netloc else ""


# The page a person was asked to work in, per pending handoff: {"target", "place"}, in memory only. People
# sign in and tell the agent in the chat, or just leave, without tapping Done: a wait that sees the page move
# on comes back and says so instead of holding the agent until its seconds run out.
_handoff_pages: dict[str, dict] = {}


def _place(url: object) -> str:
    """Where a page is, without what may be secret: origin and path, plus a fragment that is a route (#/home).
    "" for anything that is not a web page."""
    parts = urlsplit(url) if isinstance(url, str) else None
    if not parts or parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    route = parts.fragment.split("?", 1)[0]
    return (f"{parts.scheme}://{parts.netloc}{parts.path}" + (f"#{route}" if route.startswith(("/", "!/")) else ""))[:200]


async def _tab_place(box: config.Box, target: str) -> str | None:
    """``_place`` of a tab of the box's browser; None when the browser or the tab is not there."""
    try:
        async with windows.Cdp(box.cdp_port, timeout=3) as cdp:
            for t in await cdp.pages():
                if t.get("targetId") == target:
                    return _place(t.get("url"))
    except Exception:  # noqa: BLE001 - only a help for the wait
        return None
    return None


async def _watch_handoff_page(box: config.Box, handoff_id: str, target: str | None) -> None:
    for hid in [h for h in _handoff_pages if (handoff.get(h) or {}).get("status") != "pending"]:
        del _handoff_pages[hid]
    if not target:
        _handoff_pages.pop(handoff_id, None)
        return
    _handoff_pages[handoff_id] = {"target": target, "place": await _tab_place(box, target) or ""}


def handoff_url(cfg: config.Config, handoff_id: str) -> str:
    return f"{cfg.public_url.rstrip('/')}/h/{handoff_id}"


async def handoff_status(box: config.Box, args: dict) -> dict:
    """What ``box_handoff_status`` answers. Opens no session and wakes nothing. With ``wait`` it holds the
    call until the person answers or the seconds run out (the HTTP layer keeps the stream alive meanwhile)."""
    hid = args.get("id")
    item = handoff.get(hid) if isinstance(hid, str) else None
    if item is None or item.get("box") != box.name:
        raise BoxError("unknown_handoff", "There is no such handoff in this box. box_view {ask} makes one.",
                       tool="box_handoff_status")
    wait = args.get("wait") or 0
    if not isinstance(wait, (int, float)) or isinstance(wait, bool) or wait < 0:
        raise BoxError("invalid_arguments", f"wait is a number of seconds, 0 to {HANDOFF_WAIT_MAX}.",
                       tool="box_handoff_status")
    deadline = time.monotonic() + min(float(wait), HANDOFF_WAIT_MAX)
    watch, moved, look_at = _handoff_pages.get(hid), None, 0.0
    while item.get("status") == "pending" and time.monotonic() < deadline:
        if watch is not None and time.monotonic() >= look_at:
            look_at = time.monotonic() + HANDOFF_PAGE_STEP_S
            place = await _tab_place(box, watch["target"])
            if place and place != watch["place"]:
                if place == watch.get("seen"):  # the same on two looks: not a redirect on its way somewhere
                    watch["place"], moved = place, place
                    watch.pop("seen", None)
                    break
                watch["seen"] = place
            else:
                watch.pop("seen", None)
        await asyncio.sleep(min(HANDOFF_WAIT_STEP_S, max(0.0, deadline - time.monotonic())))
        item = handoff.get(hid) or item
    if item.get("status") != "pending":
        _handoff_pages.pop(hid, None)
        moved = None
    data = handoff.public(item)
    if moved:
        data["page_moved_to"] = moved
    data["message"] = (
        f"The person has not said they are done, but the page they work in moved to {moved}. Look with "
        f"browser_snapshot: if what you asked for is there, go on (box_focus release); if they are halfway "
        f"(another step, a code), call again with wait: 90."
    ) if moved else {
        "pending": "The person has not answered yet. Call again with wait: 90; do not repeat the request.",
        "approved": "Approved: go ahead with what you asked.",
        "denied": "Denied: do not do it. Tell the person what you will do instead, or stop.",
        "done": "The person finished. Look with browser_snapshot before going on.",
        "expired": "Nobody answered in 30 min. Tell the person in the chat and stop, or ask again later.",
    }.get(item["status"], "")
    return ok(data)


async def _box_handoff_status(s: "Session", args: dict) -> dict:
    return await handoff_status(s.box, args)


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
    scope = args.get("scope", "box")
    if scope not in ("box", "site"):
        raise BoxError("invalid_arguments", 'scope is "box" or "site".')
    if scope == "site":
        return _note_site(box, note, site, replace_all)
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


def _note_site(box: config.Box, note: Any, site: Any, replace_all: Any) -> dict:
    if not isinstance(site, str) or not isinstance(note, str) or not isinstance(replace_all, bool):
        raise BoxError("invalid_arguments", 'scope "site" needs site (a domain) and note (one short line); '
                                            "replace is true or false.")
    if note and scrub.Scrubber(vault.values(box.name)).found(note):
        raise BoxError("note_refused", "Not saved: the note contains the value of one of this box's secrets.")
    try:
        mem = memory.add_site_note(box, site, note, replace=replace_all)
    except memory.NoteRefused as e:
        raise BoxError("note_refused", f"Not saved: {e}.") from None
    except memory.NotesFull as e:
        raise BoxError("notes_full", f"Not saved: {e}.") from None
    except ValueError as e:
        raise BoxError("invalid_arguments", f"Not saved: {e}.") from None
    host = memory.host_of(site)
    log.info("%s: site note for %s changed by an agent", box.name, host)
    return ok({"box": box.name, "site": host, "site_note": mem["site_notes"].get(host, ""),
               "message": f"Saved. Every agent that opens {host} in this box gets this note once per session."})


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


async def credential_pages_open(cdp_port: int) -> list[str]:
    """The pages with saved credentials (``guard.is_credential_page``) open in a box right now, in any tab.
    Empty when the browser does not answer. Agents get no picture of the screen while there is one: the
    screen_* tools here, and the REST screenshot for a token (api.py)."""
    try:
        async with windows.Cdp(cdp_port, timeout=3) as cdp:
            urls = [t.get("url") or "" for t in await cdp.pages()]
    except BoxError:
        return []
    return sorted({u for u in urls if guard.is_credential_page(u)})


def credentials_open_message(box_name: str, url: str) -> str:
    return (f"A page with saved credentials is open in box '{box_name}' ({url[:80]}): the screen is not shown "
            f"to agents until it is closed. If the person is using it, wait; otherwise ask them to close it "
            f"(box_view).")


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
    quality = args.get("quality")
    if quality is not None and quality not in config.QUALITIES:
        raise BoxError("invalid_arguments", 'quality is "low", "normal" or "high".')
    if args.get("full") is True:
        quality = "high"
    box = config.load().boxes.get(s.box.name, s.box)
    edge, jpeg = lean.QUALITY[quality or getattr(box, "image_quality", "normal")]
    screen = None
    async with _screen(s) as runtime:
        image = getattr(runtime, "screen_image", None)
        if image is not None and (edge or jpeg):
            data, screen = await image(s.box, edge, jpeg)
        else:
            data = await runtime.screenshot(s.box)
    size = lean.image_size(data)
    info: dict = {"bytes": len(data)}
    s.screen_scale = 1.0
    if size:
        info.update(width=size[0], height=size[1])
        if screen and size[0]:
            s.screen_scale = screen[0] / size[0]
            if s.screen_scale != 1.0:
                info.update(screen_width=screen[0], screen_height=screen[1],
                            note="Scaled down: screen_click takes pixels of this image and maps them to the screen.")
    mime = "image/jpeg" if data[:2] == b"\xff\xd8" else "image/png"
    return ok(info, {"type": "image", "data": base64.b64encode(data).decode(), "mimeType": mime})


def _expected_screen_scale(s: "Session") -> float:
    """Screen pixels per image pixel of the capture this session would get now, so a click before any
    screen_capture means the same as one after. 1.0 when the size cannot be known."""
    try:
        from .. import runtime as _runtime
        box = config.load().boxes.get(s.box.name, s.box)
        edge, _ = lean.QUALITY[getattr(box, "image_quality", None) or "normal"]
        width, height = _runtime._screen_size(box)
        return max(width, height) / edge if edge and max(width, height) > edge else 1.0
    except Exception:  # noqa: BLE001 - screen pixels, as before
        return 1.0


async def _screen_click(s: "Session", args: dict) -> dict:
    x, y = _need(args, "x", (int, float)), _need(args, "y", (int, float))
    button = args.get("button", "left")
    if button not in ("left", "middle", "right"):
        raise BoxError("invalid_arguments", "button must be left, middle or right.")
    s.state.check_exclusive(s.id)
    scale = getattr(s, "screen_scale", None) or _expected_screen_scale(s)
    sx, sy = round(x * scale), round(y * scale)
    try:
        await _pace(s, "screen_click", args)
        async with _screen(s) as runtime:
            await runtime.screen_click(s.box, sx, sy, button=button, double=bool(args.get("double", False)))
    finally:
        s.gateway.pacer(s.box).done(s.id)
    await _after_screen(s)
    data = {"clicked": [int(x), int(y)], "button": button, "double": bool(args.get("double", False))}
    if scale != 1.0:
        data["screen_point"] = [sx, sy]
    return ok(data)


async def _screen_type(s: "Session", args: dict) -> dict:
    text = _need(args, "text", str)
    s.state.check_exclusive(s.id)
    try:
        delay = (await _pace(s, "screen_type", args))["type_delay_ms"]
        async with _screen(s) as runtime:
            await runtime.screen_type(s.box, text, delay_ms=delay)
    finally:
        s.gateway.pacer(s.box).done(s.id)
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
        if e.locked:
            raise BoxError("vault_unavailable", f"Secret '{name}' comes from the person's own password manager, which "
                                                f"is locked or signed out (it locks after a TrumanBox restart). Nothing "
                                                f"was typed. Ask the person to unlock it on their side (docs: Box "
                                                f"secrets, linked secrets); never ask for their master password in "
                                                f"the chat.", secret=name, locked=True) from None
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
        delay = (await pacer.before("box_fill_secret", pace.effective(box.pace, asked), chars=len(value),
                                    who=s.id))["type_delay_ms"] or 0
        typed = await windows.type_into_focused(s.box.cdp_port, tab, nonce, value,
                                                allow=lambda o: vault.site_allows(sites, o, any_site), delay_ms=delay,
                                                expected_origin=origin)
    except BoxError as e:
        if e.code == "site_not_allowed":
            raise refuse(str(e.data.get("origin") or "")) from None
        raise
    finally:
        pacer.done(s.id)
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
    "box_handoff_status": _box_handoff_status,
    "box_focus": _box_focus, "box_exclusive": _box_exclusive, "box_revive": _box_revive,
    "screen_capture": _screen_capture, "screen_click": _screen_click, "screen_type": _screen_type,
    "screen_key": _screen_key, "screen_scroll": _screen_scroll, "box_note": _box_note,
}


# ---------------------------------------------------------------------- fewer tokens (lean.py)

_SNAP_PARTIAL = ("target", "filename", "depth")
# Actions after which the agent is told what changed on the page, when it has a snapshot of that page.
AFTER_ACTION = frozenset({"browser_click", "browser_type", "browser_press_key", "browser_select_option",
                          "browser_fill_form", "browser_hover", "browser_drag", "browser_handle_dialog",
                          "browser_file_upload", "browser_mouse_click_xy"})
AFTER_DIFF_MAX = 40          # lines of "what changed" after an action
DIFF_PAGE_MAX = 300_000      # characters: on a page bigger than this, no snapshot is taken after actions


def _snapshot_args(name: str, args: dict) -> dict | None:
    """For browser_snapshot: take TrumanBox's own arguments out of ``args`` and say what to give back.
    ``mode``: "full" (Playwright's snapshot as is), "compact" or "changes"; ``whole``: the snapshot covers the
    whole page (it becomes the base of later diffs)."""
    if name != "browser_snapshot":
        return None
    full, changes = args.pop("full", False), args.pop("changes", False)
    whole = not any(args.get(k) is not None for k in _SNAP_PARTIAL)
    if full is True or not whole or args.get("boxes") is True:
        return {"mode": "full", "whole": whole}
    args["boxes"] = True  # what places each element on screen or off it
    return {"mode": "changes" if changes is True else "compact", "whole": True}


def _replace_yaml(result: dict, text: str) -> dict:
    out = copy.deepcopy(result)
    for c in _texts(out):
        m = lean._YAML.search(c.get("text", ""))
        if m:
            c["text"] = c["text"][:m.start()] + text + c["text"][m.end():]
            break
    return out


async def _viewport_height(session: "Session") -> float | None:
    tab = session.filter.front_target()
    if not tab:
        return None
    try:
        _, viewport = await windows.window_of(session.box.cdp_port, tab)
        return float(viewport[1])
    except Exception:  # noqa: BLE001 - without it the snapshot is only cut by lists, never wrong
        return None


async def _lean(session: "Session", name: str, args: dict, snap: dict | None, result: dict) -> dict:
    """Make a successful result cheaper to read: compact snapshots, diffs, what changed after an action.
    Never fails the call: on any trouble the result goes out as Playwright gave it."""
    if not isinstance(result, dict) or result.get("isError"):
        return result
    try:
        if snap is not None:
            return await _lean_snapshot(session, snap, result)
        if name in AFTER_ACTION:
            await _what_changed(session, result)
    except Exception:  # noqa: BLE001
        log.exception("%s: making %s leaner", session.box.name, name)
    if name in AFTER_ACTION and not any((c.get("text") or "").strip() for c in _texts(result)):
        # Playwright said nothing (it does not report typing) and there was no change to show: say it was done
        _add_text(result, "Done. browser_snapshot {changes: true} shows what changed on the page.")
    return result


async def _lean_snapshot(session: "Session", snap: dict, result: dict) -> dict:
    yaml, url = lean.snapshot_yaml(result), lean.page_url(result)
    if yaml is None:
        return result
    previous = getattr(session, "last_snap", None)
    plain = lean.plain(yaml)
    if snap["whole"]:
        session.last_snap = {"url": url, "plain": plain}
    if snap["mode"] == "full":
        return result
    note = ""
    if snap["mode"] == "changes":
        if previous and lean.same_page(previous["url"], url):
            diff, changed = lean.changes(previous["plain"], plain)
            if not changed:
                return _replace_yaml(result, "No changes since your last snapshot of this page.")
            if diff:
                return _replace_yaml(result, f"Changes since your last snapshot of this page ({changed} lines; "
                                             f"- before, + now; refs stay valid):\n```diff\n{diff}\n```")
            note = f"The page changed too much for a diff ({changed} lines). "
        else:
            note = "No earlier snapshot of this page to compare with. "
    out, _ = lean.compact_result(result, await _viewport_height(session))
    if note:
        _add_text(out, note + "This is the compact snapshot.", first=True)
    return out


async def _what_changed(session: "Session", result: dict) -> None:
    """After an action on a page the agent has a snapshot of, say in a few lines what changed on it."""
    previous = getattr(session, "last_snap", None)
    if not previous:
        return
    if len(previous["plain"]) > DIFF_PAGE_MAX:
        _add_text(result, "Done. This page is too long to compare after every action: browser_snapshot "
                          "{changes: true} shows what changed.")
        return
    now = lean.page_url(result)
    if now and not lean.same_page(previous["url"], now):
        session.last_snap = None  # another page: Playwright's "Page" lines already say where
        return
    snap = await session.call_browser("browser_snapshot", {})
    yaml, url = lean.snapshot_yaml(snap), lean.page_url(snap)
    if snap.get("isError") or yaml is None or not lean.same_page(previous["url"], url):
        session.last_snap = None
        return
    plain = lean.plain(yaml)
    session.last_snap = {"url": url, "plain": plain}
    diff, changed = lean.changes(previous["plain"], plain, AFTER_DIFF_MAX)
    if not changed:
        _add_text(result, "The page shows no change since your last snapshot.")
    elif diff:
        _add_text(result, f"What changed on the page ({changed} lines; - before, + now; refs stay valid):\n"
                          f"```diff\n{diff}\n```")
    else:
        _add_text(result, f"The page changed ({changed} lines): browser_snapshot to see it.")


_RECT_PROBE = """(el) => {
  const r0 = el.getBoundingClientRect();
  if (r0.bottom < 0 || r0.top > innerHeight || r0.right < 0 || r0.left > innerWidth)
    el.scrollIntoView({block: r0.height > innerHeight ? 'start' : 'center', inline: 'nearest'});
  const r = el.getBoundingClientRect();
  return 'TBRECT' + JSON.stringify([r.x, r.y, r.width, r.height]);
}"""
_RECT_ANSWER = re.compile(r'"TBRECT(?:[^"\\]|\\.)*"')


def _region(value: Any) -> tuple:
    if not isinstance(value, dict) or any(isinstance(value.get(k), bool) or not isinstance(value.get(k), (int, float))
                                          for k in ("x", "y", "width", "height")):
        raise BoxError("invalid_arguments", "region is {x, y, width, height} in CSS pixels of the viewport.")
    return value["x"], value["y"], value["width"], value["height"]


async def _screenshot(s: "Session", args: dict) -> dict | None:
    """browser_take_screenshot at the box's image quality, scaled and as JPEG, or of one element or region,
    without resizing the page. None: let Playwright take it as asked (quality high, fullPage, a file name or a
    type, an element inside a frame, or no page of this session's yet)."""
    quality, region = args.pop("quality", None), args.pop("region", None)
    if quality is not None and quality not in config.QUALITIES:
        raise BoxError("invalid_arguments", 'quality is "low", "normal" or "high".')
    box = config.load().boxes.get(s.box.name, s.box)
    quality = quality or getattr(box, "image_quality", "normal")
    target = args.get("target")
    if quality == "high" or args.get("fullPage") or args.get("filename") or args.get("type") \
            or (isinstance(target, str) and target.startswith("f")):
        if region is not None:
            raise BoxError("invalid_arguments", "region goes with quality low or normal, without fullPage, "
                                                "filename or type.")
        return None
    clip = _region(region) if region is not None else None
    tab = s.filter.front_target()
    if not tab:
        return None
    s.state.check_exclusive(s.id)
    what = "viewport"
    if isinstance(target, str) and target:
        probe = await s.call_browser("browser_evaluate", {"target": target, "function": _RECT_PROBE,
                                                          "element": str(args.get("element") or target)})
        found = next((m.group(0) for c in _texts(probe) for m in [_RECT_ANSWER.search(c.get("text", ""))] if m), None)
        if probe.get("isError") or found is None:
            text = " ".join(c.get("text", "") for c in _texts(probe)).strip()
            raise BoxError("invalid_arguments", f"Could not find the element {target}: {text[:300]}")
        clip = tuple(json.loads(json.loads(found)[len("TBRECT"):]))
        what = f"element {args.get('element') or target}"
    elif clip is not None:
        what = "region {:.0f},{:.0f} {:.0f}x{:.0f}".format(*clip)
    edge, jpeg = lean.QUALITY[quality]
    try:
        data, info = await windows.capture(s.box.cdp_port, tab, clip, edge, jpeg)
    except BoxError as e:
        if e.code == "invalid_arguments":
            raise
        log.info("%s: own screenshot failed (%s); Playwright takes it", s.box.name, e)
        return None
    size = lean.image_size(data) or (0, 0)
    ext = "jpg" if jpeg else "png"
    out = s.box.output_dir
    path = out / f"page-{time.strftime('%Y-%m-%dT%H-%M-%S')}-{_random.token_hex(2)}.{ext}"
    with contextlib.suppress(OSError):
        out.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    text = (f"- [Screenshot of {what}]({path})\n{size[0]}x{size[1]} {'JPEG' if jpeg else 'PNG'}"
            + (f", scaled {info['scale']} from {info['css_width']}x{info['css_height']} CSS px" if info["scale"] < 1 else "")
            + '. quality "high" gives full resolution; target (a ref) or region shows one part, sharper and cheaper.')
    return {"content": [{"type": "text", "text": text},
                        {"type": "image", "data": base64.b64encode(data).decode(), "mimeType": f"image/{'jpeg' if jpeg else 'png'}"}],
            "isError": False}


# ---------------------------------------------------------------------- after a browser_* call: tabs, memory

TAB_SOFT_CAP = int(os.environ.get("TRUMANBOX_TAB_SOFT_CAP", "6"))
_PAGE_URL = re.compile(r"^- Page URL: (\S+)", re.M)


UPDATE_NOTICE = ("A newer TrumanBox ({version}) is out: tell the person once. Updating restarts the boxes "
                 "(logins are kept): never run the installer on your own or in the middle of someone's task; "
                 "the person decides when (docs/updating.md).")


def _update_notice(holder: object, result: dict) -> None:
    """Once per MCP session, on its first boxes_list or box_info: a line saying a newer release is out. The
    panel's browser learned it from GitHub (``updates``); the server never asks anybody."""
    if result.get("isError") or getattr(holder, "update_told", False):
        return
    latest = updates.pending()
    if latest is None:
        return
    holder.__dict__["update_told"] = True
    _add_text(result, UPDATE_NOTICE.format(version=latest["version"]))


def _texts(result: dict) -> list[dict]:
    return [c for c in result.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]


def _add_text(result: dict, text: str, first: bool = False) -> None:
    content = result.setdefault("content", [])
    content.insert(0 if first else len(content), {"type": "text", "text": text})


OWNER_CHECK_S = 3.0  # how long the hint below waits for the box's cookies


async def _signed_in_here(session: "Session", host: str) -> bool | None:
    """Does this box's browser hold a sign-in for ``host`` right now (its cookies, as logins.judge reads them)?
    None when it cannot tell."""
    try:
        cookies = await asyncio.wait_for(logins.read_browser(session.box.cdp_port), OWNER_CHECK_S)
    except Exception:  # noqa: BLE001 - no answer is "cannot tell"
        return None
    return logins.judge(host, cookies).get("signed_in")


async def _owner_hint(session: "Session", url: str) -> str | None:
    """When the page just opened is listed by another box (its sites), mention it once per session, as a hint:
    the agent may have meant that box's account. Nothing when this box lists the site too, learned a sign-in
    there (seen_sites), or holds one now: shared sites (google.com, microsoft) often live in several boxes, one
    account each, and the box the agent chose is then the right one."""
    host = memory.host_of(url) if isinstance(url, str) else None
    if host is None:
        return None
    scope = getattr(session, "scope", None)
    boxes = {n: b for n, b in config.load().boxes.items() if scope is None or n in scope}
    memories = {n: memory.load(b) for n, b in boxes.items()}
    owners = memory.owner_of(host, memories)
    here = session.box.name
    if not owners or here in owners:
        return None
    mine = memories.get(here) or memory.load(session.box)
    if any(memory.covers(x["site"], host) for x in memory.seen_sites(mine, memory.VISITS_KEPT)):
        return None
    listed = [x for x in memories[owners[0]]["sites"] if memory.covers(x, host)]
    site = listed[0] if listed else host
    shown = session.__dict__.setdefault("owner_hints_shown", set())
    if site in shown:
        return None
    shown.add(site)  # said (or found signed in here) once per session
    if await _signed_in_here(session, host):
        return None
    also = " / ".join(f'"{n}"' for n in owners)
    return (f"Hint from TrumanBox: box {also} also lists {site} among its sites, and box '{here}' shows no "
            f"sign-in there. If you meant that account, use that box; if the person chose '{here}' for this, "
            f"carry on here.")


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


async def _scrub_named_files(session: "Session", result: dict, since: float, named: object = None) -> None:
    """A tool given an explicit file name writes outside the spool (``_confine_filename`` puts it in the box's
    output folder). Scrub that file, and the text files a result links to that were written during the call."""
    if not isinstance(result, dict):
        return
    paths = {m for c in _texts(result) for m in _ABS_PATH.findall(c.get("text", ""))}
    if isinstance(named, str) and named:
        paths.add(named)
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


def _site_notes(session: "Session", result: dict, urls: list[str]) -> None:
    """The first time a session lands on a site with a note in the box's memory, the note goes with the result."""
    hosts = [h for h in dict.fromkeys(memory.host_of(u) for u in urls if isinstance(u, str)) if h]
    if not hosts:
        return
    mem = memory.load(session.box)
    if not mem.get("site_notes"):
        return
    shown = session.__dict__.setdefault("site_notes_shown", set())
    for host in hosts:
        for site, text in memory.site_note_for(mem, host):
            key = (site, text)
            if key in shown:
                continue
            shown.add(key)
            _add_text(result, f"Site note for {site} (box memory, written by the person or an earlier agent):\n{text}")


def _saved_password_note(session: "Session", result: dict, urls: list[str]) -> None:
    """The first time a session lands on a site the box's browser has a saved password for, say so: an agent
    that cannot tell reads an empty form as "nothing saved" and sends for the person, or probes the form."""
    hosts = [h for h in dict.fromkeys(memory.host_of(u) for u in urls if isinstance(u, str)) if h]
    if not hosts:
        return
    saved = logins.password_hosts(session.box)
    shown = session.__dict__.setdefault("password_hosts_shown", set())
    for host in hosts:
        if host in saved and host not in shown:
            shown.add(host)
            _add_text(result, f"TrumanBox: this box's browser has a saved password for {host} (you never see "
                              f"it). If the sign-in form stays empty, the browser is waiting to be asked: "
                              f"screen_click the user field, screen_capture, and screen_click the suggestion "
                              f"that drops down under it.")


def _note_page_site(session: "Session", name: str, args: dict, result: dict) -> None:
    """Remember the site of the page the session is on, for pacing browser_navigate_back. Never fails."""
    try:
        url = lean.page_url(result) if isinstance(result, dict) else None
        if not url and name == "browser_navigate":
            url = args.get("url")
        if url:
            session.page_site = pace.site_of(url)
    except Exception:  # noqa: BLE001 - only a help for pacing
        pass


def _after_browser(session: "Session", name: str, args: dict, result: dict) -> dict:
    """What TrumanBox adds to a successful browser_* result: the host is remembered for this box
    (seen_sites), browser_tabs says whose tabs it lists,
    and a session with too many tabs is told to close some. Never fails the call."""
    if not isinstance(result, dict) or result.get("isError"):
        return result
    try:
        urls = [url for c in _texts(result) for url in _PAGE_URL.findall(c.get("text", ""))]
        if name == "browser_navigate" and isinstance(args.get("url"), str):
            urls.append(args["url"])
        for url in urls:
            memory.record_visit(session.box, url)
        _site_notes(session, result, urls)
        _saved_password_note(session, result, urls)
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
need and wait. Browser-saved passwords fill on their login page (a result tells you when the \
site you opened has one); the password manager is closed to you.
{work_rules}
- If a browser_* tool fails or hangs: box_revive, then look with browser_snapshot before repeating an \
action.
- A box nobody uses is asleep (so is a new one until its first use): logins and open pages are kept and \
your first browser_* or screen_* call wakes it. Listing and box_info never do.
- Autonomy is set per box and returned by boxes_list and box_info (autonomy, autonomy_rule): follow the \
rule of the box you act in. "ask": before you send, pay, publish or delete anything on the person's \
accounts, say exactly what you are about to do and wait for their yes. "full": carry the task through \
and report what you did.
- If you split work across subagents that use the same box, give each its own lane (any short name).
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
        return (_HUB_INSTRUCTIONS.format(boxes=_MEMORY_RULES_HUB + listing + _SCOPED_NOTE, work_rules=_WORK_RULES)
                + "\n" + link_rule() + _secrets_rule(boxes) + "\n\n" + pace.section(boxes))
    if not boxes:
        listing = ("There are no boxes yet: call box_create (name, purpose) to make the first one. Until then "
                   "only the management tools are listed; the browser_* and screen_* tools appear when a box "
                   "exists.")
    else:
        listing = _MEMORY_RULES_HUB + "Boxes right now (boxes_list has the current state): " + "; ".join(
            f"{b.name} ({b.purpose or 'no purpose set'}, autonomy {b.autonomy}{_memory_listing(b)})"
            for b in boxes) + "."
    return (_HUB_INSTRUCTIONS.format(boxes=listing, work_rules=_WORK_RULES) + "\n" + link_rule() + _secrets_rule(boxes) + "\n\n"
            + pace.section(boxes))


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
          "Change a box's purpose, sites, autonomy, pace or idle limit. Only the properties sent change. "
          "sites is the whole list of domains this box is signed in to or meant for (it replaces the list; "
          "box_note with site adds one): agents pick boxes by it and logins checks each. Change "
          "autonomy only when the person asked for it: it is their setting. Pace you may switch yourself "
          "when the work calls for it.",
          {"type": "object", "additionalProperties": False, "required": ["box"], "properties": {
              "box": _BOX_ARG,
              "purpose": {"type": "string", "maxLength": 200},
              "sites": {"type": "array", "items": {"type": "string"}, "maxItems": memory.SITES_MAX,
                        "description": "Every site of the box, e.g. [\"google.com\", \"github.com\"]: replaces "
                                       "the current list ([] empties it). Send the current sites too when adding."},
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
    "stay open and logged in; your next browser_* call there opens a fresh window. With \"lane\", only that "
    "lane's windows close.")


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
        _hub_tools = (id(playwright_tools), [*MANAGE_TOOLS, *own, *(with_box(t) for t in annotate(playwright_tools))])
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
            result = await _MANAGE[name](hub, args)
            if name == "boxes_list":
                _update_notice(hub, result)
            return result
        cfg = _cfg(hub)
        if name == "box_release":
            target = _the_box(cfg, args, name).name if args.get("box") is not None else None
            lane = _lane(args, name)
            closed = await hub.release(target, lane=lane)
            if lane:
                return ok({"closed_windows": sum(closed.values()), "boxes": closed, "lane": lane,
                           "message": f"Lane '{lane}' closed: its windows are gone, the other lanes and the "
                                      f"browsers' logins are untouched."})
            return ok({"closed_windows": sum(closed.values()), "boxes": closed,
                       "message": "Windows closed, focus and exclusive lock released. The browsers stay logged in."})
        box = _the_box(cfg, args, name)
        # Any call about a box is a sign of life of this client's session there, and it holds the session
        # while it runs: an agent blocked in box_handoff_status {wait} is not idle, and the windows the
        # person is working in must not be closed under them.
        inner = hub.existing(box)
        if inner is not None:
            inner.touch()
            inner.busy += 1
        try:
            if name == "box_info":
                result = (ok(await describe(hub.gateway, cfg, box, None)) if inner is None  # opens no session
                          else await call(hub.session(box), name, args, holder=hub))
                _update_notice(hub, result)
                return result
            if name == "box_note":
                return note_box(box, args)  # nor does writing a note
            if name == "box_secrets":
                return ok(secrets_of(box))  # nor does listing the names of its secrets
            if name == "box_request_secret":
                return request_secret(box, args)  # nor does asking the person for one
            if name == "box_handoff_status":
                return await handoff_status(box, args)  # nor does reading the person's answer
            return await call(hub.session(box), name, args, holder=hub)
        finally:
            if inner is not None:
                inner.busy -= 1
                inner.touch()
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
        "site_notes": sorted(mem.get("site_notes") or {}),
        "logins": logins.report(mem, seen_limit=5),
        "secrets": [x["name"] for x in vault.names(box.name)],
        "autonomy": box.autonomy,
        "autonomy_rule": autonomy_rule(box),
        "pace": pace.effective(box.pace),
        "state": await box_state(gateway, box),
        "memory_mb": round(used, 1) if isinstance(used, (int, float)) else None,
        "idle_sleep_minutes": cfg.idle_sleep(box),
        "sessions": [{"id": x["id"], "client": x["client"], "windows": x["windows"], "busy": x["busy"],
                      "yours": mine is not None and mine.id in (x["id"], x.get("parent")),
                      **({"lane": x["lane"]} if x.get("lane") else {})}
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
                           "logins says whether its sign-in is ok, expiring, signed_out or unknown (seen: true "
                           "for a seen site). Register a site with box_update sites or box_note site."}
    latest = updates.pending()
    if latest is not None:
        data["update"] = latest  # what the panel's browser last saw on GitHub, newer than this version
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
    unknown = sorted(set(args) - {"purpose", "sites", "autonomy", "pace", "idle_sleep_minutes"})
    if unknown or not args:
        raise BoxError("invalid_arguments", "Send any of purpose, sites, autonomy, pace, idle_sleep_minutes"
                       + (f"; unknown: {', '.join(unknown)}." if unknown else "."))
    try:
        cfg, box = await hub.gateway.manager.change_box(box.name, args)
    except KeyError:
        raise BoxError("unknown_box", f"There is no box named '{box.name}' any more.") from None
    except config.Pinned as e:
        raise BoxError("setting_pinned", f"Could not change the box: {e}.") from e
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
