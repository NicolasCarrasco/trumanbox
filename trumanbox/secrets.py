"""Passwords and tokens.

Everything secret lives in one file, ``<data>/secrets.json`` (mode 0600):

- ``admin``         scrypt hash of the panel password (absent until the setup wizard runs)
- ``agent_token``   bearer token for MCP clients and scripts (``tb_...``): reaches every box. Kept in
                    clear, because the panel shows it to the person who connects an agent
- ``box_tokens``    agent tokens limited to some boxes: ``{id: {"sha256", "boxes", "label", "created"}}``.
                    Only a SHA-256 of each token is kept: it is shown once, when it is made
- ``session_key``   key that signs the panel's session cookie
- ``sessions``      the panel sessions that are signed in: ``{nonce: expiry}``. Signing out removes one
- ``boxes``         one screen password per box: 8 random characters, because that is all the VNC
                    protocol uses. The same password opens the box over RDP.

The file is read on every call (it is tiny), so the daemon sees changes made by the CLI at once.
This module also holds the little bit of DES that VNC authentication needs, so TrumanBox does not
depend on a crypto package or on the ``vncpasswd`` binary.
"""
from __future__ import annotations

import base64
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import secrets as _random
import string
import time
from typing import NamedTuple

from . import config

TOKEN_PREFIX = "tb_"
BOX_PASSWORD_LEN = 8  # VNC authentication ignores anything after the 8th character
MIN_ADMIN_PASSWORD = 8
SESSION_TTL = 30 * 24 * 3600
_ALNUM = string.ascii_letters + string.digits
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def path():
    return config.data_dir() / "secrets.json"


# ---------------------------------------------------------------- file

def _read() -> dict:
    try:
        return json.loads(path().read_text())
    except FileNotFoundError:
        return {}


def _write(data: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
    os.chmod(tmp, 0o600)
    tmp.replace(p)


@contextlib.contextmanager
def _locked():
    """Read-modify-write under a file lock (the CLI and the daemon may both write)."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p.with_suffix(".lock"), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        data = _read()
        before = json.dumps(data, sort_keys=True)
        yield data
        if json.dumps(data, sort_keys=True) != before or not p.exists():
            _write(data)
    finally:
        os.close(fd)


def _fill(data: dict) -> None:
    if not data.get("agent_token"):
        data["agent_token"] = TOKEN_PREFIX + _random.token_urlsafe(32)
    if not data.get("session_key"):
        data["session_key"] = _random.token_hex(32)
    data.setdefault("boxes", {})


def ensure() -> None:
    """Create the file with an agent token and a session key if they are missing."""
    data = _read()
    if data.get("agent_token") and data.get("session_key") and "boxes" in data:
        return
    with _locked() as data:
        _fill(data)


def _get(key: str):
    data = _read()
    if key not in data:
        ensure()
        data = _read()
    return data.get(key)


# ---------------------------------------------------------------- admin password

def setup_done() -> bool:
    return bool(_read().get("admin"))


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, dklen=32, maxmem=64 * 1024 * 1024, **_SCRYPT)


def set_admin_password(password: str, generated: bool = False) -> None:
    """Store the panel password. Signs everybody out (the session key is replaced).

    ``generated`` marks a password nobody chose (``trumanbox setup --generate``): the panel then offers,
    once, to replace it with one of the person's own."""
    if not isinstance(password, str) or len(password) < MIN_ADMIN_PASSWORD:
        raise ValueError(f"the admin password needs at least {MIN_ADMIN_PASSWORD} characters")
    salt = os.urandom(16)
    with _locked() as data:
        _fill(data)
        data["admin"] = {
            "kdf": "scrypt",
            **_SCRYPT,
            "salt": base64.b64encode(salt).decode(),
            "hash": base64.b64encode(_hash(password, salt)).decode(),
            **({"generated": True} if generated else {}),
        }
        data["session_key"] = _random.token_hex(32)
        data["sessions"] = {}


def password_generated() -> bool:
    """True while the admin password is one an installer made up and the person has not replaced or
    chosen to keep."""
    admin = _read().get("admin")
    return bool(isinstance(admin, dict) and admin.get("generated"))


def keep_generated_password() -> None:
    """The person keeps the generated password: stop offering to change it."""
    with _locked() as data:
        if isinstance(data.get("admin"), dict):
            data["admin"].pop("generated", None)


def check_admin_password(password: str) -> bool:
    admin = _read().get("admin")
    if not admin or not isinstance(password, str):
        return False
    salt = base64.b64decode(admin["salt"])
    got = hashlib.scrypt(password.encode(), salt=salt, dklen=32, maxmem=64 * 1024 * 1024,
                         n=admin["n"], r=admin["r"], p=admin["p"])
    return hmac.compare_digest(got, base64.b64decode(admin["hash"]))


# ---------------------------------------------------------------- agent token

def agent_token() -> str:
    return _get("agent_token")


def rotate_agent_token() -> str:
    with _locked() as data:
        _fill(data)
        data["agent_token"] = TOKEN_PREFIX + _random.token_urlsafe(32)
        return data["agent_token"]


class Grant(NamedTuple):
    """What an agent token opens. ``boxes`` is None for the installation's token (every box, and
    creating boxes); otherwise the names of the boxes it reaches. ``id`` is ``"global"`` or the id
    of a box token: sessions remember it, so a session is only ever served to the token that opened it."""
    id: str
    boxes: frozenset | None

    def allows(self, name: str) -> bool:
        return self.boxes is None or name in self.boxes


GLOBAL = Grant("global", None)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def grant(token: str) -> Grant | None:
    """What this bearer token may reach, or None when it is not a valid token."""
    if not token or not isinstance(token, str):
        return None
    data = _read()
    if "agent_token" not in data:
        ensure()
        data = _read()
    if hmac.compare_digest(token.encode(), str(data.get("agent_token") or "").encode()):
        return GLOBAL
    if not token.startswith(TOKEN_PREFIX):
        return None
    digest = _digest(token)
    for tid, entry in (data.get("box_tokens") or {}).items():
        if isinstance(entry, dict) and hmac.compare_digest(digest, str(entry.get("sha256") or "")):
            return Grant(tid, frozenset(entry.get("boxes") or ()))
    return None


def check_agent_token(token: str) -> bool:
    """True for the installation's token and for every box token (``grant`` says what each reaches)."""
    return grant(token) is not None


# ---------------------------------------------------------------- box tokens

def box_tokens() -> list[dict]:
    """The box tokens, oldest first: ``[{"id", "label", "boxes", "created"}]``. Never the token itself."""
    out = [{"id": tid, "label": entry.get("label") or "", "boxes": sorted(entry.get("boxes") or ()),
            "created": entry.get("created")}
           for tid, entry in (_read().get("box_tokens") or {}).items() if isinstance(entry, dict)]
    return sorted(out, key=lambda t: (t["created"] or 0, t["id"]))


def new_box_token(boxes, label: str = "") -> dict:
    """Make a token that reaches only ``boxes`` (names; at least one). Returns
    ``{"id", "token", "label", "boxes", "created"}``: the token is in it this once and never again."""
    names = sorted({b.strip() for b in boxes if isinstance(b, str) and b.strip()})
    if not names:
        raise ValueError("a box token needs at least one box")
    for name in names:
        if not config.NAME_RE.match(name):
            raise ValueError(f"{name!r} is not a box name")
    if not isinstance(label, str) or len(label) > 80:
        raise ValueError("the label is a text of up to 80 characters")
    token = TOKEN_PREFIX + _random.token_urlsafe(32)
    with _locked() as data:
        _fill(data)
        tokens = data.setdefault("box_tokens", {})
        tid = _random.token_hex(4)
        while tid in tokens or tid == GLOBAL.id:
            tid = _random.token_hex(4)
        tokens[tid] = {"sha256": _digest(token), "boxes": names, "label": label.strip(),
                       "created": int(time.time())}
    return {"id": tid, "token": token, "label": label.strip(), "boxes": names, "created": tokens[tid]["created"]}


def revoke_box_token(tid: str) -> bool:
    """Delete a box token: the next request with it is refused. True when it existed."""
    with _locked() as data:
        return (data.get("box_tokens") or {}).pop(tid, None) is not None


# ---------------------------------------------------------------- box passwords

def _new_box_password() -> str:
    return "".join(_random.choice(_ALNUM) for _ in range(BOX_PASSWORD_LEN))


def box_password(name: str) -> str:
    """The box's screen password (VNC and RDP). Created on first use."""
    pw = (_read().get("boxes") or {}).get(name)
    if pw:
        return pw
    with _locked() as data:
        _fill(data)
        return data["boxes"].setdefault(name, _new_box_password())


def reset_box_password(name: str) -> str:
    """New password for the box. The box's screen must be restarted for it to take effect."""
    with _locked() as data:
        _fill(data)
        data["boxes"][name] = _new_box_password()
        return data["boxes"][name]


def forget_box(name: str) -> None:
    """The box was deleted: its password goes, and no box token reaches it any more (a box made later
    with the same name is not handed to an old token)."""
    with _locked() as data:
        (data.get("boxes") or {}).pop(name, None)
        for entry in (data.get("box_tokens") or {}).values():
            if isinstance(entry, dict) and name in (entry.get("boxes") or ()):
                entry["boxes"] = [b for b in entry["boxes"] if b != name]


# ---------------------------------------------------------------- panel sessions

def _sign(payload: str) -> str:
    return hmac.new(bytes.fromhex(_get("session_key")), payload.encode(), hashlib.sha256).hexdigest()


def new_session(ttl: int = SESSION_TTL) -> str:
    """Value for the session cookie: ``<expiry>.<nonce>.<hmac>``.

    The nonce is also kept in the secrets file, so signing out (or changing the password) ends the
    session on the server and a copied cookie stops working.
    """
    now = int(time.time())
    nonce = _random.token_hex(8)
    payload = f"{now + ttl}.{nonce}"
    with _locked() as data:
        _fill(data)
        live = {n: exp for n, exp in (data.get("sessions") or {}).items() if exp >= now}
        live[nonce] = now + ttl
        data["sessions"] = live
    return f"{payload}.{_sign(payload)}"


def check_session(value: str) -> bool:
    try:
        expiry, nonce, mac = value.split(".")
        if int(expiry) < time.time():
            return False
    except (AttributeError, ValueError):
        return False
    if not hmac.compare_digest(mac, _sign(f"{expiry}.{nonce}")):
        return False
    return nonce in (_read().get("sessions") or {})


def end_session(value: str) -> bool:
    """Sign one panel session out. True when it was signed in."""
    try:
        _, nonce, _ = value.split(".")
    except (AttributeError, ValueError):
        return False
    with _locked() as data:
        return (data.get("sessions") or {}).pop(nonce, None) is not None


# ---------------------------------------------------------------- VNC authentication (DES)
#
# VNC's password scheme: the server sends 16 random bytes, the client answers with them encrypted in
# DES-ECB, keyed with the first 8 bytes of the password where every byte has its bits mirrored.
# The on-disk password file is the same 8 bytes encrypted with a fixed, public key: it is obfuscation,
# not protection, which is why the file is only readable by the box user.

_IP = (58, 50, 42, 34, 26, 18, 10, 2, 60, 52, 44, 36, 28, 20, 12, 4, 62, 54, 46, 38, 30, 22, 14, 6,
       64, 56, 48, 40, 32, 24, 16, 8, 57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
       61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7)
_FP = (40, 8, 48, 16, 56, 24, 64, 32, 39, 7, 47, 15, 55, 23, 63, 31, 38, 6, 46, 14, 54, 22, 62, 30,
       37, 5, 45, 13, 53, 21, 61, 29, 36, 4, 44, 12, 52, 20, 60, 28, 35, 3, 43, 11, 51, 19, 59, 27,
       34, 2, 42, 10, 50, 18, 58, 26, 33, 1, 41, 9, 49, 17, 57, 25)
_E = (32, 1, 2, 3, 4, 5, 4, 5, 6, 7, 8, 9, 8, 9, 10, 11, 12, 13, 12, 13, 14, 15, 16, 17,
      16, 17, 18, 19, 20, 21, 20, 21, 22, 23, 24, 25, 24, 25, 26, 27, 28, 29, 28, 29, 30, 31, 32, 1)
_P = (16, 7, 20, 21, 29, 12, 28, 17, 1, 15, 23, 26, 5, 18, 31, 10,
      2, 8, 24, 14, 32, 27, 3, 9, 19, 13, 30, 6, 22, 11, 4, 25)
_PC1 = (57, 49, 41, 33, 25, 17, 9, 1, 58, 50, 42, 34, 26, 18, 10, 2, 59, 51, 43, 35, 27, 19, 11, 3,
        60, 52, 44, 36, 63, 55, 47, 39, 31, 23, 15, 7, 62, 54, 46, 38, 30, 22, 14, 6,
        61, 53, 45, 37, 29, 21, 13, 5, 28, 20, 12, 4)
_PC2 = (14, 17, 11, 24, 1, 5, 3, 28, 15, 6, 21, 10, 23, 19, 12, 4, 26, 8, 16, 7, 27, 20, 13, 2,
        41, 52, 31, 37, 47, 55, 30, 40, 51, 45, 33, 48, 44, 49, 39, 56, 34, 53, 46, 42, 50, 36, 29, 32)
_SHIFTS = (1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1)
_SBOX = (
    (14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7, 0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8,
     4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0, 15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13),
    (15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10, 3, 13, 4, 7, 15, 2, 8, 14, 12, 0, 1, 10, 6, 9, 11, 5,
     0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15, 13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9),
    (10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8, 13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1,
     13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7, 1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12),
    (7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15, 13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9,
     10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4, 3, 15, 0, 6, 10, 1, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14),
    (2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9, 14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6,
     4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14, 11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3),
    (12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11, 10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8,
     9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6, 4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13),
    (4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1, 13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6,
     1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2, 6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12),
    (13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7, 1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2,
     7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8, 2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11),
)
_VNC_FILE_KEY = bytes((23, 82, 107, 6, 35, 78, 88, 7))


def _bits(data: bytes) -> list[int]:
    return [(byte >> (7 - i)) & 1 for byte in data for i in range(8)]


def _unbits(bits: list[int]) -> bytes:
    return bytes(sum(bit << (7 - i) for i, bit in enumerate(bits[n:n + 8])) for n in range(0, len(bits), 8))


def _pick(bits: list[int], table: tuple[int, ...]) -> list[int]:
    return [bits[i - 1] for i in table]


def des_encrypt_block(key: bytes, block: bytes) -> bytes:
    """Single-block DES encryption. Only for VNC authentication: DES is not safe for anything else."""
    if len(key) != 8 or len(block) != 8:
        raise ValueError("DES needs an 8-byte key and an 8-byte block")
    cd = _pick(_bits(key), _PC1)
    c, d = cd[:28], cd[28:]
    subkeys = []
    for shift in _SHIFTS:
        c, d = c[shift:] + c[:shift], d[shift:] + d[:shift]
        subkeys.append(_pick(c + d, _PC2))
    data = _pick(_bits(block), _IP)
    left, right = data[:32], data[32:]
    for subkey in subkeys:
        mixed = [a ^ b for a, b in zip(_pick(right, _E), subkey)]
        out: list[int] = []
        for i in range(8):
            six = mixed[i * 6:i * 6 + 6]
            row = (six[0] << 1) | six[5]
            col = (six[1] << 3) | (six[2] << 2) | (six[3] << 1) | six[4]
            value = _SBOX[i][row * 16 + col]
            out += [(value >> 3) & 1, (value >> 2) & 1, (value >> 1) & 1, value & 1]
        left, right = right, [a ^ b for a, b in zip(left, _pick(out, _P))]
    return _unbits(_pick(right + left, _FP))


def _mirror(key: bytes) -> bytes:
    return bytes(int(f"{byte:08b}"[::-1], 2) for byte in key)


def _vnc_key(password: str) -> bytes:
    return password.encode("latin-1", "replace")[:8].ljust(8, b"\0")


def vnc_password_file(password: str) -> bytes:
    """Contents of a VNC password file (what ``vncpasswd -f`` prints) for ``Xvnc -PasswordFile``."""
    return des_encrypt_block(_mirror(_VNC_FILE_KEY), _vnc_key(password))


def vnc_response(password: str, challenge: bytes) -> bytes:
    """Answer to a VNC authentication challenge (16 bytes)."""
    if len(challenge) != 16:
        raise ValueError("a VNC challenge is 16 bytes")
    key = _mirror(_vnc_key(password))
    return des_encrypt_block(key, challenge[:8]) + des_encrypt_block(key, challenge[8:])
