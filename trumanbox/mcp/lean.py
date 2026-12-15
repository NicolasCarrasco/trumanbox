"""Fewer tokens per tool call, with the same page underneath (docs/MCP.md, "Token use").

What an agent pays for a box is mostly two things: page snapshots (a whole page's accessibility tree, often
tens of thousands of tokens) and images (about width x height / 750 tokens each). This module makes both
smaller by default and leaves the full versions one argument away:

- ``compact``: a ``browser_snapshot`` shows what is on screen now (elements whose box crosses the viewport),
  plus the headings of the rest of the page as an outline; long runs of list items are cut after
  ``LIST_KEEP``; ``[cursor=pointer]`` and the boxes go. ``full: true`` gives Playwright's snapshot untouched.
  The snapshot underneath is always a whole one, so every ref the agent holds stays valid.
- ``changes``: a line diff between two snapshots of the same page, used for ``browser_snapshot
  {changes: true}`` and for the short "what changed" note after an action.
- ``shot_plan``: the size and JPEG quality of a screenshot for a quality setting (``low``, ``normal``, ``high``).
- ``estimate``: the tokens a tool result costs a model (text about 4 characters a token; images by their
  pixels, after the downscaling the Claude API applies).

Everything here works on text and numbers only: the callers (``tools.py``) talk to the browser.
"""
from __future__ import annotations

import base64
import copy
import difflib
import math
import re
import struct
from dataclasses import dataclass, field

LIST_KEEP = 10          # items of a long list a compact snapshot keeps
LIST_MIN = 16           # a run of this many items of one role is long
TEXT_MAX = 400          # characters of one line a compact snapshot keeps
BELOW_MARGIN = 0.25     # of a viewport's height: elements just below the view still count as on screen
OUTLINE_MAX = 40        # headings outside the view listed in a compact snapshot
DIFF_MAX = 60           # lines of a diff; more than that and the page changed too much to diff
QUALITY = {             # long edge in pixels (None: as captured) and JPEG quality (None: PNG)
    "low": (1024, 60),
    "normal": (1280, 70),
    "high": (None, None),
}
_LIST_ROLES = {"listitem", "row", "option", "menuitem", "treeitem", "article", "link", "gridcell", "cell", "term",
               "definition", "tab", "radio", "checkbox"}

_LINE = re.compile(r"^( *)- (.*)$")
_BOX = re.compile(r" \[box=(-?[\d.]+),(-?[\d.]+),([\d.]+),([\d.]+)\]")
_CURSOR = " [cursor=pointer]"
_REF = re.compile(r"\[ref=([A-Za-z0-9]+)\]")
_YAML = re.compile(r"```yaml\n(.*?)\n```", re.S)
_PAGE_URL = re.compile(r"^- Page URL: (\S+)", re.M)


# ---------------------------------------------------------------------- the snapshot as a tree

@dataclass
class Node:
    line: str                      # the line without indentation, "- " included
    depth: int
    box: tuple | None = None       # (x, y, width, height), viewport CSS pixels
    children: list = field(default_factory=list)
    extra: list = field(default_factory=list)  # continuation lines (multi-line text)

    @property
    def role(self) -> str:
        body = self.line[2:]
        return re.split(r"[\s:\[\"]", body, maxsplit=1)[0]

    @property
    def ref(self) -> str | None:
        m = _REF.search(self.line)
        return m.group(1) if m else None


def parse(yaml: str) -> list[Node]:
    roots: list[Node] = []
    stack: list[Node] = []
    for raw in yaml.split("\n"):
        m = _LINE.match(raw)
        if not m:
            if stack:
                stack[-1].extra.append(raw)
            continue
        depth = len(m.group(1)) // 2
        line = "- " + m.group(2)
        box = None
        b = _BOX.search(line)
        if b:
            box = tuple(float(v) for v in b.groups())
            line = _BOX.sub("", line)
        node = Node(line=line, depth=depth, box=box)
        while stack and stack[-1].depth >= depth:
            stack.pop()
        (stack[-1].children if stack else roots).append(node)
        stack.append(node)
    return roots


def render(nodes: list[Node], depth: int = 0, out: list[str] | None = None) -> list[str]:
    out = [] if out is None else out
    for n in nodes:
        out.append("  " * depth + n.line)
        out.extend(n.extra)
        render(n.children, depth + 1, out)
    return out


def _count(nodes: list[Node]) -> int:
    return sum(1 + _count(n.children) for n in nodes if n.ref) + sum(_count(n.children) for n in nodes if not n.ref)


def plain(yaml: str) -> str:
    """The snapshot without boxes and pointer marks: what two snapshots are compared on."""
    return _BOX.sub("", yaml).replace(_CURSOR, "")


# ---------------------------------------------------------------------- compact snapshots

@dataclass
class Compacted:
    yaml: str
    shown: int = 0        # elements kept
    left_out: int = 0     # elements outside the view, left out
    above: int = 0
    below: int = 0
    lists_cut: int = 0


URL_MAX = 100           # characters of a link's address a compact snapshot keeps


def _strip(line: str) -> str:
    line = line.replace(_CURSOR, "")
    if line.startswith("- /url: ") and len(line) > URL_MAX + 8:
        return line[:URL_MAX + 8] + "…"
    if len(line) > TEXT_MAX:
        line = line[:TEXT_MAX].rstrip() + "…"
    return line


def compact(yaml: str, viewport_height: float | None) -> Compacted:
    """The compact form of a snapshot taken with ``boxes: true`` (see the module's docstring)."""
    roots = parse(yaml)
    result = Compacted(yaml="")
    outline: list[tuple[float, str]] = []
    low, high = 0.0, (viewport_height * (1 + BELOW_MARGIN) if viewport_height else None)

    def where(n: Node, inherited: str) -> str:
        """"in", "above" or "below" the view."""
        if high is None or n.box is None or (n.box[2] == 0 and n.box[3] == 0):
            return inherited
        top, bottom = n.box[1], n.box[1] + n.box[3]
        if bottom <= low:
            return "above"
        if top >= high:
            return "below"
        return "in"

    def keep(n: Node, inherited: str) -> Node | None:
        place = where(n, inherited)
        kids = [k for k in (keep(c, place) for c in n.children) if k is not None]
        if place != "in" and not kids:
            # Nothing of it is on screen. Its children, dropped too, were counted by their own calls: only the
            # node itself is counted here, and kept in the outline if it is a heading.
            if n.ref:
                result.left_out += 1
                if place == "above":
                    result.above += 1
                else:
                    result.below += 1
            if n.role == "heading":
                y = n.box[1] if n.box else (0 if place == "above" else 1e9)
                outline.append((y, _strip(n.line).rstrip(":")))
            return None
        return Node(line=_strip(n.line), depth=n.depth, box=n.box, children=kids, extra=n.extra[:3])

    kept = [k for k in (keep(r, "in") for r in roots) if k is not None]
    _cut_lists(kept, result)
    lines = render(kept)
    result.shown = sum(1 for line in lines if _REF.search(line))
    if outline:
        outline.sort(key=lambda t: t[0])
        lines.append("- note: headings outside the view (scroll, or browser_snapshot {full: true}):")
        for _, line in outline[:OUTLINE_MAX]:
            lines.append("  " + line)
        if len(outline) > OUTLINE_MAX:
            lines.append(f"  - text: … {len(outline) - OUTLINE_MAX} more headings")
    result.yaml = "\n".join(lines)
    return result


def _cut_lists(nodes: list[Node], result: Compacted) -> None:
    for n in nodes:
        _cut_lists(n.children, result)
        if len(n.children) < LIST_MIN:
            continue
        roles = [c.role for c in n.children]
        role = max(set(roles), key=roles.count)
        if role not in _LIST_ROLES or roles.count(role) < LIST_MIN:
            continue
        seen, kept, cut = 0, [], 0
        for c in n.children:
            if c.role == role:
                seen += 1
                if seen > LIST_KEEP:
                    cut += 1 + _count(c.children) if c.ref else _count(c.children)
                    continue
            kept.append(c)
        hidden = seen - LIST_KEEP
        how = f'browser_snapshot {{target: "{n.ref}"}}' if n.ref else "browser_snapshot {full: true}"
        kept.append(Node(line=f"- text: … {hidden} more {role} ({how} shows them)", depth=n.depth + 1))
        n.children = kept
        result.lists_cut += hidden


def compact_result(result: dict, viewport_height: float | None) -> tuple[dict, Compacted | None]:
    """A ``browser_snapshot`` result (taken with ``boxes: true``) with its YAML block made compact."""
    out = copy.deepcopy(result)
    for c in out.get("content") or []:
        if c.get("type") != "text":
            continue
        m = _YAML.search(c.get("text", ""))
        if not m:
            continue
        done = compact(m.group(1), viewport_height)
        note = (f"Compact snapshot: {done.shown} elements on screen"
                + (f"; {done.above} above and {done.below} below the view left out" if done.left_out else "")
                + (f"; {done.lists_cut} list items cut" if done.lists_cut else "")
                + ". browser_snapshot {full: true} gives the whole page.")
        text = c["text"]
        c["text"] = text[:m.start()] + f"{note}\n```yaml\n{done.yaml}\n```" + text[m.end():]
        return out, done
    return result, None


def snapshot_yaml(result: dict) -> str | None:
    for c in result.get("content") or []:
        if c.get("type") == "text":
            m = _YAML.search(c.get("text", ""))
            if m:
                return m.group(1)
    return None


def page_url(result: dict) -> str | None:
    for c in result.get("content") or []:
        if c.get("type") == "text":
            m = _PAGE_URL.search(c.get("text", ""))
            if m:
                return m.group(1)
    return None


def same_page(a: str | None, b: str | None) -> bool:
    return bool(a and b) and a.split("#", 1)[0] == b.split("#", 1)[0]


# ---------------------------------------------------------------------- what changed

def changes(before: str, after: str, limit: int = DIFF_MAX) -> tuple[str | None, int]:
    """The lines that differ between two snapshots (``plain`` form), each change with the line above it for
    context. ``(text, changed lines)``; text is None when nothing changed or more than ``limit`` lines did."""
    a, b = before.split("\n"), after.split("\n")
    out: list[str] = []
    changed = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        changed += max(i2 - i1, j2 - j1)
        if j1 > 0 and tag != "delete":
            out.append("  " + b[j1 - 1])
        out += ["- " + line for line in a[i1:i2]]
        out += ["+ " + line for line in b[j1:j2]]
    if not changed or len(out) > limit:
        return None, changed
    return "\n".join(out), changed


# ---------------------------------------------------------------------- images and tokens

def image_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) of a PNG or JPEG."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    return None


def image_tokens(width: float, height: float) -> int:
    """What the Claude API charges for an image: it is first scaled to fit 1568 pixels on the long edge and
    about 1.15 megapixels, then costs width x height / 750 tokens."""
    if width <= 0 or height <= 0:
        return 0
    s = min(1.0, 1568 / max(width, height))
    width, height = width * s, height * s
    if width * height > 1_150_000:
        s = math.sqrt(1_150_000 / (width * height))
        width, height = width * s, height * s
    return math.ceil(width * height / 750)


def estimate(result: dict) -> dict:
    """``{"text", "image", "total"}``: an estimate of the tokens a model pays to read this tool result."""
    chars, image = 0, 0
    for c in (result or {}).get("content") or []:
        if not isinstance(c, dict):
            continue
        if c.get("type") == "text":
            chars += len(c.get("text") or "")
        elif c.get("type") == "image":
            try:
                size = image_size(base64.b64decode(c.get("data") or "")[:65536])
            except (ValueError, TypeError):
                size = None
            image += image_tokens(*size) if size else 1600
    text = math.ceil(chars / 4)
    return {"text": text, "image": image, "total": text + image}


def shot_plan(quality: str, width: float, height: float) -> tuple[float, int | None]:
    """(scale, JPEG quality or None for PNG) to capture ``width`` x ``height`` CSS pixels at ``quality``."""
    edge, jpeg = QUALITY.get(quality, QUALITY["normal"])
    scale = 1.0 if edge is None else min(1.0, edge / max(width, height, 1))
    return scale, jpeg
