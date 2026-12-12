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
    """A linked secret's command could not give the value. The message says why without any output."""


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


def _link_aad(box: str, name: str, entry: dict) -> bytes:
    return json.dumps([box, name, "link", sorted(entry.get("sites") or []), bool(entry.get("any_site")),
                       entry.get("command"), bool(entry.get("shell")), entry.get("env_file"),
                       entry.get("json_field")], separators=(",", ":")).encode()


def _link_mac(key: bytes, box: str, name: str, entry: dict) -> str:
    return hmac.new(_subkeys(key)[1], b"link" + _link_aad(box, name, entry), hashlib.sha256).hexdigest()


def run_link(entry: dict) -> str:
    """Run a linked secret's command and return the value it prints. Sync: the daemon calls it in a thread.

    No shell unless the link asked for one; standard input closed; at most LINK_TIMEOUT_S. The value is standard
    output without one final newline, or one field of it as JSON (``json_field``, dotted). Standard error is
    discarded and nothing of the output is ever put in an error."""
    import subprocess

    command = entry.get("command")
    if not isinstance(command, list) or not command or not all(isinstance(a, str) for a in command):
        raise VaultUnavailable("the link has no command")
    argv = ["/bin/sh", "-c", command[0]] if entry.get("shell") else command
    env = {k: os.environ[k] for k in _BASE_ENV if k in os.environ}
    env.setdefault("HOME", os.path.expanduser("~"))
    env.setdefault("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")
    env_file = Path(entry["env_file"]) if entry.get("env_file") else default_env_file()
    if env_file is not None:
        env.update(read_env_file(env_file))
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              env=env, timeout=LINK_TIMEOUT_S, check=False)
    except FileNotFoundError:
        raise VaultUnavailable(f"the command {argv[0]!r} is not installed in the container") from None
    except subprocess.TimeoutExpired:
        raise VaultUnavailable(f"the command did not answer within {LINK_TIMEOUT_S:.0f} s") from None
    except OSError as e:
        raise VaultUnavailable(f"the command could not run ({e.strerror})") from None
    if done.returncode != 0:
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
            raise VaultError("the vault key is missing: the secrets cannot be opened")
        return key

    def checked_link(self, box_name: str, name: str) -> dict:
        """A linked secret's entry, after checking nobody edited it (it names a command the daemon runs)."""
        entry = self.entry(box_name, name)
        if entry.get("kind") != "linked":
            raise VaultError(f"secret {name!r} is not linked")
        if not hmac.compare_digest(str(entry.get("mac") or ""), _link_mac(self._key(), box_name, name, entry)):
            raise VaultError(f"the link of secret {name!r} was changed outside TrumanBox: link it again")
        return entry

    def reveal(self, box_name: str, name: str) -> str:
        """The value of a stored secret, or of a linked one (running its command). Sync."""
        entry = self.entry(box_name, name)
        if entry.get("kind") == "linked":
            value = run_link(self.checked_link(box_name, name))
            remember_linked(box_name, name, value)
            return value
        return self._open(box_name, name, entry, self._key())

    def put(self, box_name: str, name: str, value: str, sites: list[str] | None = None,
            any_site: bool = False) -> dict:
        name = check_name(name)
        if not isinstance(value, str) or not VALUE_MIN <= len(value) <= VALUE_MAX:
            raise VaultError(f"a secret's value has from {VALUE_MIN} to {VALUE_MAX} characters")
        if "\n" in value or "\r" in value:
            raise VaultError("a secret's value is one line")
        sites = _sites(sites, any_site)
        key = master_key(create=True)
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
        key = master_key(create=True)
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
        return next(x for x in self.list(box_name) if x["name"] == name)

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
