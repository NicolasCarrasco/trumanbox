"""Box secrets: values the person stores per box and agents fill in by name, without ever seeing them.

A box secret is a name (``rut``, ``shop-password``), a value, and optionally the sites where it may be
filled in. The person writes them: ``trumanbox secret set`` (CLI, inside the container) or the panel's API
with the panel's session. Agents never write them: there is no MCP tool for it, and the HTTP routes refuse
the agent token. An agent sees only names and sites (``box_info``, ``box_secrets``) and fills a value with
``box_fill_secret``; every tool result is scrubbed of stored values on its way out (``trumanbox.mcp.scrub``).

Storage (docs/ARCHITECTURE.md, "Box secrets"): one file per box, ``<data>/vault/<box>.json``, in a
directory of mode 0700 owned by the user that runs the daemon, so the box's own Linux user (and its
Chromium) cannot read it. Names and sites are kept in clear; each value is encrypted with a key kept
apart, ``<data>/vault/key`` (or ``TRUMANBOX_VAULT_KEY_FILE``, to keep it off the data volume).

The cipher uses only the standard library, like the rest of TrumanBox: a keystream of HMAC-SHA256 blocks
in counter mode (HMAC as a PRF), and an HMAC-SHA256 tag over the box, name, sites, nonce and ciphertext
(encrypt-then-MAC). Moving an encrypted value to another box, name or site makes it fail to open.

Backends: ``backend()`` returns the store in use. Only ``local`` (this file) exists today; the interface
(``Backend``) is what a Bitwarden (``bw`` CLI) backend would implement later.
"""
from __future__ import annotations

import base64
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import re
import time
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from . import config

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")
VALUE_MIN = 4       # shorter values cannot be told apart from ordinary text when scrubbing results
VALUE_MAX = 1000
SITES_MAX = 10
SECRETS_MAX = 50    # per box
_VERSION = 1


class VaultError(ValueError):
    """A secret that cannot be stored, found or opened. The message never contains a value."""


# ---------------------------------------------------------------------- names and sites

def check_name(name: object) -> str:
    if not isinstance(name, str) or not NAME_RE.match(name.strip().lower()):
        raise VaultError("a secret's name is lowercase letters, digits, dots, dashes and underscores, "
                         "starting with a letter or digit, up to 40 characters")
    return name.strip().lower()


def normalize_site(site: str) -> str:
    """``https://Example.com/path`` -> ``https://example.com``; ``example.com`` -> ``https://example.com``;
    ``*.example.com`` -> ``https://*.example.com`` (any subdomain, and example.com itself)."""
    if not isinstance(site, str) or not site.strip():
        raise VaultError("a site is an origin such as https://app.example.com")
    raw = site.strip()
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlsplit(raw)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("https", "http") or not host or not re.fullmatch(r"(\*\.)?[a-z0-9.-]+", host):
        raise VaultError(f"{site!r} is not a site: use an origin such as https://app.example.com")
    try:
        port = parts.port
    except ValueError:
        raise VaultError(f"{site!r} has a port that is not a number") from None
    default = {"https": 443, "http": 80}[parts.scheme]
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != default else "")


def site_allows(sites: list[str], origin: str) -> bool:
    """Whether a secret limited to ``sites`` may be filled into a page of ``origin``.

    With sites: the origin must be one of them (``https://*.example.com`` also takes example.com and any
    subdomain, over https). Without sites: any https page, and http only on localhost; never an opaque
    origin (``null``: data: URLs, sandboxed frames)."""
    if not isinstance(origin, str) or origin in ("", "null"):
        return False
    try:
        origin = normalize_site(origin)
    except VaultError:
        return False
    if not sites:
        host = urlsplit(origin).hostname or ""
        return origin.startswith("https://") or host in ("localhost", "127.0.0.1", "::1")
    for site in sites:
        if site == origin:
            return True
        if "://*." in site:
            scheme, base = site.split("://*.", 1)
            o = urlsplit(origin)
            host_port = o.netloc.lower()
            if o.scheme == scheme and (host_port == base or host_port.endswith("." + base)):
                return True
    return False


# ---------------------------------------------------------------------- the cipher (stdlib only)

def _subkeys(master: bytes) -> tuple[bytes, bytes]:
    return (hmac.new(master, b"trumanbox vault v1 encrypt", hashlib.sha256).digest(),
            hmac.new(master, b"trumanbox vault v1 authenticate", hashlib.sha256).digest())


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:length])


def _aad(box: str, name: str, sites: list[str]) -> bytes:
    return json.dumps([box, name, sorted(sites)], separators=(",", ":")).encode()


def seal(master: bytes, plaintext: bytes, aad: bytes) -> str:
    enc, mac = _subkeys(master)
    nonce = os.urandom(16)
    ct = bytes(a ^ b for a, b in zip(plaintext, _keystream(enc, nonce, len(plaintext))))
    tag = hmac.new(mac, len(aad).to_bytes(4, "big") + aad + nonce + ct, hashlib.sha256).digest()
    return base64.b64encode(nonce + ct + tag).decode()


def unseal(master: bytes, sealed: str, aad: bytes) -> bytes:
    try:
        blob = base64.b64decode(sealed, validate=True)
    except (ValueError, TypeError):
        raise VaultError("a stored secret is damaged") from None
    if len(blob) < 48:
        raise VaultError("a stored secret is damaged")
    nonce, ct, tag = blob[:16], blob[16:-32], blob[-32:]
    enc, mac = _subkeys(master)
    want = hmac.new(mac, len(aad).to_bytes(4, "big") + aad + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        raise VaultError("a stored secret does not open with this key (wrong key, or the file was changed)")
    return bytes(a ^ b for a, b in zip(ct, _keystream(enc, nonce, len(ct))))


# ---------------------------------------------------------------------- files

def vault_dir() -> Path:
    return config.data_dir() / "vault"


def _private_dir() -> Path:
    d = vault_dir()
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def key_path() -> Path:
    return Path(os.environ["TRUMANBOX_VAULT_KEY_FILE"]) if os.environ.get("TRUMANBOX_VAULT_KEY_FILE") \
        else vault_dir() / "key"


def _write_private(p: Path, data: bytes) -> None:
    tmp = p.with_name(p.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(tmp, 0o600)
    tmp.replace(p)


def master_key(create: bool = False) -> bytes | None:
    """The key that opens every box's secrets. Made on the first ``set`` (``create``)."""
    p = key_path()
    try:
        raw = p.read_bytes().strip()
        try:
            key = base64.b64decode(raw, validate=True)
        except ValueError:
            raise VaultError(f"the vault key in {p} is not base64") from None
        if len(key) != 32:
            raise VaultError(f"the vault key in {p} is not 32 bytes")
        return key
    except FileNotFoundError:
        if not create:
            return None
    if not os.environ.get("TRUMANBOX_VAULT_KEY_FILE"):
        _private_dir()
    p.parent.mkdir(parents=True, exist_ok=True)
    key = os.urandom(32)
    # O_EXCL: two writers racing on the first secret must not end with two different keys
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return master_key()
    with os.fdopen(fd, "wb") as f:
        f.write(base64.b64encode(key) + b"\n")
    return key


def path(box_name: str) -> Path:
    return vault_dir() / f"{box_name}.json"


def _read(box_name: str) -> dict:
    try:
        data = json.loads(path(box_name).read_text())
    except FileNotFoundError:
        return {"v": _VERSION, "secrets": {}}
    except (OSError, ValueError):
        raise VaultError(f"the secrets file of box {box_name!r} cannot be read") from None
    if not isinstance(data, dict) or not isinstance(data.get("secrets"), dict):
        raise VaultError(f"the secrets file of box {box_name!r} is damaged")
    return data


@contextlib.contextmanager
def _locked(box_name: str):
    d = _private_dir()
    fd = os.open(d / ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        data = _read(box_name)
        yield data
        if data["secrets"]:
            _write_private(path(box_name), (json.dumps(data, indent=1) + "\n").encode())
        else:
            with contextlib.suppress(FileNotFoundError):
                path(box_name).unlink()
    finally:
        os.close(fd)


# ---------------------------------------------------------------------- the backend interface

class Backend(Protocol):
    """Where box secrets live. ``reveal`` is only ever called by the daemon, to type a value into a page
    or to scrub results: nothing it returns may reach an MCP client or a log."""

    name: str

    def list(self, box_name: str) -> list[dict]:
        """``[{"name", "sites", "created", "updated"}]``, never a value."""

    def reveal(self, box_name: str, name: str) -> str: ...

    def put(self, box_name: str, name: str, value: str, sites: list[str] | None = None) -> dict: ...

    def remove(self, box_name: str, name: str) -> bool: ...

    def forget_box(self, box_name: str) -> None: ...

    def values(self, box_name: str) -> list[tuple[str, str]]:
        """``[(name, value)]`` of the box, for the scrubber."""


class LocalVault:
    """The default backend: encrypted files in the data volume."""

    name = "local"

    def __init__(self) -> None:
        self._cache: dict[str, tuple[tuple, list[tuple[str, str]]]] = {}

    def list(self, box_name: str) -> list[dict]:
        out = []
        for name, entry in sorted(_read(box_name)["secrets"].items()):
            if isinstance(entry, dict):
                out.append({"name": name, "sites": list(entry.get("sites") or []),
                            "created": entry.get("created"), "updated": entry.get("updated")})
        return out

    def _open(self, box_name: str, name: str, entry: dict, key: bytes) -> str:
        sites = list(entry.get("sites") or [])
        return unseal(key, str(entry.get("value") or ""), _aad(box_name, name, sites)).decode("utf-8")

    def reveal(self, box_name: str, name: str) -> str:
        entry = _read(box_name)["secrets"].get(name)
        if not isinstance(entry, dict):
            raise VaultError(f"box {box_name!r} has no secret named {name!r}")
        key = master_key()
        if key is None:
            raise VaultError("the vault key is missing: the secrets cannot be opened")
        return self._open(box_name, name, entry, key)

    def put(self, box_name: str, name: str, value: str, sites: list[str] | None = None) -> dict:
        name = check_name(name)
        if not isinstance(value, str) or not VALUE_MIN <= len(value) <= VALUE_MAX:
            raise VaultError(f"a secret's value has from {VALUE_MIN} to {VALUE_MAX} characters")
        if "\n" in value or "\r" in value:
            raise VaultError("a secret's value is one line")
        sites = sorted({normalize_site(s) for s in (sites or [])})
        if len(sites) > SITES_MAX:
            raise VaultError(f"at most {SITES_MAX} sites per secret")
        key = master_key(create=True)
        now = int(time.time())
        with _locked(box_name) as data:
            secrets = data["secrets"]
            if name not in secrets and len(secrets) >= SECRETS_MAX:
                raise VaultError(f"a box holds at most {SECRETS_MAX} secrets")
            old = secrets.get(name) if isinstance(secrets.get(name), dict) else {}
            secrets[name] = {"sites": sites, "created": old.get("created") or now, "updated": now,
                             "value": seal(key, value.encode("utf-8"), _aad(box_name, name, sites))}
            data["v"] = _VERSION
        self._cache.pop(box_name, None)
        return {"name": name, "sites": sites, "created": secrets[name]["created"], "updated": now}

    def remove(self, box_name: str, name: str) -> bool:
        with _locked(box_name) as data:
            gone = data["secrets"].pop(name, None) is not None
        self._cache.pop(box_name, None)
        return gone

    def forget_box(self, box_name: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            path(box_name).unlink()
        self._cache.pop(box_name, None)

    def values(self, box_name: str) -> list[tuple[str, str]]:
        p = path(box_name)
        try:
            st = p.stat()
        except FileNotFoundError:
            self._cache.pop(box_name, None)
            return []
        stamp = (str(p), st.st_mtime_ns, st.st_size, st.st_ino)
        cached = self._cache.get(box_name)
        if cached and cached[0] == stamp:
            return cached[1]
        key = master_key()
        out: list[tuple[str, str]] = []
        if key is not None:
            for name, entry in _read(box_name)["secrets"].items():
                if isinstance(entry, dict):
                    try:
                        out.append((name, self._open(box_name, name, entry, key)))
                    except (VaultError, UnicodeDecodeError):
                        continue  # a value that does not open cannot be typed either
        self._cache[box_name] = (stamp, out)
        return out


_BACKENDS = {"local": LocalVault}
_backend: Backend | None = None


def backend() -> Backend:
    """The store in use (``TRUMANBOX_VAULT_BACKEND``, default ``local``)."""
    global _backend
    wanted = os.environ.get("TRUMANBOX_VAULT_BACKEND", "local").strip().lower() or "local"
    if _backend is None or _backend.name != wanted:
        if wanted not in _BACKENDS:
            raise VaultError(f"unknown secrets backend {wanted!r}: only 'local' exists (see docs/secrets.md)")
        _backend = _BACKENDS[wanted]()
    return _backend


# Short names for the rest of TrumanBox.

def names(box_name: str) -> list[dict]:
    """Names and sites of a box's secrets, for agents and the panel. Never fails: [] when unreadable."""
    try:
        return [{"name": s["name"], "sites": s["sites"]} for s in backend().list(box_name)]
    except VaultError:
        return []


def values(box_name: str) -> list[tuple[str, str]]:
    try:
        return backend().values(box_name)
    except VaultError:
        return []
