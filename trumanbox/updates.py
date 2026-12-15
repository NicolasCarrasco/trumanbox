"""The latest release the panel saw, so agents hear about it too.

The server never calls out: the person's browser asks GitHub (``web/app.js``, at most once a day unless
settings.json ``update_check`` is false) and reports what it learned with ``PUT /api/update-seen``, a
panel-only route. It is kept in ``<data>/update.json`` and survives restarts. When that version is newer
than the running one, the MCP side mentions it to each agent session once (``mcp/tools.py``).
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from . import __version__, config, settings

log = logging.getLogger("trumanbox.updates")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
URL_PREFIX = "https://github.com/NicolasCarrasco/trumanbox/"
_cache: tuple[Path, dict | None] | None = None


def _path() -> Path:
    return config.data_dir() / "update.json"


def valid(version: object, url: object) -> bool:
    return (isinstance(version, str) and bool(VERSION_RE.match(version)) and isinstance(url, str)
            and url.startswith(URL_PREFIX) and len(url) <= 300 and not any(c.isspace() for c in url))


def _parts(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in version.split("."))


def seen() -> dict | None:
    """``{"version", "url"}`` as the panel last reported it, or None."""
    global _cache
    path = _path()
    if _cache is None or _cache[0] != path:
        try:
            raw = json.loads(path.read_text())
        except (OSError, ValueError):
            raw = None
        ok = isinstance(raw, dict) and valid(raw.get("version"), raw.get("url"))
        _cache = (path, {"version": raw["version"], "url": raw["url"]} if ok else None)
    return dict(_cache[1]) if _cache[1] else None


def save(version: str, url: str) -> None:
    """Remember what the panel saw. The caller has checked it with ``valid``. Never raises."""
    global _cache
    doc = {"version": version, "url": url}
    path = _path()
    _cache = (path, doc)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc))
        tmp.replace(path)
    except OSError as exc:
        log.warning("could not save %s: %s", path, exc)


def pending(current: str = __version__) -> dict | None:
    """The newer release to tell agents about, or None: none seen, not newer, or ``update_check`` off."""
    if not settings.get("update_check"):
        return None
    latest = seen()
    try:
        if latest and _parts(latest["version"]) > _parts(current.split("+")[0].split("-")[0]):
            return latest
    except ValueError:  # a development version like "0.3.0.dev1": say nothing
        return None
    return None
