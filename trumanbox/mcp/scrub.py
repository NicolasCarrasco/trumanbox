"""Opaque output: what goes back to the model never carries a stored secret's value.

Every tool result of both MCP endpoints passes through ``Scrubber.result`` on its way out
(``trumanbox.mcp.http``), and so do the server instructions. It replaces, in every string of the result:

- the value of each box secret (``trumanbox.vault``) and simple variants of it: URL-encoded, JSON- and
  HTML-escaped, base64, and the value's letters and digits with or without separators between them
  (``12.345.678-5``, ``12345678-5`` and ``123456785`` are the same RUT), with ``[secret:<name>]``;
- the values of password fields of the page the call acted on (``tools._mask_password_fields``), with
  ``[password]``, so a password a person typed in the viewer is not read back in a snapshot.

Images (screenshots) are pixels: they are not scrubbed. A password field shows dots; any other field shows
what it holds. Files the browser tools save to disk are not scrubbed either. See docs/secrets.md.
"""
from __future__ import annotations

import base64
import html
import json
import re
from typing import Any, Iterable
from urllib.parse import quote, quote_plus

from .. import config, vault

# What may sit between two characters of a value that is still "the same value": spaces, dots, dashes,
# underscores and slashes, as such or URL-encoded.
_SEP = r"(?:[\s.\-_/]|%2[dDeEfF]|%20|\+)?"
FLEX_MIN = 6       # values with at least this many letters and digits also match with separators
PASSWORD_LABEL = "[password]"
_SKIP_KEYS = {"data", "blob"}  # base64 of images, audio and binary resources


def label(name: str | None) -> str:
    return f"[secret:{name}]" if name else "[secret]"


def _patterns(value: str) -> list[re.Pattern]:
    """The ways ``value`` may show up in a tool result, most specific first."""
    exact = {value, quote(value, safe=""), quote_plus(value), json.dumps(value)[1:-1], html.escape(value),
             json.dumps(json.dumps(value))[3:-3]}
    exact = {v for v in exact if v}
    out = [re.compile("|".join(re.escape(v) for v in sorted(exact, key=len, reverse=True)), re.I)]
    if len(value) >= 6:
        b64 = {base64.b64encode(value.encode()).decode().rstrip("="),
               base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")}
        out.append(re.compile("|".join(re.escape(v) for v in sorted(b64, key=len, reverse=True))))
    chars = [c for c in value if c.isalnum()]
    if len(chars) >= FLEX_MIN:
        # No word boundaries on purpose: replacing a little too much is better than letting a value through.
        out.append(re.compile(_SEP.join(re.escape(c) for c in chars), re.I))
    return out


class Scrubber:
    """Replaces known values in tool results. ``secrets`` is ``[(label, value)]``."""

    def __init__(self, secrets: Iterable[tuple[str, str]] = ()):
        items = [(lab, v) for lab, v in secrets if isinstance(v, str) and len(v) >= vault.VALUE_MIN]
        # Longer values first: a secret that contains another is replaced whole.
        items.sort(key=lambda item: len(item[1]), reverse=True)
        self._rules = [(lab, pattern) for lab, v in items for pattern in _patterns(v)]

    def __bool__(self) -> bool:
        return bool(self._rules)

    def text(self, s: str) -> str:
        for lab, pattern in self._rules:
            if pattern.search(s):
                s = pattern.sub(lab, s)
        return s

    def found(self, s: str) -> bool:
        return any(pattern.search(s) for _, pattern in self._rules)

    def result(self, obj: Any) -> Any:
        """A copy of ``obj`` (a tool result, or any JSON value) with every string scrubbed. Base64 payloads
        (``data``, ``blob``) are left alone: they are images and files."""
        if not self._rules:
            return obj
        return self._walk(obj)

    def _walk(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, list):
            return [self._walk(v) for v in obj]
        if isinstance(obj, dict):
            return {k: (v if k in _SKIP_KEYS and isinstance(v, str) else self._walk(v)) for k, v in obj.items()}
        return obj


def for_scope(scope: frozenset | None) -> Scrubber:
    """The scrubber for a connection: the secrets of every box. Those of boxes out of the connection's reach
    (a box token) are replaced without their name."""
    items: list[tuple[str, str]] = []
    try:
        names = list(config.load().boxes)
    except Exception:  # noqa: BLE001 - a broken config must not let values through: read the vault dir
        names = [p.stem for p in vault.vault_dir().glob("*.json")]
    for box in names:
        visible = scope is None or box in scope
        items += [(label(name if visible else None), value) for name, value in vault.values(box)]
    return Scrubber(items)


def passwords(values: Iterable[str]) -> Scrubber:
    """A scrubber for the values of password fields seen on a page."""
    return Scrubber((PASSWORD_LABEL, v) for v in values if isinstance(v, str))
