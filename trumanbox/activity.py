"""The activity log: one JSON line per MCP tool call, to see what agents did and where something failed.

Privacy first. A line is built from a closed list of fields, each from a closed vocabulary or reduced to
something that cannot carry what was typed, read or seen::

    {"time": "2026-12-12T15:04:05.123Z", "box": "work", "session": "a1b2c3d4", "client": "claude-code 2.1",
     "tool": "browser_click", "origin": "https://mail.example.com", "role": "button", "result": "ok",
     "ms": 412, "tokens": 830}

- ``origin`` is scheme and host (and port): never a path, a query or a fragment, never a user name.
- ``role`` is a word from ``ROLES`` found in the element's description ("Send button" -> "button"); the
  description itself is not kept. ``secret`` is the secret's NAME (box_fill_secret, box_request_secret);
  ``files`` how many files an upload sent; ``action`` a word from ``ACTIONS``.
- Never kept: typed text, form values, secret values, page text, snapshots, screenshots, element names,
  full URLs, cookies, tokens, upload paths, evaluated code. ``client`` (the MCP client's own name) is cut to
  60 characters, and every line goes through the stored-secret scrubber before it is written.

Storage: ``<data>/activity/<epoch ms>.jsonl`` chunks, mode 0600. The newest chunk takes new lines until it
reaches ``max_mb / CHUNKS``; then a new one starts and the oldest go until the total is under ``max_mb``.
Chunks whose last line is older than ``max_days`` go too. Settings: ``activity.enabled`` (per box too),
``activity.max_mb``, ``activity.max_days`` (trumanbox/settings.py). Writes are serialized by a lock and
each line is one ``write`` on an ``O_APPEND`` file; readers never hold more than one chunk in memory.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import ipaddress
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

from . import config, settings

log = logging.getLogger("trumanbox.activity")

CHUNKS = 8                  # the cap is shared by about this many files
MIN_CHUNK = 64 * 1024
PRUNE_EVERY_S = 60.0
SCAN_AT_LEAST = 5000        # a query reads at least this many lines for its lists of agents and tools

ROLES = ("button", "link", "checkbox", "radio", "textbox", "searchbox", "combobox", "listbox", "option",
         "menuitem", "menu", "tab", "switch", "slider", "spinbutton", "heading", "image", "img", "row", "cell",
         "dialog", "field", "input", "dropdown", "select", "textarea", "toggle", "icon", "list", "item")
ACTIONS = ("acquire", "release", "list", "new", "close", "select", "accept", "dismiss")
FIELDS = ("time", "box", "session", "client", "tool", "origin", "role", "secret", "files", "action", "pace",
          "result", "code", "ms", "tokens")

_TOOL_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_SECRET_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")
_SESSION_RE = re.compile(r"^[0-9a-f]{1,16}$")
_HOST_RE = re.compile(r"^(\[[0-9a-f:.]+\]|[a-z0-9_]([a-z0-9_.-]{0,251}[a-z0-9_])?)$")
_PORT_RE = re.compile(r"^\d{1,5}$")
_PAGE_URL = re.compile(r"Page URL: (\S+)")
_ROLE_RE = re.compile(r"\b(" + "|".join(ROLES) + r")s?\b", re.I)
# A client's name is its own (clientInfo); still, nothing that looks like an address or a number is kept.
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+")
_DIGITS = re.compile(r"\d[\d.\-]{6,}[\dkK]?")
_WEB_SCHEMES = ("http", "https", "ws", "wss", "ftp")
_PLAIN_SCHEMES = ("about", "data", "blob", "file", "javascript", "view-source", "mailto", "tel")


def _dir() -> Path:
    return config.data_dir() / "activity"


# ---------------------------------------------------------------------- building a line

def origin(url: Any) -> str | None:
    """``https://mail.example.com`` from any URL; ``data:``, ``about:``... for pages without a host; None
    for anything else. Never a path, query, fragment or user name."""
    if not isinstance(url, str) or not url.strip():
        return None
    raw = url.strip()[:2048]
    if raw.lower().startswith("blob:"):
        raw = raw[5:]
    try:
        parts = urlsplit(raw)
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return None
    if not re.fullmatch(r"[a-z][a-z0-9+.-]{0,30}", scheme):
        return None
    if scheme in _PLAIN_SCHEMES:
        return f"{scheme}:"
    if ":" in host:  # an IPv6 address
        try:
            host = f"[{ipaddress.IPv6Address(host.strip('[]').split('%')[0]).compressed}]"
        except ValueError:
            return None
    elif not host or not _HOST_RE.match(host):
        return f"{scheme}:" if scheme not in _WEB_SCHEMES else None
    return f"{scheme}://{host}" + (f":{port}" if port is not None else "")


def role(description: Any) -> str | None:
    """The first role word in an element's description, lowercase; the description itself is dropped."""
    if not isinstance(description, str):
        return None
    m = _ROLE_RE.search(description[:500])
    return m.group(1).lower() if m else None


def _client(label: Any) -> str:
    text = re.sub(r"[^\w .:/()\[\]@+-]", "", str(label or ""))[:120]
    text = _DIGITS.sub("#", _EMAIL.sub("[email]", text))
    return text.strip()[:60] or "unknown client"


def _page_origin(result: Any) -> str | None:
    if not isinstance(result, dict):
        return None
    for item in result.get("content") or ():
        if isinstance(item, dict) and item.get("type") == "text":
            m = _PAGE_URL.search(str(item.get("text", ""))[:20000])
            if m:
                return origin(m.group(1))
    return None


def estimate_tokens(result: Any) -> int | None:
    """A rough count of what the result costs the model: text at about 4 characters a token, an image at
    about (width x height) / 750 (or its base64 size when that is unknown)."""
    if not isinstance(result, dict):
        return None
    total = 0.0
    for item in result.get("content") or ():
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text":
            total += len(str(item.get("text", ""))) / 4
        elif item.get("type") == "image":
            size = _png_size(item.get("data"))
            total += (size[0] * size[1] / 750) if size else 1500
    return int(total) if total else 0


def _png_size(data: Any) -> tuple[int, int] | None:
    import base64
    import struct
    if not isinstance(data, str):
        return None
    try:
        head = base64.b64decode(data[:64] + "=" * (-len(data[:64]) % 4))
    except ValueError:
        return None
    if head[:8] != b"\x89PNG\r\n\x1a\n" or len(head) < 24:
        return None
    return struct.unpack(">II", head[16:24])


def entry(*, box: str | None, session: str | None, client: Any, tool: str, args: Any, result: Any,
          ms: float, code: str | None = None) -> dict | None:
    """One line, from the call's arguments and result, holding only what the module docstring allows.
    None when the tool name is not one (nothing is logged then)."""
    if not isinstance(tool, str) or not _TOOL_RE.match(tool):
        return None
    args = args if isinstance(args, dict) else {}
    line: dict[str, Any] = {
        "time": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "box": box if isinstance(box, str) and config.NAME_RE.match(box) else None,
        "session": session if isinstance(session, str) and _SESSION_RE.match(session) else None,
        "client": _client(client),
        "tool": tool,
    }
    where = origin(args.get("url")) if tool == "browser_navigate" else None
    line["origin"] = where or _page_origin(result)
    found = role(args.get("element")) or role(args.get("startElement"))
    if found:
        line["role"] = found
    if tool in ("box_fill_secret", "box_request_secret") and isinstance(args.get("name"), str) \
            and _SECRET_RE.match(args["name"]):
        line["secret"] = args["name"]
    if tool == "browser_file_upload":
        paths = args.get("paths")
        line["files"] = len(paths) if isinstance(paths, list) else 0
    if args.get("action") in ACTIONS:
        line["action"] = args["action"]
    if args.get("pace") in config.PACES:
        line["pace"] = args["pace"]
    if code is not None and _CODE_RE.match(code):
        line["result"], line["code"] = "error", code
    else:
        line["result"] = "ok"
    line["ms"] = max(0, int(ms))
    tokens = estimate_tokens(result)
    if tokens is not None:
        line["tokens"] = tokens
    return {k: line[k] for k in FIELDS if k in line and line[k] is not None}


# ---------------------------------------------------------------------- the files

class Log:
    """The chunks under one directory. One instance per directory; every method is thread safe."""

    def __init__(self, root: Path | None = None):
        self._root = root
        self._lock = threading.Lock()
        self._pruned = 0.0

    @property
    def root(self) -> Path:
        return self._root or _dir()

    def chunks(self) -> list[Path]:
        """Oldest first."""
        try:
            return sorted(p for p in self.root.iterdir() if re.fullmatch(r"\d{13}\.jsonl", p.name))
        except OSError:
            return []

    def size(self) -> int:
        total = 0
        for p in self.chunks():
            with contextlib.suppress(OSError):
                total += p.stat().st_size
        return total

    @staticmethod
    def _cap() -> int:
        return int(float(settings.get("activity.max_mb")) * 1024 * 1024)

    def write(self, line: dict) -> bool:
        """Append one line (scrubbed). False when nothing was written. Never raises."""
        try:
            text = _scrub(json.dumps(line, ensure_ascii=False, separators=(",", ":"))) + "\n"
        except Exception:  # noqa: BLE001 - if it cannot be checked for secrets it is not written
            log.exception("could not scrub an activity line; dropped")
            return False
        data = text.encode()
        cap = self._cap()
        chunk = max(MIN_CHUNK, cap // CHUNKS)
        try:
            with self._lock:
                self.root.mkdir(parents=True, exist_ok=True)
                with contextlib.suppress(OSError):
                    os.chmod(self.root, 0o700)
                files = self.chunks()
                current = files[-1] if files else None
                rotated = False
                if current is None or current.stat().st_size + len(data) > chunk:
                    current = self.root / f"{max(int(time.time() * 1000), _stamp(files[-1]) + 1 if files else 0):013d}.jsonl"
                    rotated = True
                fd = os.open(current, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
                try:
                    os.write(fd, data)
                finally:
                    os.close(fd)
                if rotated or time.monotonic() - self._pruned > PRUNE_EVERY_S:
                    self._prune_locked(cap)
            return True
        except OSError as e:
            log.warning("could not write the activity log: %s", e)
            return False

    def prune(self) -> int:
        with self._lock:
            return self._prune_locked(self._cap())

    def _prune_locked(self, cap: int) -> int:
        """Delete chunks past ``max_days`` and the oldest past ``cap``. Returns how many went."""
        self._pruned = time.monotonic()
        files = self.chunks()
        gone = 0
        oldest_kept = time.time() - float(settings.get("activity.max_days")) * 86400
        sizes = {}
        for p in files:
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_mtime < oldest_kept:
                with contextlib.suppress(OSError):
                    p.unlink()
                    gone += 1
                continue
            sizes[p] = st.st_size
        live = [p for p in files if p in sizes]
        total = sum(sizes.values())
        while total > cap and len(live) > 1:
            p = live.pop(0)
            with contextlib.suppress(OSError):
                p.unlink()
                gone += 1
            total -= sizes[p]
        if total > cap and live:  # one chunk alone over the cap (the cap was lowered): keep its newest half
            self._trim_locked(live[-1], cap)
        return gone

    @staticmethod
    def _trim_locked(p: Path, cap: int) -> None:
        try:
            data = p.read_bytes()
        except OSError:
            return
        keep = data[-(cap // 2):] if cap > 0 else b""
        if len(keep) < len(data):  # it starts in the middle of a line: drop that piece
            keep = keep[keep.find(b"\n") + 1:] if b"\n" in keep else b""
        tmp = p.with_name(p.name + ".tmp")
        with contextlib.suppress(OSError):
            tmp.write_bytes(keep)
            os.chmod(tmp, 0o600)
            tmp.replace(p)

    def lines(self, newest_first: bool = True) -> Iterator[dict]:
        """Every line, one chunk in memory at a time."""
        files = self.chunks()
        for p in (reversed(files) if newest_first else files):
            try:
                raw = p.read_text(errors="replace").splitlines()
            except OSError:
                continue
            for text in (reversed(raw) if newest_first else raw):
                try:
                    item = json.loads(text)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    yield item

    def clear(self, box: str | None = None) -> int:
        """Delete every line, or only one box's. Returns how many lines went."""
        removed = 0
        with self._lock:
            for p in self.chunks():
                try:
                    raw = p.read_text(errors="replace").splitlines()
                except OSError:
                    continue
                if box is None:
                    removed += len(raw)
                    with contextlib.suppress(OSError):
                        p.unlink()
                    continue
                kept = [t for t in raw if _box_of(t) != box]
                if len(kept) == len(raw):
                    continue
                removed += len(raw) - len(kept)
                tmp = p.with_name(p.name + ".tmp")
                try:
                    tmp.write_text("".join(t + "\n" for t in kept))
                    os.chmod(tmp, 0o600)
                    tmp.replace(p)
                except OSError:
                    pass
        return removed


def _box_of(text: str) -> str | None:
    try:
        return json.loads(text).get("box")
    except (ValueError, AttributeError):
        return None


def _stamp(p: Path) -> int:
    try:
        return int(p.stem)
    except ValueError:
        return 0


def _scrub(text: str) -> str:
    from .mcp import scrub
    return scrub.for_scope(None).text(text)


_log = Log()


def default() -> Log:
    return _log


def enabled(box: str | None) -> bool:
    return bool(settings.get("activity.enabled", box))


def record(**kwargs: Any) -> dict | None:
    """Build a line (``entry``) and write it, if the activity log is on for that box. Never raises."""
    try:
        line = entry(**kwargs)
        if line is None or not enabled(line.get("box")):
            return None
        return line if _log.write(line) else None
    except Exception:  # noqa: BLE001 - the log must never break a tool call
        log.exception("could not record activity")
        return None


# ---------------------------------------------------------------------- reading

def parse_since(text: str | None) -> float | None:
    """``10m``, ``2h``, ``3d``, ``45s`` ago, or an ISO time, as epoch seconds. None when empty."""
    if not text:
        return None
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhd])\s*", text)
    if m:
        return time.time() - float(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    try:
        when = _dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("since is like 10m, 2h, 3d or an ISO time") from None
    if when.tzinfo is None:
        when = when.replace(tzinfo=_dt.timezone.utc)
    return when.timestamp()


def epoch(line: dict) -> float:
    try:
        return _dt.datetime.fromisoformat(str(line.get("time", "")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def matches(line: dict, *, box: str | None = None, agent: str | None = None, tool: str | None = None,
            errors: bool = False, since: float | None = None) -> bool:
    if box and line.get("box") != box:
        return False
    if agent and agent not in (line.get("session"), line.get("client")):
        return False
    if tool and line.get("tool") != tool:
        return False
    if errors and line.get("result") != "error":
        return False
    if since is not None and epoch(line) < since:
        return False
    return True


def query(limit: int = 200, log_: Log | None = None, **filters: Any) -> dict:
    """The newest ``limit`` lines that match, newest first, and the agents and tools seen (for filters)."""
    lg = log_ or _log
    found: list[dict] = []
    agents: dict[str, str] = {}
    tools: set[str] = set()
    since = filters.get("since")
    for scanned, line in enumerate(lg.lines(newest_first=True)):
        if since is not None and epoch(line) < since:
            break  # older lines only from here on
        if len(found) >= limit and scanned >= SCAN_AT_LEAST:
            break
        if len(agents) < 200 and line.get("client"):
            agents.setdefault(str(line.get("client")), str(line.get("client")))
        if len(tools) < 200 and line.get("tool"):
            tools.add(str(line["tool"]))
        if len(found) < limit and matches(line, **filters):
            found.append(line)
    return {"entries": found, "agents": sorted(agents), "tools": sorted(tools)}


def status(log_: Log | None = None) -> dict:
    lg = log_ or _log
    return {"enabled": enabled(None), "max_mb": settings.get("activity.max_mb"),
            "max_days": settings.get("activity.max_days"), "size_bytes": lg.size(), "files": len(lg.chunks()),
            "dir": str(lg.root)}
