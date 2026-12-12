"""Natural pace: a box browses at a person's pace unless told otherwise.

Each box has ``pace`` (config.PACES): ``"natural"`` (the default) or ``"fast"``. With ``natural`` the
gateway leaves short, slightly random pauses where a person would: between page loads on the same box,
before a click that follows another action at once, and while typing. With ``fast`` it adds nothing.
An agent may switch a box's pace (``box_update``) or a single call's (the ``pace`` argument of the tools in
``PACED_TOOLS``). ``TRUMANBOX_PACE=fast`` makes every box fast (tests, unattended automations).

This is courtesy, not disguise: the pauses keep an agent from loading pages faster than a person could,
which is what makes many sites push back. They do not change what the browser is or says about itself.

The pauses never add up to much: a gap that has already passed (the agent took its time between calls,
as a model usually does) costs nothing, and typing is capped at ``TYPE_MAX_S`` per call.
"""
from __future__ import annotations

import asyncio
import copy
import math
import os
import random
import time
from typing import Awaitable, Callable

from .. import config

# Every number of the natural pace lives here. Ranges are (low, high) and are drawn uniformly each time.
NAV_GAP_S = (1.5, 4.0)      # least time from one navigation's start to the next on the same box
CLICK_GAP_S = (0.15, 0.6)   # least time from the box's previous action to a click
TYPE_CHAR_MS = (30, 120)    # per character typed; one draw per call
TYPE_MAX_S = 5.0            # typing in one call takes at most this long (longer text types faster)
SCREEN_TYPE_FAST_MS = 12    # per character for screen_type at fast pace (xdotool's delay, as before)

NAV_TOOLS = frozenset({"browser_navigate", "browser_navigate_back"})
CLICK_TOOLS = frozenset({"browser_click", "screen_click"})
TYPE_TOOLS = frozenset({"browser_type", "screen_type", "box_fill_secret"})
PACED_TOOLS = NAV_TOOLS | CLICK_TOOLS | TYPE_TOOLS

DEFAULT = "natural"


def forced() -> str | None:
    """``"fast"`` when ``TRUMANBOX_PACE=fast`` turns pacing off for every box."""
    return "fast" if os.environ.get("TRUMANBOX_PACE", "").strip().lower() == "fast" else None


def effective(box_pace: str | None, asked: object = None) -> str:
    """The pace one call runs at: the environment's override, else the call's ``pace``, else the box's."""
    return forced() or (asked if asked in config.PACES else None) or (
        box_pace if box_pace in config.PACES else DEFAULT)


class Pacer:
    """The pace of one box, shared by every session in it. Clock, sleep and random are injectable."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 uniform: Callable[[float, float], float] = random.uniform):
        self.clock, self.sleep, self.uniform = clock, sleep, uniform
        self.next_nav = -math.inf      # earliest start of the next navigation (natural pace)
        self.last_action = -math.inf   # when the box's latest paced action started or ended

    def type_delay_ms(self, chars: int) -> int:
        """Milliseconds per character for ``chars`` characters typed at natural pace."""
        delay = self.uniform(*TYPE_CHAR_MS)
        if chars > 0:
            delay = min(delay, TYPE_MAX_S * 1000 / chars)
        return max(0, round(delay))

    async def _wait(self, until: float) -> float:
        wait = until - self.clock()
        if wait <= 0:
            return 0.0
        await self.sleep(wait)
        return wait

    async def before(self, tool: str, pace: str, chars: int = 0) -> dict:
        """Wait as the pace asks before ``tool`` runs. Returns ``{"waited_s", "type_delay_ms"}``:
        ``type_delay_ms`` is the per-character delay ``screen_type`` should use (None: not typing)."""
        natural = pace == "natural"
        waited, delay = 0.0, None
        if tool in NAV_TOOLS:
            start = max(self.clock(), self.next_nav) if natural else self.clock()
            # Reserve the slot before sleeping, so two sessions navigating at once queue up.
            self.next_nav = start + self.uniform(*NAV_GAP_S)
            if natural:
                waited = await self._wait(start)
        elif tool in CLICK_TOOLS and natural:
            waited = await self._wait(self.last_action + self.uniform(*CLICK_GAP_S))
        elif tool in TYPE_TOOLS:
            if natural:
                # box_fill_secret, like screen_type, types key by key with the delay returned here
                delay = self.type_delay_ms(chars)
                if tool == "browser_type":  # Playwright fills the field at once: take the typing time first
                    await self.sleep(chars * delay / 1000)
                    waited = chars * delay / 1000
            else:
                delay = SCREEN_TYPE_FAST_MS if tool == "screen_type" else None
        self.last_action = self.clock()
        return {"waited_s": round(waited, 3), "type_delay_ms": delay}

    def done(self) -> None:
        """A paced action ended: the gap before a click counts from here."""
        self.last_action = self.clock()


# ---------------------------------------------------------------------- what the model reads

PACE_RULES = {
    "natural": "TrumanBox leaves short pauses, as a person would: a few seconds between page loads on this "
               "box, a moment before a click, and typing time. They cost nothing when you already took "
               "that long between calls.",
    "fast": "TrumanBox adds no pauses. Keep it for your own local pages, documentation and bulk reading "
            "of public pages; switch back to natural for signed-in or sensitive sites.",
}

PACE_ARG = {"type": "string", "enum": list(config.PACES),
            "description": "Pace for this action only: \"natural\" (short pauses, as a person would) or "
                           "\"fast\" (none; for browser_type, the text is filled in at once). Leave it out "
                           "to use the box's pace."}
BOX_PACE_ARG = {"type": "string", "enum": list(config.PACES),
                "description": "\"natural\" (default): short pauses before page loads, clicks and typing, as "
                               "a person would; use it for sites where the box is signed in, sensitive "
                               "accounts and sites that push back. \"fast\": no pauses; for your own local "
                               "pages, documentation and bulk reading of public pages. You may switch it."}

_TOOL_NOTES = {
    "browser_navigate": " Paced: at natural pace a navigation starts at least a few seconds after the "
                        "previous one on this box. Read a page before moving on.",
    "browser_navigate_back": " Paced like browser_navigate.",
    "browser_click": " Paced: at natural pace a click right after another action waits a moment.",
    "browser_type": " Paced: at natural pace it takes about as long as a person typing (at most a few "
                    "seconds); pace \"fast\" fills the field at once.",
}


def rule(pace: str) -> str:
    return PACE_RULES.get(pace, PACE_RULES[DEFAULT])


_annotated: tuple[int, list[dict]] | None = None


def annotate(playwright_tools: list[dict]) -> list[dict]:
    """The Playwright tool list with the ``pace`` argument and a line about pacing on the paced tools.
    Cached per list (the catalog hands out the same list until Playwright changes)."""
    global _annotated
    if _annotated is not None and _annotated[0] == id(playwright_tools):
        return _annotated[1]
    out = []
    for tool in playwright_tools:
        if tool.get("name") in _TOOL_NOTES:
            tool = copy.deepcopy(tool)
            tool["description"] = (tool.get("description") or "").rstrip() + _TOOL_NOTES[tool["name"]]
            schema = tool.get("inputSchema")
            if not isinstance(schema, dict):
                schema = tool["inputSchema"] = {"type": "object"}
            schema.setdefault("properties", {})["pace"] = PACE_ARG
        out.append(tool)
    _annotated = (id(playwright_tools), out)
    return out


# The pace section of the server instructions. Kept apart from the rest of the text on purpose.
_SECTION = """\
Pace (a box browses at a person's pace by default):
- Browse like a person working: let a page load and read it (browser_snapshot, scroll) before you click; \
leave a few seconds between page loads on the same site; do not open many pages of one site at once, or \
from several sessions in parallel.
- {current}
- "natural": {natural}
- "fast": {fast}
- You may switch it: {switch}, or for one action with the pace argument of browser_navigate, \
browser_click, browser_type, box_fill_secret, screen_click or screen_type. Natural for sites where the box is signed \
in, sensitive accounts and sites that have pushed back; fast for your own local pages, documentation and \
bulk reading of public pages.
- If a site pushes back on the traffic itself (an "unusual traffic" or access-denied page, HTTP 403 or \
429, a captcha that keeps coming back, a sign-in wall that was not there before): stop, and do not reload \
or retry in a loop. Call box_view, give the person the link, say what the site showed, and wait."""


def section(boxes: list[config.Box], single: bool = False) -> str:
    """The pace part of the instructions, for the boxes the reader can reach (``single``: the server is
    one box, ``/mcp/<box>``)."""
    override = forced()
    if override:
        current = "Pacing is turned off on this installation (TRUMANBOX_PACE=fast): every box is fast."
    elif single and boxes:
        current = f"Pace of this box right now: {effective(boxes[0].pace)}."
    elif boxes:
        current = "Pace of each box right now (boxes_list and box_info have it too): " + "; ".join(
            f"{b.name} {effective(b.pace)}" for b in boxes) + "."
    else:
        current = "Every new box starts at natural pace."
    switch = ("for the whole box the person sets it in the TrumanBox panel" if single
              else "for a whole box with box_update {pace}")
    return _SECTION.format(current=current, switch=switch, natural=PACE_RULES["natural"], fast=PACE_RULES["fast"])
