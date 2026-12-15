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

A secret is either **stored** (its value encrypted here) or **linked** (experimental): only a command that
prints the value from the person's own vault (1Password, Bitwarden, pass...), run by the daemon when it is
filled; see "linked secrets" below. Every secret names its sites, or says ``any_site`` explicitly.

Backends: ``backend()`` returns the store in use. Only ``local`` (this file) exists; the interface
(``Backend``) is what another store would implement.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import fcntl
import hashlib
import hmac
import json
import logging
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


def site_allows(sites: list[str], origin: str, any_site: bool = False) -> bool:
    """Whether a secret limited to ``sites`` may be filled into a page of ``origin``.

    With sites: the origin must be one of them (``https://*.example.com`` also takes example.com and any
    subdomain, over https). With ``any_site`` (which the person must ask for): any https page, and http only
    on localhost. Never an opaque origin (``null``: data: URLs, sandboxed frames), and never without either."""
    if not isinstance(origin, str) or origin in ("", "null"):
        return False
    try:
        origin = normalize_site(origin)
    except VaultError:
        return False
    if not sites:
        if not any_site:
            return False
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


def _aad(box: str, name: str, sites: list[str], any_site: bool = False) -> bytes:
    return json.dumps([box, name, sorted(sites)] + (["any_site"] if any_site else []),
                      separators=(",", ":")).encode()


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
    """The key that opens every box's secrets. Made on the first ``set`` (``create``).

    With a passphrase (``passphrase_mode``) it is only in this process's memory, after ``unlock``: None while
    locked, or VaultLocked when the caller wants to write (``create``)."""
    if passphrase_mode():
        key = _unlocked["key"]
        if key is None and create:
            raise VaultLocked(LOCKED_MESSAGE)
        return key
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


# ---------------------------------------------------------------------- optional passphrase
#
# By default the key is a random file next to the secrets (or TRUMANBOX_VAULT_KEY_FILE) and the vault opens on
# its own. With a passphrase (``trumanbox secret passphrase set``) that same random data key is kept only
# wrapped: encrypted with a key derived from the passphrase (scrypt, or PBKDF2-SHA256 where Python has no
# scrypt), in ``_key.json`` beside where the key file was, and the key file is deleted. The passphrase is the
# person's own and has nothing to do with the panel's admin password. Changing it re-wraps the data key; no
# secret is encrypted again.
#
# In that mode the vault is locked whenever the daemon starts: the data key lives only in the daemon's memory,
# after the person unlocks it (panel, or ``trumanbox secret unlock``), and an optional auto-lock forgets it
# after N minutes without a fill or a change. Linked secrets keep working while locked: they hold no value
# here, and their tamper check uses a separate random key kept in clear in _key.json.

PASSPHRASE_MIN = 8
LOCKED_MESSAGE = ("the box secrets are locked: the person unlocks them in the TrumanBox panel or with "
                  "`trumanbox secret unlock`")
_WRAP_AAD = b"trumanbox-vault-data-key-v1"
_unlocked: dict = {"key": None, "used": 0.0}


class VaultLocked(VaultError):
    """The vault has a passphrase and nobody unlocked it since the daemon started (or it locked itself)."""


def wrapped_path() -> Path:
    k = key_path()
    return k.with_name("_" + k.stem + ".json")  # "_": never the file of a box (names start with a letter)


def passphrase_mode() -> bool:
    return wrapped_path().exists()


def _read_wrapped() -> dict:
    try:
        meta = json.loads(wrapped_path().read_text())
    except (OSError, ValueError):
        raise VaultError(f"the wrapped vault key in {wrapped_path()} cannot be read") from None
    if not isinstance(meta, dict) or not isinstance(meta.get("wrapped"), str):
        raise VaultError(f"the wrapped vault key in {wrapped_path()} is damaged")
    return meta


def _new_kdf() -> dict:
    salt = base64.b64encode(os.urandom(16)).decode()
    if hasattr(hashlib, "scrypt"):
        return {"kdf": "scrypt", "n": 2 ** 15, "r": 8, "p": 1, "salt": salt}
    return {"kdf": "pbkdf2-sha256", "iterations": 600_000, "salt": salt}


def _derive(passphrase: str, meta: dict) -> bytes:
    salt = base64.b64decode(meta["salt"])
    secret = passphrase.encode("utf-8")
    if meta.get("kdf") == "scrypt":
        return hashlib.scrypt(secret, salt=salt, n=int(meta["n"]), r=int(meta["r"]), p=int(meta["p"]),
                              maxmem=128 * 1024 * 1024, dklen=32)
    if meta.get("kdf") == "pbkdf2-sha256":
        return hashlib.pbkdf2_hmac("sha256", secret, salt, int(meta["iterations"]), 32)
    raise VaultError(f"unknown key derivation {meta.get('kdf')!r} in {wrapped_path()}")


def _unwrap(passphrase: str) -> bytes:
    meta = _read_wrapped()
    if not isinstance(passphrase, str) or not passphrase:
        raise VaultError("type the vault passphrase")
    try:
        key = unseal(_derive(passphrase, meta), meta["wrapped"], _WRAP_AAD)
    except VaultError:
        raise VaultError("wrong passphrase") from None
    if len(key) != 32:
        raise VaultError(f"the wrapped vault key in {wrapped_path()} is damaged")
    return key


def _write_wrapped(meta: dict) -> None:
    wrapped_path().parent.mkdir(parents=True, exist_ok=True)
    _write_private(wrapped_path(), (json.dumps(meta, indent=1) + "\n").encode())


def link_key(create: bool = False) -> bytes:
    """The key of linked secrets' tamper check: the data key without a passphrase, a key of its own with one
    (so links work while the vault is locked)."""
    if passphrase_mode():
        try:
            return base64.b64decode(_read_wrapped()["link_key"], validate=True)
        except (KeyError, ValueError, TypeError):
            raise VaultError(f"the link key in {wrapped_path()} is damaged") from None
    key = master_key(create=create)
    if key is None:
        raise VaultError("the vault key is missing: the secrets cannot be opened")
    return key


def _box_files() -> list[str]:
    d = vault_dir()
    return sorted(p.stem for p in d.glob("*.json") if not p.name.startswith("_")) if d.is_dir() else []


def _remac_links(old: bytes, new: bytes) -> None:
    """Sign every linked secret with ``new``; a link whose signature does not hold under ``old`` stays as it is."""
    for box in _box_files():
        with _locked(box) as data:
            for name, entry in data["secrets"].items():
                if isinstance(entry, dict) and entry.get("kind") == "linked" and hmac.compare_digest(
                        str(entry.get("mac") or ""), _link_mac(old, box, name, entry)):
                    entry["mac"] = _link_mac(new, box, name, entry)


def set_passphrase(new: str, current: str | None = None) -> None:
    """Protect the vault with a passphrase, or change it (``current`` is the old one). Re-wraps the data key."""
    if not isinstance(new, str) or len(new) < PASSPHRASE_MIN:
        raise VaultError(f"the passphrase needs at least {PASSPHRASE_MIN} characters")
    first = not passphrase_mode()
    if first:
        data_key = master_key(create=True)
        old_meta: dict = {}
    else:
        data_key = _unwrap(current or "")
        old_meta = _read_wrapped()
    kdf = _new_kdf()
    meta = {"v": 1, **kdf, "wrapped": seal(_derive(new, kdf), data_key, _WRAP_AAD),
            "link_key": old_meta.get("link_key") or base64.b64encode(os.urandom(32)).decode(),
            "auto_lock_minutes": int(old_meta.get("auto_lock_minutes") or 0)}
    _write_wrapped(meta)
    if first:
        _remac_links(data_key, base64.b64decode(meta["link_key"]))
        with contextlib.suppress(FileNotFoundError):
            key_path().unlink()  # from now on the volume alone does not open the secrets
    _unlocked.update(key=None, used=0.0)


def remove_passphrase(current: str) -> None:
    """Back to a key file that opens on its own. Needs the passphrase."""
    if not passphrase_mode():
        raise VaultError("the vault has no passphrase")
    data_key = _unwrap(current)
    old_link = link_key()
    p = key_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    _write_private(p, base64.b64encode(data_key) + b"\n")
    wrapped = _read_wrapped()
    wrapped_path().unlink()
    try:
        _remac_links(old_link, data_key)
    except Exception:
        _write_wrapped(wrapped)  # links not moved: keep the passphrase rather than half of each
        raise
    _unlocked.update(key=None, used=0.0)


def unlock(passphrase: str) -> dict:
    """Open the vault for this process until it locks again (``lock``, auto-lock, or a restart)."""
    if not passphrase_mode():
        raise VaultError("the vault has no passphrase: it is always open")
    key = _unwrap(passphrase)
    _unlocked.update(key=key, used=time.time())
    with contextlib.suppress(VaultError):
        for box in _box_files():  # the scrubber learns the values now, so it keeps hiding them once locked
            backend().values(box)
    return status()


def lock() -> None:
    """Lock the stored secrets, and forget the session keys held for linked secrets (``set_link_env``)."""
    _unlocked.update(key=None, used=0.0)
    _link_env.clear()


def touch_unlocked() -> None:
    """A fill or a change counts as use: auto-lock counts idle time from here."""
    if _unlocked["key"] is not None:
        _unlocked["used"] = time.time()


def set_auto_lock(minutes: int) -> dict:
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 0 <= minutes <= 7 * 24 * 60:
        raise VaultError("auto_lock_minutes is a whole number of minutes, from 0 (never) to 10080")
    if not passphrase_mode():
        raise VaultError("the vault has no passphrase: there is nothing to lock")
    meta = _read_wrapped()
    meta["auto_lock_minutes"] = minutes
    _write_wrapped(meta)
    return status()


def status() -> dict:
    """``{passphrase, locked, auto_lock_minutes, locks_at}``: what the panel shows. Never a key."""
    if not passphrase_mode():
        return {"passphrase": False, "locked": False, "auto_lock_minutes": 0, "locks_at": None,
                "link_env": link_env_names()}
    from . import settings
    fixed = settings.get("vault.auto_lock_minutes")  # settings.json or the environment win over the panel's choice
    try:
        minutes = int(_read_wrapped().get("auto_lock_minutes") or 0) if fixed is None else int(fixed)
    except VaultError:
        minutes = 0
    open_ = _unlocked["key"] is not None
    return {"passphrase": True, "locked": not open_, "auto_lock_minutes": minutes, "auto_lock_fixed": fixed is not None,
            "locks_at": int(_unlocked["used"] + minutes * 60) if open_ and minutes else None,
            "link_env": link_env_names()}


def auto_lock_check() -> bool:
    """Lock the vault when it has been unused past its auto-lock. True when it locked now."""
    if _unlocked["key"] is None or not passphrase_mode():
        return False
    at = status()["locks_at"]
    if at is not None and time.time() >= at:
        lock()
        return True
    return False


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


# ---------------------------------------------------------------------- linked secrets: bring your own vault
#
# A linked secret stores no value: only a command that prints it (``op read ...``, ``bw get password ...``,
# ``pass show ...``). The daemon runs it when an agent fills the secret, as the daemon's own user, never as the
# box's user and never through MCP; only the person creates links (``trumanbox secret link``, CLI only: a link
# runs a command, so the panel's API does not make them). The value lives in memory, for typing and for the
# scrubber, for LINK_TTL_S after it was last filled or last found in a result; it is never written to disk.

LINK_TIMEOUT_S = float(os.environ.get("TRUMANBOX_VAULT_LINK_TIMEOUT_S", "15"))
LINK_TTL_S = float(os.environ.get("TRUMANBOX_VAULT_LINK_TTL_S", "600"))
_BASE_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "USER", "LOGNAME", "TMPDIR")
_linked: dict[tuple[str, str], tuple[str, float]] = {}  # (box, name) -> (value, expires at, monotonic)


class VaultUnavailable(VaultError):
    """A linked secret's command could not give the value. The message says why without any output.
    ``locked``: the person's vault is locked or signed out (only the person can fix that)."""

    def __init__(self, message: str, locked: bool = False) -> None:
        super().__init__(message)
        self.locked = locked


# Session keys for linked secrets, held in the daemon's memory only (``trumanbox secret env set``): a password
# manager's CLI that must be unlocked (Bitwarden's ``BW_SESSION``) gets its key here instead of from a file on
# disk. Gone on restart, ``trumanbox secret lock`` or auto-lock: the commands then fail as "locked" and the agent
# asks the person to unlock again. Names must say what they hold (SESSION, TOKEN, PASSWORD or SECRET in them),
# so no one can set PATH, LD_PRELOAD or NODE_OPTIONS for commands TrumanBox runs as its own user.
_link_env: dict[str, str] = {}
LINK_ENV_NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9_]{0,63}$")
_LINK_ENV_WORDS = ("SESSION", "TOKEN", "PASSWORD", "SECRET")
# What a vault's CLI says on standard error when it needs the person (matched, never repeated).
_LOCKED_HINTS = (b"vault is locked", b"not logged in", b"master password", b"session expired",
                 b"you are not signed in", b"not currently signed in", b"account is not signed in")


def check_link_env_name(name: object) -> str:
    if not isinstance(name, str) or not LINK_ENV_NAME_RE.match(name) \
            or not any(word in name for word in _LINK_ENV_WORDS):
        raise VaultError("the name starts with a capital and says what it holds: it contains SESSION, TOKEN, PASSWORD or "
                         "SECRET (such as BW_SESSION)")
    return name


def set_link_env(name: str, value: str) -> None:
    check_link_env_name(name)
    if not isinstance(value, str) or not value or len(value) > 4096 or any(c in value for c in "\r\n\0"):
        raise VaultError("the value is one line of text, up to 4096 characters")
    _link_env[name] = value


def clear_link_env(name: str | None = None) -> list[str]:
    gone = [k for k in _link_env if name in (None, k)]
    for k in gone:
        del _link_env[k]
    return gone


def link_env_names() -> list[str]:
    return sorted(_link_env)


def default_env_file() -> Path | None:
    if os.environ.get("TRUMANBOX_VAULT_ENV_FILE"):
        return Path(os.environ["TRUMANBOX_VAULT_ENV_FILE"])
    p = vault_dir() / "env"
    return p if p.exists() else None


def read_env_file(p: Path) -> dict[str, str]:
    """``KEY=value`` lines (``export`` and quotes allowed, ``#`` comments) of a file only the daemon's user may
    read. Errors never quote the file's contents."""
    try:
        st = p.stat()
    except FileNotFoundError:
        raise VaultUnavailable(f"the environment file {p} does not exist") from None
    if st.st_mode & 0o077 or st.st_uid != os.getuid():
        raise VaultUnavailable(f"the environment file {p} must belong to the user that runs TrumanBox and be "
                               f"readable by it alone (chmod 600)")
    env: dict[str, str] = {}
    for n, line in enumerate(p.read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise VaultUnavailable(f"line {n} of {p} is not KEY=value")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        env[key] = value
    return env


def command_env(env_file: str | None = None, interactive: bool = False) -> dict[str, str]:
    """The environment of a linked secret's command: a minimal one (``PATH``, ``HOME``, ``LANG``...) plus the env
    file (``env_file``, or the default one). Without ``interactive``, a Bitwarden CLI that is locked says so
    instead of prompting for the master password on a closed standard input."""
    env = {k: os.environ[k] for k in _BASE_ENV if k in os.environ}
    env.setdefault("HOME", os.path.expanduser("~"))
    env.setdefault("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")
    if not interactive:
        env["BW_NOINTERACTION"] = "true"
    path = Path(env_file) if env_file else default_env_file()
    if path is not None:
        env.update(read_env_file(path))
    return env


def bitwarden_command(item: str, field: str = "password") -> list[str]:
    """``--bitwarden ITEM``: sync first (the CLI never does on its own, so a changed password would be typed
    stale), then print one field of the item. A sync that fails or takes over 8 s (a server that does not answer
    hangs it for minutes) falls back to the local copy. Run with a shell."""
    import shlex

    if field not in ("password", "username", "totp"):
        raise VaultError("the Bitwarden field is password, username or totp")
    if not item or not item.strip() or any(c in item for c in "\r\n\0"):
        raise VaultError("name the Bitwarden item by its id (or a search that finds only it)")
    return [f"timeout 8 bw sync >/dev/null 2>&1; exec bw get {field} {shlex.quote(item)}"]


def _link_aad(box: str, name: str, entry: dict) -> bytes:
    return json.dumps([box, name, "link", sorted(entry.get("sites") or []), bool(entry.get("any_site")),
                       entry.get("command"), bool(entry.get("shell")), entry.get("env_file"),
                       entry.get("json_field")], separators=(",", ":")).encode()


def _link_mac(key: bytes, box: str, name: str, entry: dict) -> str:
    return hmac.new(_subkeys(key)[1], b"link" + _link_aad(box, name, entry), hashlib.sha256).hexdigest()


def run_link(entry: dict) -> str:
    """Run a linked secret's command and return the value it prints. Sync: the daemon calls it in a thread.

    No shell unless the link asked for one; standard input closed; at most LINK_TIMEOUT_S. The value is standard
    output without one final newline, or one field of it as JSON (``json_field``, dotted). Standard error is only
    matched against a few words meaning "locked"; nothing of either output is ever put in an error. The command
    gets a minimal environment, then the env file, then the session keys held in memory (``set_link_env``)."""
    import subprocess

    command = entry.get("command")
    if not isinstance(command, list) or not command or not all(isinstance(a, str) for a in command):
        raise VaultUnavailable("the link has no command")
    argv = ["/bin/sh", "-c", command[0]] if entry.get("shell") else command
    env = command_env(entry.get("env_file"))
    env.update(_link_env)
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=env, timeout=LINK_TIMEOUT_S, check=False)
    except FileNotFoundError:
        raise VaultUnavailable(f"the command {argv[0]!r} is not installed in the container") from None
    except subprocess.TimeoutExpired:
        raise VaultUnavailable(f"the command did not answer within {LINK_TIMEOUT_S:.0f} s") from None
    except OSError as e:
        raise VaultUnavailable(f"the command could not run ({e.strerror})") from None
    # Standard error is only searched for a few fixed words that mean "locked" (never kept or repeated).
    locked = any(hint in done.stderr[-4096:].lower() for hint in _LOCKED_HINTS)
    if done.returncode != 0 or (locked and not done.stdout.strip()):
        if locked:
            raise VaultUnavailable("the person's password manager is locked or signed out", locked=True)
        if done.returncode == 127:  # the shell's "command not found" (Bitwarden preset, --shell links)
            raise VaultUnavailable("the command was not found in the container (exit status 127): install its "
                                   "CLI there first, see docs/secrets.md")
        raise VaultUnavailable(f"the command failed (exit status {done.returncode})")
    try:
        out = done.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise VaultUnavailable("the command did not print text") from None
    if out.endswith("\n"):
        out = out[:-1]
    if out.endswith("\r"):
        out = out[:-1]
    field = entry.get("json_field")
    if field:
        try:
            doc = json.loads(out)
            for part in str(field).split("."):
                doc = doc[int(part)] if isinstance(doc, list) else doc[part]
        except (ValueError, KeyError, IndexError, TypeError):
            raise VaultUnavailable(f"the command's output has no JSON field {field!r}") from None
        if not isinstance(doc, str):
            raise VaultUnavailable(f"the JSON field {field!r} is not a text")
        out = doc
    if not VALUE_MIN <= len(out) <= VALUE_MAX or "\n" in out or "\r" in out:
        raise VaultUnavailable(f"the command printed no usable value (one line of {VALUE_MIN} to {VALUE_MAX} "
                               f"characters is expected)")
    return out


def remember_linked(box: str, name: str, value: str) -> None:
    _linked[(box, name)] = (value, time.monotonic() + LINK_TTL_S)


def linked_values(box: str) -> list[tuple[str, str]]:
    now = time.monotonic()
    for key in [k for k, (_, until) in _linked.items() if until <= now]:
        _linked.pop(key, None)
    return [(name, v) for (b, name), (v, _) in _linked.items() if b == box]


_prefetched: dict[str, float] = {}  # box -> monotonic time its linked secrets were last fetched ahead


async def prefetch_linked(box_name: str) -> None:
    """Fetch a box's linked secrets ahead, at most once per ``LINK_TTL_S``, so the scrubber knows their values
    before any page of that box could show one (not only after the first fill). A command that fails is
    logged and left for the fill to report: the call goes on."""
    now = time.monotonic()
    last = _prefetched.get(box_name)
    if last is not None and now - last < LINK_TTL_S:
        return
    _prefetched[box_name] = now
    try:
        items = backend().list(box_name)
    except VaultError:
        return
    held = {name for name, _ in linked_values(box_name)}
    for item in items:
        if item.get("kind") != "linked" or item.get("name") in held:
            continue
        try:
            await asyncio.to_thread(backend().reveal, box_name, item["name"])
        except Exception as e:  # noqa: BLE001 - VaultError, VaultUnavailable, anything: never break the call
            logging.getLogger(__name__).info("%s: linked secret %r not fetched ahead: %s", box_name,
                                             item.get("name"), e)


def still_needed(box: str, name: str) -> None:
    """The scrubber found a linked value in a result: the page still shows it, so keep it a while longer."""
    item = _linked.get((box, name))
    if item is not None:
        _linked[(box, name)] = (item[0], time.monotonic() + LINK_TTL_S)


def forget_linked(box: str, name: str | None = None) -> None:
    for key in [k for k in _linked if k[0] == box and name in (None, k[1])]:
        _linked.pop(key, None)


# ---------------------------------------------------------------------- the backend interface

class Backend(Protocol):
    """Where box secrets live. ``reveal`` is only ever called by the daemon, to type a value into a page
    or to scrub results: nothing it returns may reach an MCP client or a log."""

    name: str

    def list(self, box_name: str) -> list[dict]:
        """``[{"name", "kind", "sites", "any_site", "created", "updated"}]`` (links add ``command``), never a value."""

    def reveal(self, box_name: str, name: str) -> str: ...

    def put(self, box_name: str, name: str, value: str, sites: list[str] | None = None,
            any_site: bool = False) -> dict: ...

    def remove(self, box_name: str, name: str) -> bool: ...

    def forget_box(self, box_name: str) -> None: ...

    def values(self, box_name: str) -> list[tuple[str, str]]:
        """``[(name, value)]`` of the box's stored secrets, for the scrubber."""


def _sites(sites, any_site: bool) -> list[str]:
    sites = sorted({normalize_site(s) for s in (sites or [])})
    if len(sites) > SITES_MAX:
        raise VaultError(f"at most {SITES_MAX} sites per secret")
    if not sites and not any_site:
        raise VaultError("say where the secret may be filled in: --site https://... (or, knowingly, --any-site: "
                         "any https page)")
    if sites and any_site:
        raise VaultError("give sites or any_site, not both")
    return sites


class LocalVault:
    """The default backend: encrypted files in the data volume, and links to the person's own vault."""

    name = "local"

    def __init__(self) -> None:
        self._cache: dict[str, tuple[tuple, list[tuple[str, str]]]] = {}

    def list(self, box_name: str) -> list[dict]:
        out = []
        for name, entry in sorted(_read(box_name)["secrets"].items()):
            if isinstance(entry, dict):
                item = {"name": name, "kind": "linked" if entry.get("kind") == "linked" else "stored",
                        "sites": list(entry.get("sites") or []), "any_site": bool(entry.get("any_site")),
                        "created": entry.get("created"), "updated": entry.get("updated")}
                if item["kind"] == "linked":
                    item.update(command=entry.get("command"), shell=bool(entry.get("shell")),
                                env_file=entry.get("env_file"), json_field=entry.get("json_field"))
                out.append(item)
        return out

    def entry(self, box_name: str, name: str) -> dict:
        entry = _read(box_name)["secrets"].get(name)
        if not isinstance(entry, dict):
            raise VaultError(f"box {box_name!r} has no secret named {name!r}")
        return entry

    def _open(self, box_name: str, name: str, entry: dict, key: bytes) -> str:
        sites = list(entry.get("sites") or [])
        return unseal(key, str(entry.get("value") or ""),
                      _aad(box_name, name, sites, bool(entry.get("any_site")))).decode("utf-8")

    def _key(self) -> bytes:
        key = master_key()
        if key is None:
            if passphrase_mode():
                raise VaultLocked(LOCKED_MESSAGE)
            raise VaultError("the vault key is missing: the secrets cannot be opened")
        return key

    def checked_link(self, box_name: str, name: str) -> dict:
        """A linked secret's entry, after checking nobody edited it (it names a command the daemon runs)."""
        entry = self.entry(box_name, name)
        if entry.get("kind") != "linked":
            raise VaultError(f"secret {name!r} is not linked")
        if not hmac.compare_digest(str(entry.get("mac") or ""), _link_mac(link_key(), box_name, name, entry)):
            raise VaultError(f"the link of secret {name!r} was changed outside TrumanBox: link it again")
        return entry

    def reveal(self, box_name: str, name: str) -> str:
        """The value of a stored secret, or of a linked one (running its command). Sync."""
        entry = self.entry(box_name, name)
        if entry.get("kind") == "linked":
            value = run_link(self.checked_link(box_name, name))
            remember_linked(box_name, name, value)
            return value
        value = self._open(box_name, name, entry, self._key())
        touch_unlocked()
        return value

    def put(self, box_name: str, name: str, value: str, sites: list[str] | None = None,
            any_site: bool = False) -> dict:
        name = check_name(name)
        if not isinstance(value, str) or not VALUE_MIN <= len(value) <= VALUE_MAX:
            raise VaultError(f"a secret's value has from {VALUE_MIN} to {VALUE_MAX} characters")
        if "\n" in value or "\r" in value:
            raise VaultError("a secret's value is one line")
        sites = _sites(sites, any_site)
        key = master_key(create=True)
        touch_unlocked()
        entry = {"kind": "stored", "sites": sites, "any_site": bool(any_site),
                 "value": seal(key, value.encode("utf-8"), _aad(box_name, name, sites, bool(any_site)))}
        return self._save(box_name, name, entry)

    def link(self, box_name: str, name: str, command: list[str], sites: list[str] | None = None,
             any_site: bool = False, shell: bool = False, env_file: str | None = None,
             json_field: str | None = None) -> dict:
        """Store a reference to the person's own vault: a command that prints the value. Never a value."""
        name = check_name(name)
        if not isinstance(command, list) or not command or not all(isinstance(a, str) and a for a in command):
            raise VaultError("a link needs a command, e.g. --from \"pass show web/shop\"")
        if shell and len(command) != 1:
            raise VaultError("with a shell, the command is one string")
        if env_file is not None:
            env_file = str(Path(env_file).resolve())
        if json_field is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", json_field):
            raise VaultError("json_field is a field name, or a dotted path such as data.value")
        sites = _sites(sites, any_site)
        key = link_key(create=True)
        entry = {"kind": "linked", "sites": sites, "any_site": bool(any_site), "command": command,
                 "shell": bool(shell), "env_file": env_file, "json_field": json_field}
        entry["mac"] = _link_mac(key, box_name, name, entry)
        forget_linked(box_name, name)
        return self._save(box_name, name, entry)

    def _save(self, box_name: str, name: str, entry: dict) -> dict:
        now = int(time.time())
        with _locked(box_name) as data:
            secrets = data["secrets"]
            if name not in secrets and len(secrets) >= SECRETS_MAX:
                raise VaultError(f"a box holds at most {SECRETS_MAX} secrets")
            old = secrets.get(name) if isinstance(secrets.get(name), dict) else {}
            entry.update(created=old.get("created") or now, updated=now)
            secrets[name] = entry
            data["v"] = _VERSION
        self._cache.pop(box_name, None)
        with contextlib.suppress(OSError):
            drop_request(box_name, name)  # an agent asked for it (box_request_secret): it is answered now
        return next(x for x in self.list(box_name) if x["name"] == name)

    def restore(self, box_name: str, name: str, entry: dict | None) -> None:
        """Put back an entry exactly as ``entry(...)`` returned it (None: remove it). For undoing a change
        that failed its check, such as a re-link whose vault is locked."""
        if entry is None:
            self.remove(box_name, name)
            return
        with _locked(box_name) as data:
            data["secrets"][name] = dict(entry)
        self._cache.pop(box_name, None)
        forget_linked(box_name, name)

    def remove(self, box_name: str, name: str) -> bool:
        with _locked(box_name) as data:
            gone = data["secrets"].pop(name, None) is not None
        self._cache.pop(box_name, None)
        forget_linked(box_name, name)
        return gone

    def forget_box(self, box_name: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            path(box_name).unlink()
        self._cache.pop(box_name, None)
        forget_linked(box_name)
        with contextlib.suppress(OSError):
            drop_request(box_name)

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
        if key is None:  # locked (or no key): keep hiding what was known when it was open (memory only)
            return cached[1] if cached else []
        out: list[tuple[str, str]] = []
        if key is not None:
            for name, entry in _read(box_name)["secrets"].items():
                if isinstance(entry, dict) and entry.get("kind") != "linked":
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
    """What agents may see of a box's secrets: name, kind and sites. Never fails: [] when unreadable."""
    try:
        return [{"name": s["name"], "kind": s.get("kind", "stored"), "sites": s["sites"],
                 **({"any_site": True} if s.get("any_site") else {})} for s in backend().list(box_name)]
    except VaultError:
        return []


def values(box_name: str) -> list[tuple[str, str]]:
    """Every value of the box the daemon knows right now: stored ones, and linked ones still in memory."""
    try:
        stored = backend().values(box_name)
    except VaultError:
        stored = []
    return stored + linked_values(box_name)


async def reveal_for_fill(box_name: str, name: str) -> str:
    """The value to type: a stored one, or a linked one fetched now (in a thread: the command may take seconds)."""
    return await asyncio.to_thread(backend().reveal, box_name, name)


# ---------------------------------------------------------------------- requests: an agent asks for a secret
#
# An agent that needs a value nobody stored yet (a password, an ID number) does not ask for it in the chat: it
# calls ``box_request_secret``, which records the request here and answers with a link to the panel's form,
# prefilled with the box, the name and the site. The person types the value there, signed in to the panel.
# A request holds no value, only what the form needs and the agent's note; storing that secret clears it.
# One file for the whole installation, ``<data>/vault/_requests.json`` (box names start with a letter, so it
# never collides with a box's file), in the same private directory.

REQUESTS_MAX = 20
REQUEST_TTL_S = 24 * 3600  # an old request with no context looks suspicious: it goes after a day
NOTE_MAX = 200


def _requests_path() -> Path:
    return vault_dir() / "_requests.json"


@contextlib.contextmanager
def _requests_locked():
    d = _private_dir()
    fd = os.open(d / ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            data = json.loads(_requests_path().read_text())
        except (OSError, ValueError):
            data = []
        now = time.time()
        items = [r for r in data if isinstance(r, dict) and now - float(r.get("created") or 0) < REQUEST_TTL_S] \
            if isinstance(data, list) else []
        yield items
        if items:
            _write_private(_requests_path(), (json.dumps(items, indent=1) + "\n").encode())
        else:
            with contextlib.suppress(FileNotFoundError):
                _requests_path().unlink()
    finally:
        os.close(fd)


def request_secret(box_name: str, name: str, site: str, note: str = "") -> dict:
    """Record (or refresh) an agent's request for secret ``name`` of a box, for ``site``. No value involved."""
    name = check_name(name)
    if not isinstance(site, str) or not site.strip():
        raise VaultError("site is the page's origin where the secret goes, such as https://app.example.com")
    site = normalize_site(site)
    note = " ".join(str(note or "").split())
    if len(note) > NOTE_MAX:
        raise VaultError(f"note has at most {NOTE_MAX} characters")
    item = {"box": box_name, "name": name, "site": site, "note": note, "created": int(time.time())}
    with _requests_locked() as items:
        items[:] = [r for r in items if (r.get("box"), r.get("name")) != (box_name, name)]
        items.append(item)
        del items[:-REQUESTS_MAX]
    return dict(item)


def requests(box_name: str | None = None) -> list[dict]:
    """Open requests, oldest first; only one box's with ``box_name``. Never fails: [] when unreadable."""
    try:
        if not _requests_path().exists():
            return []
        with _requests_locked() as items:
            found = [dict(r) for r in items]
    except OSError:
        return []
    return [r for r in found if box_name is None or r.get("box") == box_name]


def drop_request(box_name: str, name: str | None = None) -> bool:
    """Forget a box's request for ``name`` (every request of the box without it). True when one was there."""
    if not _requests_path().exists():
        return False
    with _requests_locked() as items:
        before = len(items)
        items[:] = [r for r in items if r.get("box") != box_name or (name is not None and r.get("name") != name)]
        return len(items) != before
