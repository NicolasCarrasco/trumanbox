"""Start, stop and repair a box; capture its screen; move its mouse and keyboard.

A box is three processes:

- ``Xvnc :<index>``   the screen. X server and VNC server in one, run as the box's Linux user, listening on
                      127.0.0.1 only, with the box password. X clients need the box's Xauthority cookie, so
                      one box cannot read another box's screen or keyboard.
- Chromium            run as the box user on that screen, with its own profile and a CDP port on 127.0.0.1.
- ``xrdp``            one listener per box, run as the unprivileged ``xrdp`` user. Its only session type is
                      ``libvnc.so`` pointed at the box's Xvnc, so an RDP client lands on the same screen the
                      agent is driving. No sesman, no PAM: the RDP password is forwarded as the VNC password
                      and Xvnc is what accepts or rejects it.

Every public function is async and idempotent (see docs/ARCHITECTURE.md). When the daemon runs as root (the
Docker image) each box gets its own Linux user; when it does not, everything runs as the current user and
the isolation between boxes is only as good as that.

Chromium sandbox, honestly: Chromium's sandbox needs unprivileged user namespaces, which Docker's default
seccomp profile blocks. TrumanBox tests for them at start-up. If they work (``docker/seccomp.json`` allows
them) Chromium runs sandboxed; if not it runs with ``--no-sandbox``, and what stands between a malicious
page and the box's profile is then the renderer itself, the box's unprivileged Linux user and the
container. ``TRUMANBOX_SANDBOX=1`` or ``0`` overrides the test. Without the sandbox Chromium would show a
warning bar in every window; a managed policy written at start-up hides that bar (and only that). Another
one is always written: no tab reaches a box's raw CDP port or the profile's files (``guard_policy``).

Sleep: a box nobody uses stops its Chromium and keeps its screen and RDP listener, so a person can still
connect. ``sleep`` leaves a marker (in the box's state directory, so a box that was asleep when the
container stopped starts asleep); ``ensure_up`` and ``revive`` wake it.

Every start of the browser asks Chromium for the windows it had (``--restore-last-session``): after
sleep, after a restart of the container and after a repair alike. A new profile has none and opens on
the New Tab page. The profile is also set to "continue where you left off": that setting, not the flag, is
what keeps session cookies (logins without an expiry date) when Chromium starts without its last windows.
"""
from __future__ import annotations

import asyncio
import contextlib
import glob
import json
import logging
import os
import pwd
import re
import shlex
import shutil
import signal
import struct
import time
from pathlib import Path

from . import config, profiles, secrets
from .config import Box

log = logging.getLogger("trumanbox.runtime")

UID_BASE = int(os.environ.get("TRUMANBOX_UID_BASE", "20000"))
KINDS = ("display", "browser", "rdp")
_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
_BUTTONS = {"left": 1, "middle": 2, "right": 3}
_WHEEL = {"up": 4, "down": 5, "left": 6, "right": 7}
# `xdotool key a b <command> ...` would run <command>; key names are therefore checked one by one.
_KEY_RE = re.compile(r"^[A-Za-z0-9_]+(\+[A-Za-z0-9_]+)*$")
_XDOTOOL_WORDS = {
    "exec", "sleep", "type", "key", "keydown", "keyup", "click", "mousemove", "mousedown", "mouseup",
    "search", "set_window", "behave", "windowkill", "windowclose", "windowquit", "selectwindow",
}

_procs: dict[tuple[str, str], asyncio.subprocess.Process] = {}
_locks: dict[str, asyncio.Lock] = {}
_host_ready = False
_sandbox: bool | None = None
_activity: dict[str, float] = {}  # box name -> time.time() of the last sign of use
_person_activity: dict[str, float] = {}  # box name -> time.time() of the last sign of a person on its screen
_memory: dict[str, tuple[float, float | None]] = {}  # box name -> (monotonic, MB)
# Managed-policy directories of the browsers TrumanBox can run (the parent exists when it is installed).
# Each browser's managed-policy folder, and the folder that says that browser is installed. Google Chrome's package
# does not create /etc/opt/chrome, so the folder itself cannot be the sign.
_POLICY_DIRS = (("/etc/chromium/policies/managed", "/usr/lib/chromium"),
                ("/etc/opt/chrome/policies/managed", "/opt/google/chrome"))
_POLICY_FILE = "trumanbox-no-sandbox.json"
_GUARD_POLICY_FILE = "trumanbox-guard.json"
# Hosts a browser reaches its own machine by. The raw CDP ports of every box are blocked on all of them.
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "0.0.0.0", "[::1]", "[::ffff:7f00:1]", "[::]")


class BoxError(RuntimeError):
    """A box could not be started or used. The message is safe to show to the user."""


# ---------------------------------------------------------------- paths and identities

def run_dir(box: Box | None = None) -> Path:
    base = Path(os.environ.get("TRUMANBOX_RUN", "/run/trumanbox"))
    return base / box.name if box else base


def _logs(box: Box) -> Path:
    return box.state_dir / "logs"


def _home(box: Box) -> Path:
    return box.state_dir / "home"


def _xauth(box: Box) -> Path:
    return run_dir(box) / "Xauthority"


def _stopped_marker(box: Box) -> Path:
    return box.state_dir / "stopped"


def _asleep_marker(box: Box) -> Path:
    return box.state_dir / "asleep"


def _is_root() -> bool:
    return os.geteuid() == 0


def _uid(box: Box) -> int:
    return UID_BASE + box.index


def _as_user(box: Box) -> dict:
    """Keyword arguments that make a subprocess run as the box user (nothing when not root)."""
    if not _is_root():
        return {}
    return {"user": _uid(box), "group": _uid(box), "extra_groups": []}


def _env(box: Box) -> dict[str, str]:
    env = {
        "DISPLAY": box.display,
        "XAUTHORITY": str(_xauth(box)),
        "HOME": str(_home(box)),
        "USER": box.user if _is_root() else os.environ.get("USER", ""),
        "LOGNAME": box.user if _is_root() else os.environ.get("USER", ""),
        "PATH": _PATH,
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "XDG_CONFIG_HOME": str(_home(box) / ".config"),
        "XDG_CACHE_HOME": str(_home(box) / ".cache"),
        # There is no session bus in the container; this keeps Chromium from waiting for one.
        "DBUS_SESSION_BUS_ADDRESS": "disabled:",
    }
    for key in ("TZ", "LC_ALL", "http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def _screen_size(box: Box | None = None) -> tuple[int, int]:
    """The box's screen size (settings.json may give a box its own: ``config.screen_of``)."""
    cfg = config.load()
    match = re.fullmatch(r"(\d{3,5})x(\d{3,5})", config.screen_of(cfg, box))
    if not match:
        return 1600, 1000
    return int(match.group(1)), int(match.group(2))


def browser_path() -> str:
    """Absolute path of the browser binary chosen by ``config.browser``."""
    choice = config.load().browser
    if choice.startswith("/"):
        return choice
    if choice == "chrome":
        names = ("google-chrome", "google-chrome-stable")
    else:
        if os.environ.get("TRUMANBOX_CHROMIUM"):
            return os.environ["TRUMANBOX_CHROMIUM"]
        # The distribution's Chromium first: it is a normal browser. Playwright's build (Chrome for
        # Testing) is the fallback for a checkout without one; it shows a "for testing" bar.
        names = ("trumanbox-chromium", "chromium", "chromium-browser")
    for name in names:
        found = shutil.which(name, path=_PATH)
        if found:
            return found
    if choice != "chrome":
        roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or "", str(Path.home() / ".cache/ms-playwright")]
        for root in filter(None, roots):
            found = sorted(glob.glob(f"{root}/chromium-*/chrome-linux*/chrome"))
            if found:
                return found[-1]
    raise BoxError(f"no {choice} binary found; set TRUMANBOX_BROWSER to its absolute path")


# ---------------------------------------------------------------- small helpers

async def _run(*argv: str, env: dict | None = None, ids: dict | None = None, data: bytes | None = None,
               timeout: float = 15) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *argv, env=env if env is not None else {"PATH": _PATH},
        stdin=asyncio.subprocess.PIPE if data is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **(ids or {}))
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, b"", f"{argv[0]} timed out".encode()
    return proc.returncode or 0, out, err


def _listening(port: int) -> bool:
    """Is some process listening on that TCP port? Read from /proc so that nothing connects to it
    (a probe connection to xrdp would fill its log with failed handshakes)."""
    suffix = f":{port:04X}"
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            rows = Path(table).read_text().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            cols = row.split()
            if len(cols) > 3 and cols[3] == "0A" and cols[1].endswith(suffix):
                return True
    return False


def _rdp_ok(box: Box) -> bool:
    return _pid(box, "rdp") is not None and _listening(box.rdp_port)


async def cdp_version(box: Box, timeout: float = 3) -> dict | None:
    """What Chromium answers on ``/json/version``, or None if CDP is not answering."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", box.cdp_port), timeout)
    except (OSError, asyncio.TimeoutError):
        return None
    try:
        writer.write(f"GET /json/version HTTP/1.1\r\nHost: 127.0.0.1:{box.cdp_port}\r\nConnection: close\r\n\r\n"
                     .encode())
        raw = await asyncio.wait_for(reader.read(65536), timeout)
        head, _, body = raw.partition(b"\r\n\r\n")
        if b" 200 " not in head.split(b"\r\n", 1)[0]:
            return None
        return json.loads(body[body.index(b"{"):body.rindex(b"}") + 1])
    except (OSError, ValueError, asyncio.TimeoutError):
        return None
    finally:
        writer.close()


async def _display_ok(box: Box) -> bool:
    if not Path(f"/tmp/.X11-unix/X{box.index}").exists():
        return False
    rc, _, _ = await _run("xdotool", "getdisplaygeometry", env=_env(box), ids=_as_user(box), timeout=4)
    return rc == 0


async def _wait(check, seconds: float, step: float = 0.25) -> bool:
    for _ in range(int(seconds / step)):
        if await check():
            return True
        await asyncio.sleep(step)
    return False


def _tail(p: Path, lines: int = 6) -> str:
    try:
        return " | ".join(p.read_text(errors="replace").strip().splitlines()[-lines:])
    except OSError:
        return ""


# ---------------------------------------------------------------- process bookkeeping

def _rdp_dir() -> Path:
    """Files of all xrdp listeners (configuration, logs, a copy of the TLS key). Owned by the xrdp user."""
    return run_dir() / "xrdp"


def _rdp_ids() -> dict:
    """xrdp only proxies to a local port, so it does not get to be root."""
    if not _is_root():
        return {}
    try:
        user = pwd.getpwnam("xrdp")
    except KeyError:
        return {}
    return {"user": user.pw_uid, "group": user.pw_gid, "extra_groups": []}


def _marker(box: Box, kind: str) -> str:
    """A string found in the command line of the box's process of that kind (to recognise stale pids)."""
    return {"display": f"\0{box.display}\0", "browser": f"--remote-debugging-port={box.cdp_port}\0",
            "rdp": f"{_rdp_dir() / box.name}.ini\0"}[kind]


def _pidfile(box: Box, kind: str) -> Path:
    return run_dir(box) / f"{kind}.pid"


def _pid(box: Box, kind: str) -> int | None:
    proc = _procs.get((box.name, kind))
    if proc and proc.returncode is None:
        return proc.pid
    try:
        pid = int(_pidfile(box, kind).read_text())
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
    except (OSError, ValueError):
        return None
    return pid if _marker(box, kind) in cmdline + "\0" else None


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def _group_alive(pgid: int) -> bool:
    """Whether any process of that process group is still running (zombies do not count)."""
    for stat in glob.glob("/proc/[0-9]*/stat"):
        try:
            fields = Path(stat).read_text().rsplit(")", 1)[1].split()
        except (OSError, IndexError):
            continue
        if fields[0] != "Z" and int(fields[2]) == pgid:
            return True
    return False


async def _spawn(box: Box, kind: str, argv: list[str], env: dict, ids: dict) -> None:
    logfile = _logs(box) / f"{kind}.log"
    if logfile.exists() and logfile.stat().st_size > 5_000_000:
        logfile.write_bytes(logfile.read_bytes()[-200_000:])
    with open(logfile, "ab") as out:
        proc = await asyncio.create_subprocess_exec(
            *argv, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=out, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True, cwd="/", **ids)
    _procs[(box.name, kind)] = proc
    _pidfile(box, kind).write_text(str(proc.pid))


async def _kill(box: Box, kind: str, grace: float = 6) -> bool:
    """Stop the box's process of that kind. True if there was one.

    The signal goes to the main process only, so it can shut its children down in order: Chromium's
    cookies are written by a child (the network service), and a signal to the whole group loses whatever
    was not on disk yet. The wait is for the whole group to end, not only its leader. Whatever is left of
    the group after the grace period is killed.

    The browser gets INT, not TERM. Chromium treats TERM as "the session is ending" and exits at once
    without flushing its cookie store, which it otherwise writes only every 30 seconds: a login made just
    before `docker stop` was lost. INT is its normal exit, and that one writes the cookies.
    """
    pid = _pid(box, kind)
    proc = _procs.pop((box.name, kind), None)
    _pidfile(box, kind).unlink(missing_ok=True)
    if pid is None:
        return False
    try:
        os.kill(pid, signal.SIGINT if kind == "browser" else signal.SIGTERM)
        for _ in range(int(grace / 0.1)):
            if not _alive(pid) and not _group_alive(pid):
                break
            await asyncio.sleep(0.1)
    except ProcessLookupError:
        pass
    try:
        os.killpg(pid, signal.SIGKILL)  # every box process leads its own session: this sweeps its children
    except (ProcessLookupError, PermissionError):
        pass
    if proc:
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except asyncio.TimeoutError:
            pass
    return True


# ---------------------------------------------------------------- one-time host setup

async def ensure_host() -> None:
    """Things shared by all boxes: socket directory, run directory, keys for xrdp, the sandbox test."""
    global _host_ready, _sandbox
    if _host_ready:
        return
    x11 = Path("/tmp/.X11-unix")
    if not x11.exists():
        x11.mkdir(mode=0o1777)
        x11.chmod(0o1777)
    run_dir().mkdir(parents=True, exist_ok=True)
    run_dir().chmod(0o711)

    # TLS certificate and RSA key for xrdp: per installation, never baked into the image.
    tls = config.data_dir() / "tls"
    if shutil.which("openssl", path=_PATH) and not (tls / "key.pem").exists():
        tls.mkdir(parents=True, exist_ok=True)
        tls.chmod(0o700)
        rc, _, err = await _run(
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650", "-subj", "/CN=trumanbox",
            "-keyout", str(tls / "key.pem"), "-out", str(tls / "cert.pem"), timeout=60)
        if rc:
            log.warning("could not create the RDP certificate: %s", err.decode(errors="replace")[-300:])
        else:
            (tls / "key.pem").chmod(0o600)
    rsakeys = Path("/etc/xrdp/rsakeys.ini")
    if _is_root() and rsakeys.parent.is_dir() and not rsakeys.exists() and shutil.which("xrdp-keygen", path=_PATH):
        await _run("xrdp-keygen", "xrdp", str(rsakeys), timeout=60)
    # xrdp runs unprivileged: it gets its own directory with a copy of the certificate and key.
    rdp_dir, ids = _rdp_dir(), _rdp_ids()
    rdp_dir.mkdir(exist_ok=True)
    rdp_dir.chmod(0o700)
    owner = (ids["user"], ids["group"]) if ids else None
    if owner:
        os.chown(rdp_dir, *owner)
        if rsakeys.exists():
            os.chown(rsakeys, 0, owner[1])
            rsakeys.chmod(0o640)
    for name in ("cert.pem", "key.pem"):
        if (tls / name).exists():
            _write_private(rdp_dir / name, (tls / name).read_bytes(), owner[0] if owner else os.getuid(),
                           owner[1] if owner else None)

    override = os.environ.get("TRUMANBOX_SANDBOX", "").strip().lower()
    if override in ("0", "1", "true", "false", "yes", "no"):
        _sandbox = override in ("1", "true", "yes")
    else:
        ids = {"user": 65534, "group": 65534, "extra_groups": []} if _is_root() else {}
        try:
            rc, _, _ = await _run("unshare", "--user", "--map-root-user", "--pid", "--net", "--fork", "true",
                                  ids=ids, timeout=5)
        except OSError:
            rc = 1
        _sandbox = rc == 0
    if _sandbox:
        log.info("Chromium sandbox: on (user namespaces are available)")
    else:
        log.warning("Chromium sandbox: OFF (user namespaces are not available here); "
                    "boxes are isolated by their Linux users and the container only. "
                    "Run the container with --security-opt seccomp=docker/seccomp.json to turn it on")
    _write_policy(not _sandbox)
    _host_ready = True


def guard_policy(cfg: config.Config | None = None) -> dict:
    """The managed policy every box's browser runs with, for the person and agents alike:

    - the raw CDP port of every box, on every spelling of loopback, is blocked. A page served from it could
      script it and drive that box's browser with no password (cookies, saved passwords, all of it);
    - ``file://`` is blocked except each box's ``downloads`` and ``output`` folders. Through the address bar
      (screen_* tools) an agent could otherwise open, and so download and upload, the profile's own files:
      ``Cookies`` and ``Login Data`` are only protected by file permissions (``--password-store=basic``).
    """
    cfg = cfg or config.load()
    top = max([10, *(b.index for b in cfg.boxes.values())])
    blocked = [f"{host}:{config.CDP_BASE + i}" for i in range(1, top + 1) for host in _LOOPBACK_HOSTS]
    allowed = [f"file://{d}" for b in sorted(cfg.boxes.values(), key=lambda b: b.index)
               for d in (b.downloads_dir, b.output_dir)]
    return {"URLBlocklist": ["file://*", *blocked], "URLAllowlist": allowed}


def _write_policy(no_sandbox: bool) -> None:
    """Write the browsers' managed policies (only as root, in the container: elsewhere /etc is not ours).

    - ``trumanbox-guard.json``, always: ``guard_policy()``. Rewritten before every browser start, so a box
      added later gets its folders.
    - ``trumanbox-no-sandbox.json``, only without the sandbox: hides Chromium's "unsupported command-line
      flag" bar, and nothing else. It is removed again when the sandbox is on.
    """
    if not _is_root():
        return
    try:
        guard = json.dumps(guard_policy()) + "\n"
    except Exception as exc:  # noqa: BLE001 - a broken config must not stop the browser; the agent guard still holds
        log.warning("could not build the browser policy: %s", exc)
        guard = None
    for directory, installed in ((Path(d), Path(i)) for d, i in _POLICY_DIRS):
        if not installed.is_dir():  # that browser is not installed
            continue
        target = directory / _POLICY_FILE
        try:
            directory.mkdir(parents=True, exist_ok=True)
            if guard is not None:
                (directory / _GUARD_POLICY_FILE).write_text(guard)
                (directory / _GUARD_POLICY_FILE).chmod(0o644)
            if no_sandbox:
                target.write_text(json.dumps({"CommandLineFlagSecurityWarningsEnabled": False}) + "\n")
                target.chmod(0o644)
            else:
                target.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("could not update %s: %s", target, exc)


def sandbox_enabled() -> bool | None:
    """True/False once the host was probed, None before."""
    return _sandbox


# ---------------------------------------------------------------- box files

async def _ensure_user(box: Box) -> None:
    if not _is_root():
        return
    uid = _uid(box)
    try:
        if pwd.getpwnam(box.user).pw_uid == uid:
            return
        await _run("userdel", box.user)
    except KeyError:
        pass
    try:  # the uid may belong to a box that no longer exists
        stale = pwd.getpwuid(uid).pw_name
        if stale.startswith("box-"):
            await _run("userdel", stale)
    except KeyError:
        pass
    rc, _, err = await _run("useradd", "--uid", str(uid), "--user-group", "--no-create-home",
                            "--home-dir", str(_home(box)), "--shell", "/usr/sbin/nologin", box.user)
    if rc:
        raise BoxError(f"could not create the user {box.user}: {err.decode(errors='replace').strip()}")


async def _ensure_dirs(box: Box) -> None:
    uid = _uid(box) if _is_root() else os.getuid()
    box.dir.mkdir(parents=True, exist_ok=True)
    # A directory left by another owner (a box removed without purge, or a changed index) is taken over whole.
    if _is_root() and box.profile_dir.exists() and box.profile_dir.stat().st_uid != uid:
        await _run("chown", "-R", f"{uid}:{uid}", str(box.dir), timeout=300)
    for d, mode in ((box.dir, 0o700), (box.profile_dir, 0o700), (box.downloads_dir, 0o750),
                    (box.output_dir, 0o750), (box.state_dir, 0o750), (_logs(box), 0o750), (_home(box), 0o700),
                    (run_dir(box), 0o700)):
        d.mkdir(parents=True, exist_ok=True)
        d.chmod(mode)
        if _is_root() and d.stat().st_uid != uid:
            os.chown(d, uid, uid)
    pw = run_dir(box) / "vncpasswd"
    _write_private(pw, secrets.vnc_password_file(secrets.box_password(box.name)), uid)


def _write_private(p: Path, data: bytes, uid: int, gid: int | None = None) -> None:
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(p, 0o600)
    if _is_root():
        os.chown(p, uid, uid if gid is None else gid)


def xauthority_entry(display_number: int, cookie: bytes) -> bytes:
    """One Xauthority record that matches any host name (FamilyWild) for the given display."""
    def field(value: bytes) -> bytes:
        return struct.pack(">H", len(value)) + value
    return (struct.pack(">H", 0xFFFF) + field(b"") + field(str(display_number).encode())
            + field(b"MIT-MAGIC-COOKIE-1") + field(cookie))


def _write_prefs(box: Box) -> None:
    """Point Chromium's downloads at the box's folder and keep its session cookies. Only called while the
    browser is not running.

    ``session.restore_on_startup = 1`` is "continue where you left off". Chromium keeps session cookies
    (no expiry date: many logins) across a restart only when its startup setting is that one; the
    ``--restore-last-session`` flag gives the same on the normal start, but the blank start after a failed
    restore runs without it and would delete them for good.
    """
    prefs_path = profiles.folder(box) / "Preferences"
    try:
        prefs = json.loads(prefs_path.read_text())
    except (OSError, ValueError):
        prefs = {}
    wanted = str(box.downloads_dir)
    download = prefs.setdefault("download", {})
    if (download.get("default_directory") == wanted and prefs_path.exists()
            and prefs.get("profile", {}).get("exit_type") in (None, "Normal")
            and prefs.get("session", {}).get("restore_on_startup") == 1):
        return
    prefs.setdefault("session", {})["restore_on_startup"] = 1
    download.update({"default_directory": wanted, "prompt_for_download": False, "directory_upgrade": True})
    prefs.setdefault("savefile", {})["default_directory"] = wanted
    prefs.setdefault("browser", {})["check_default_browser"] = False
    prefs.setdefault("profile", {}).update({"exit_type": "Normal", "exited_cleanly": True})
    prefs_path.parent.mkdir(parents=True, exist_ok=True)
    prefs_path.write_text(json.dumps(prefs))
    if _is_root():
        for p in (prefs_path.parent, prefs_path):
            os.chown(p, _uid(box), _uid(box))


def xrdp_ini(box: Box, bind: str, rdp_dir: Path) -> str:
    """xrdp configuration for one box: one listener, one session type, straight to the box's Xvnc.

    ``autorun`` plus ``password=ask`` means: when the RDP client sends credentials with the connection
    (FreeRDP ``/p:``, Remmina, a saved password in Windows' client) xrdp skips its own login window and
    uses that password as the VNC password. The user name is not used (``username=na``). A client that
    sends no password gets xrdp's login window with a single password field.

    The screen keeps its size: Xvnc refuses to be resized, and xrdp then resizes the client's window
    instead. That needs the ``drdynvc`` channel; with it disabled xrdp 0.10.1 crashes on a client whose
    size differs from the screen's.
    """
    return f"""; Generated by TrumanBox for box "{box.name}". Do not edit: it is rewritten on every start.
[Globals]
ini_version=1
fork=true
port=tcp://{bind}:{box.rdp_port}
tcp_nodelay=true
tcp_keepalive=true
security_layer=negotiate
crypt_level=high
certificate={rdp_dir / "cert.pem"}
key_file={rdp_dir / "key.pem"}
ssl_protocols=TLSv1.2, TLSv1.3
autorun=box
allow_channels=true
allow_multimon=false
bitmap_cache=true
bitmap_compression=true
bulk_compression=true
max_bpp=32
new_cursors=true
use_fastpath=both
enable_token_login=false
ls_title=trumanbox: {box.name}
ls_top_window_bg_color=101418
ls_bg_color=1c2128
ls_width=350
ls_height=260
ls_label_x_pos=30
ls_label_width=70
ls_input_x_pos=110
ls_input_width=210
ls_input_y_pos=110
ls_btn_ok_x_pos=142
ls_btn_ok_y_pos=200
ls_btn_ok_width=85
ls_btn_ok_height=30
ls_btn_cancel_x_pos=237
ls_btn_cancel_y_pos=200
ls_btn_cancel_width=85
ls_btn_cancel_height=30

[Logging]
LogFile={rdp_dir / box.name}.log
LogLevel=INFO
EnableSyslog=false
EnableConsole=false

[Channels]
rdpdr=false
rdpsnd=false
drdynvc=true
cliprdr=true
rail=false
xrdpvr=false

[box]
name={box.name}
lib=libvnc.so
ip=127.0.0.1
port={box.vnc_port}
username=na
password=ask
"""


# ---------------------------------------------------------------- starting the three processes

async def _start_display(box: Box) -> None:
    width, height = _screen_size(box)
    for stale in (f"/tmp/.X{box.index}-lock", f"/tmp/.X11-unix/X{box.index}"):
        Path(stale).unlink(missing_ok=True)
    uid = _uid(box) if _is_root() else os.getuid()
    _write_private(_xauth(box), xauthority_entry(box.index, os.urandom(16)), uid)
    argv = [
        "Xvnc", box.display,
        "-geometry", f"{width}x{height}", "-depth", "24", "-dpi", "96",
        "-rfbport", str(box.vnc_port), "-localhost",
        "-SecurityTypes", "VncAuth", "-PasswordFile", str(run_dir(box) / "vncpasswd"),
        "-auth", str(_xauth(box)), "-nolisten", "tcp",
        "-AlwaysShared",             # the web viewer and RDP can be connected at the same time
        "-AcceptSetDesktopSize=0",   # a viewer must not resize the screen under the agent
        "-desktop", f"trumanbox-{box.name}",
    ]
    node = gpu_render_node()
    if node is not None:  # DRI3 on the GPU: without it Mesa falls back to software (llvmpipe) on this screen
        argv += ["-rendernode", str(node)]
    await _spawn(box, "display", argv, _env(box), _gpu_user(box))
    if node is not None and not await _wait(lambda: _display_ok(box), 15):
        log.warning("box %s: the screen did not start with the GPU (%s); starting it without", box.name,
                    _tail(_logs(box) / "display.log"))
        await _kill(box, "display")
        await _spawn(box, "display", argv[:-2], _env(box), _as_user(box))
    if not await _wait(lambda: _display_ok(box), 15):
        detail = _tail(_logs(box) / "display.log")
        await _kill(box, "display")
        raise BoxError(f"the screen of box {box.name} did not start: {detail}")


def gpu_render_node() -> Path | None:
    """The host GPU's render node when it was passed in (``--device /dev/dri``), else None.

    Without it WebGL is rendered in software (llvmpipe): it works, slower. TRUMANBOX_GPU=off leaves the GPU
    unused even when it is there.
    """
    if os.environ.get("TRUMANBOX_GPU", "auto").lower() in ("off", "0", "no", "false"):
        return None
    nodes = sorted(Path("/dev/dri").glob("renderD*"))
    return nodes[0] if nodes else None


def _gpu_user(box: Box) -> dict:
    """_as_user, plus the GPU device's group, for the two processes that render on it: the screen and the browser."""
    kw = _as_user(box)
    node = gpu_render_node()
    if kw and node is not None:
        try:
            gid = node.stat().st_gid
        except OSError:
            return kw
        if gid != 0:  # never the root group (a device left as root:root, mode 666, needs no group anyway)
            kw["extra_groups"] = [gid]
    return kw


def browser_args(box: Box, width: int, height: int, sandbox: bool, restore: bool = True) -> list[str]:
    args = [
        f"--user-data-dir={box.profile_dir}",
        # The profile agents use (trumanbox/profiles.py). Without it Chrome opens whichever it used last.
        f"--profile-directory={profiles.pinned(box)}",
        f"--remote-debugging-port={box.cdp_port}",
        "--remote-debugging-address=127.0.0.1",
        # No keyring in a container: cookies and saved passwords are protected by file permissions only.
        "--password-store=basic",
        "--no-first-run", "--no-default-browser-check",
        "--disable-search-engine-choice-screen",
        "--disable-features=OptimizationGuideOnDeviceModel,Translate,OptimizationHints,MediaRouter",
        # Several agents work in windows that are covered by other windows: keep those rendering.
        "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
        "--hide-crash-restore-bubble",
        "--window-position=0,0", f"--window-size={width},{height}",
        "--ozone-platform=x11",
    ]
    if not sandbox:
        args.append("--no-sandbox")
    if not box.chrome_sync:  # this box only: the policy files that could do it are shared by every box
        args.append("--disable-sync")
    # WebGL through ANGLE on EGL (Mesa): on the GPU when the container has one (gpu_render_node), else in
    # software (llvmpipe), as on any Linux machine without a graphics card. Without these flags there is no
    # WebGL at all, and some sites (bank logins among them) treat that as a bot.
    args += ["--use-gl=angle", "--use-angle=gl-egl", "--ignore-gpu-blocklist"]
    if gpu_render_node() is not None:
        args.append("--enable-gpu-rasterization")
    else:  # software WebGL only: drawing every page through llvmpipe costs about ten times the CPU
        args += ["--disable-gpu-compositing", "--disable-gpu-rasterization"]
    args += shlex.split(os.environ.get("TRUMANBOX_CHROMIUM_ARGS", ""))
    if restore:  # the windows the browser had when it last exited, and no extra blank one
        return args + ["--restore-last-session"]
    return args + ["about:blank"]


async def _cdp_http(box: Box, method: str, path: str, timeout: float = 3) -> bytes | None:
    """Body of a 200 answer from Chromium's DevTools HTTP endpoint, or None."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", box.cdp_port), timeout)
    except (OSError, asyncio.TimeoutError):
        return None
    try:
        writer.write(f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{box.cdp_port}\r\n"
                     f"Connection: close\r\n\r\n".encode())
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
        if b" 200 " not in head.split(b"\r\n", 1)[0]:
            return None
        # Chrome keeps the connection open whatever "Connection: close" says: read Content-Length bytes,
        # not until the end of the stream (that waited for the timeout and gave up, every time).
        length = re.search(rb"(?im)^content-length:\s*(\d+)", head)
        if length:
            return await asyncio.wait_for(reader.readexactly(int(length.group(1))), timeout)
        raw = b""
        while chunk := await asyncio.wait_for(reader.read(65536), timeout):
            raw += chunk
        return raw
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        return None
    finally:
        writer.close()


_RESTORE_WAIT_S = 3.0


async def _ensure_window(box: Box) -> bool:
    """A browser with no window is no use to a person: open a blank one if, a few seconds after the
    start, nothing was restored and Chromium opened nothing itself. True if one was opened."""
    for _ in range(int(_RESTORE_WAIT_S / 0.25)):  # restored windows appear a moment after CDP answers
        body = await _cdp_http(box, "GET", "/json/list")
        try:
            if any(t.get("type") == "page" for t in json.loads(body or b"")):
                return False
        except (ValueError, AttributeError):
            return False  # not answering as expected: leave it alone
        await asyncio.sleep(0.25)
    return await _cdp_http(box, "PUT", "/json/new?about:blank") is not None


_background: set = set()  # tasks that outlive the call that started them


async def _window_check(box: Box) -> None:
    try:
        if await _ensure_window(box):
            log.info("box %s: no windows to restore, opened a blank one", box.name)
    except Exception:  # noqa: BLE001
        log.exception("box %s: window check failed", box.name)


def _set_session_aside(box: Box) -> None:
    """Move the saved windows out of the way (to ``Sessions.failed``) before a blank start.

    The profile's startup setting reopens the last windows even without ``--restore-last-session``, and a
    blank start comes after those windows took the browser down. The cookies are kept; the old window list
    is kept only for a look by hand. Recent Chromium also writes an encrypted copy of the window list
    (``Sessions_Encrypted``): it goes aside too, whichever of the two a version reads.
    """
    for name in ("Sessions", "Sessions_Encrypted"):
        sessions = profiles.folder(box) / name
        if not sessions.is_dir():
            continue
        aside = sessions.with_name(name + ".failed")
        shutil.rmtree(aside, ignore_errors=True)
        sessions.rename(aside)


async def _start_browser(box: Box, restore: bool = True) -> None:
    """Start Chromium and wait until CDP answers.

    With ``restore`` it reopens the windows of its last session. If it does not come up that way (a
    restored page that takes the browser down with it), it is started once more with a blank window: the
    saved windows are set aside first, the cookies (session ones too) are kept.
    """
    width, height = _screen_size(box)
    box = _with_profile(box)

    async def answering() -> bool:
        return await cdp_version(box, 2) is not None

    for attempt in ((True, False) if restore else (False,)):
        for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            (box.profile_dir / name).unlink(missing_ok=True)
        _write_prefs(box)
        _write_policy(not _sandbox)  # this box's folders in the file:// allowlist, before the browser reads it
        _write_profile_rules(box)
        if not attempt:
            _set_session_aside(box)
        argv = [browser_path()] + browser_args(box, width, height, bool(_sandbox), attempt)
        await _spawn(box, "browser", argv, _env(box), _gpu_user(box))
        if await _wait(answering, 60, 0.5):
            await _record_profile_context(box)
            if attempt:  # in the background: a wake answers as soon as the browser does
                task = asyncio.ensure_future(_window_check(box))
                _background.add(task)
                task.add_done_callback(_background.discard)
            return
        detail = _tail(_logs(box) / "browser.log")
        await _kill(box, "browser")
        if attempt:
            log.warning("box %s: the browser did not start with its last windows (%s); starting it blank",
                        box.name, detail)
    raise BoxError(f"the browser of box {box.name} did not start: {detail}")


# ---------------------------------------------------------------- Chrome profiles (trumanbox/profiles.py)

_PROFILE_CONTEXT = "chrome-context.json"


def _with_profile(box: Box) -> Box:
    """The box as config.toml has it now (its pin may have changed since the caller got it), pinned.

    A box with no pin yet is pinned here, once, to the profile its browser would open anyway (``profiles.guess``):
    after that, opening another profile by hand no longer changes where agents land after a restart."""
    try:
        current = config.load().boxes.get(box.name)
    except Exception:  # noqa: BLE001 - a broken config.toml must not stop the browser
        current = None
    if current is None:
        return box
    if not current.chrome_profile:
        folder = profiles.guess(current)
        pinned = config.pin_chrome_profile(current.name, folder)
        if pinned is not None and pinned.chrome_profile:
            log.info("box %s: Chrome profile pinned to %r (the one it opened last)", box.name, folder)
            current = pinned
    return current


def _write_profile_rules(box: Box) -> None:
    """``chrome_sync = false``: no new profiles in this box (``--disable-sync`` in browser_args does the rest).
    Undone when it goes back to true."""
    try:
        profiles.set_add_person(box, box.chrome_sync, _uid(box) if _is_root() else None)
    except OSError as exc:
        log.warning("box %s: could not update Local State: %s", box.name, exc)


async def _browser_ws(box: Box, calls: list[tuple[str, dict]]) -> list[dict]:
    """Run browser-level CDP calls in order on a short connection; their results ({} on an error)."""
    import aiohttp
    url = (await cdp_version(box) or {}).get("webSocketDebuggerUrl")
    if not url:
        return []
    out: list[dict] = []
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
            async with http.ws_connect(url, max_msg_size=0) as ws:
                for n, (method, params) in enumerate(calls, 1):
                    await ws.send_str(json.dumps({"id": n, "method": method, "params": params}))
                    async for frame in ws:
                        msg = json.loads(frame.data)
                        if msg.get("id") == n:
                            out.append(msg.get("result") or {})
                            break
    except (aiohttp.ClientError, OSError, asyncio.TimeoutError, ValueError) as exc:
        log.info("box %s: CDP call failed: %r", box.name, exc)
    return out


async def _record_profile_context(box: Box) -> None:
    """Right after a start only the pinned profile is open, so CDP's default context is that profile's.
    Its id (with the browser's identity, the debugger URL) goes to the run directory for ``keep_profile``."""
    url = (await cdp_version(box) or {}).get("webSocketDebuggerUrl")
    if not url:
        return
    context = None
    for _ in range(10):  # the profile loads a moment after CDP answers
        got = await _browser_ws(box, [("Target.getBrowserContexts", {})])
        context = got[0].get("defaultBrowserContextId") if got else None
        if context:
            break
        await asyncio.sleep(0.3)
    record = run_dir(box) / _PROFILE_CONTEXT
    try:
        if context:
            record.write_text(json.dumps({"browser": url, "context": context, "profile": profiles.pinned(box)}))
        else:
            record.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("box %s: could not record the profile's CDP context: %s", box.name, exc)


async def keep_profile(box: Box) -> str:
    """Make the pinned profile the one a new CDP target opens in; called before an agent opens a tab.

    Chrome opens new targets in the profile of the window used last. If a person brought another profile's
    window forward, one of the pinned profile's tabs is activated (that makes it the last used); if it has no
    window left, the browser is asked for one, the way a second ``chrome --profile-directory`` launch does.
    Returns what was done: "ok", "activated", "opened" or "unknown" (no record of this browser's start)."""
    try:
        record = json.loads((run_dir(box) / _PROFILE_CONTEXT).read_text())
    except (OSError, ValueError):
        return "unknown"
    url = (await cdp_version(box) or {}).get("webSocketDebuggerUrl")
    if not url:
        return "unknown"
    if record.get("browser") != url:
        return "unknown"
    wanted = record.get("context")
    got = await _browser_ws(box, [("Target.getBrowserContexts", {}), ("Target.getTargets", {})])
    other = got[0].get("defaultBrowserContextId") if got else None
    if len(got) < 2 or other in (None, wanted):
        return "ok"
    pages = [t for t in got[1].get("targetInfos", []) if t.get("type") == "page"
             and t.get("browserContextId") == wanted]
    if pages:
        await _browser_ws(box, [("Target.activateTarget", {"targetId": pages[0]["targetId"]})])
        how = "activated"
    else:
        # No window of it: Chrome may even have unloaded the profile, and it comes back with a new context id.
        argv = [browser_path(), f"--user-data-dir={box.profile_dir}",
                f"--profile-directory={record.get('profile') or profiles.pinned(box)}", "about:blank"]
        await _run(*argv, env=_env(box), ids=_as_user(box), timeout=15)
        how = "opened"
    for _ in range(30):
        got = await _browser_ws(box, [("Target.getBrowserContexts", {})])
        now = got[0].get("defaultBrowserContextId") if got else None
        if now and now != other:
            if now != wanted:  # the pinned profile's new id, from the window just opened in it
                record["context"] = now
                with contextlib.suppress(OSError):
                    (run_dir(box) / _PROFILE_CONTEXT).write_text(json.dumps(record))
            break
        await asyncio.sleep(0.1)
    log.info("box %s: another Chrome profile was in front; %s a window of the pinned one", box.name, how)
    return how


async def _start_rdp(box: Box) -> bool:
    if not shutil.which("xrdp", path=_PATH):
        return False
    ids = _rdp_ids()
    ini = Path(f"{_rdp_dir() / box.name}.ini")
    _write_private(ini, xrdp_ini(box, config.load().bind, _rdp_dir()).encode(),
                   ids["user"] if ids else os.getuid(), ids["group"] if ids else None)
    await _spawn(box, "rdp", ["xrdp", "--nodaemon", "--config", str(ini)], {"PATH": _PATH}, ids)

    async def listening() -> bool:
        return _rdp_ok(box)
    if await _wait(listening, 10):
        return True
    log.warning("xrdp for box %s did not start: %s", box.name, _tail(_logs(box) / "rdp.log"))
    await _kill(box, "rdp")
    return False


# ---------------------------------------------------------------- public interface

def _lock(box: Box) -> asyncio.Lock:
    return _locks.setdefault(box.name, asyncio.Lock())


async def status(box: Box) -> dict[str, bool]:
    """``{"display": bool, "browser": bool, "rdp": bool}``: what is answering right now."""
    display, version = await asyncio.gather(_display_ok(box), cdp_version(box))
    return {"display": display, "browser": version is not None, "rdp": _rdp_ok(box)}


def wanted(box: Box) -> bool:
    """False after an explicit ``stop``: the supervisor leaves such a box alone until it is started again."""
    return not _stopped_marker(box).exists()


def asleep(box: Box) -> bool:
    """True while the box sleeps: its browser was stopped because nobody was using it."""
    return _asleep_marker(box).exists()


def sleep_info(box: Box) -> dict:
    """What the sleep marker says: ``{"why": "new" | "idle" | "manual" | "memory", "freed_mb": float}``.
    Empty when the box is awake (or the marker is an old, empty one)."""
    try:
        info = json.loads(_asleep_marker(box).read_text() or "{}")
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def _mark_asleep(box: Box, why: str, freed_mb: float | None = None) -> None:
    info: dict = {"why": why, "since": int(time.time())}
    if freed_mb is not None:
        info["freed_mb"] = freed_mb
    _asleep_marker(box).write_text(json.dumps(info))


def touch(box: Box, person: bool = False) -> None:
    """Somebody is using the box (a tool call, a person's input): the idle clock starts again. ``person``:
    it was a person on the screen (viewer input, an RDP client), which also keeps agents' windows open."""
    _activity[box.name] = time.time()
    if person:
        _person_activity[box.name] = _activity[box.name]


def person_seen(box: Box) -> float | None:
    """``time.time()`` of the last sign of a person on the box's screen (viewer input, an RDP client), or None.
    The session reaper counts it as use of every session of the box: the person may be in any of its windows."""
    return _person_activity.get(box.name)


def idle_seconds(box: Box) -> float:
    """Seconds since the last sign of use (since this process first saw the box, if there was none)."""
    return time.time() - _activity.setdefault(box.name, time.time())


async def sleep(box: Box, why: str = "idle") -> bool:
    """Stop the box's browser to free its memory; the screen and RDP stay up. True if it went to sleep.

    Chromium exits cleanly (cookies and the session reach the disk). The next ``ensure_up`` or ``revive``
    starts it again with the windows it had. ``why`` ("idle", "manual", "memory") and the memory the
    browser was using are kept in the marker (``sleep_info``).
    """
    async with _lock(box):
        if not wanted(box) or asleep(box) or not run_dir(box).is_dir():
            return False
        before = await memory_mb(box, max_age=0)
        if box.state_dir.is_dir():
            _mark_asleep(box, why)
        await _kill(box, "browser", grace=10)
        after = await memory_mb(box, max_age=0)
        freed = round(before - (after or 0), 1) if before else None
        if box.state_dir.is_dir() and freed is not None and freed > 0:
            _mark_asleep(box, why, freed)
        log.info("box %s: asleep (%s; browser stopped, about %s MB freed, profile intact, screen and RDP "
                 "still up)", box.name, why, "?" if freed is None else round(freed))
        return True


async def start_asleep(box: Box) -> list[str]:
    """Bring up a new box without its browser: screen and RDP now, Chromium on the first use.

    A box nobody has used yet would hold some 300 MB for nothing. It is marked asleep ("new"), so every
    way of waking a box applies to it: an MCP browser call, the viewer, an RDP client, ``start``.
    """
    box.state_dir.mkdir(parents=True, exist_ok=True)
    if not asleep(box):
        _mark_asleep(box, "new")
    return await revive(box, wake=False)


def container_memory() -> dict:
    """Memory of the whole container: ``{"used_mb", "limit_mb", "percent"}``.

    From cgroup v2 (``memory.current`` minus the file cache the kernel can drop at once, against
    ``memory.max``). Without a limit, or without cgroup v2, the machine's own numbers stand in: what is
    not ``MemAvailable``, against ``MemTotal``. ``percent`` is None when neither can be read.
    """
    used = limit = None
    root = Path(os.environ.get("TRUMANBOX_CGROUP", "/sys/fs/cgroup"))
    try:
        raw = (root / "memory.max").read_text().strip()
        if raw != "max":
            limit = int(raw)
            used = int((root / "memory.current").read_text())
            for line in (root / "memory.stat").read_text().splitlines():
                if line.startswith("inactive_file "):
                    used = max(0, used - int(line.split()[1]))
    except (OSError, ValueError):
        used = limit = None
    if not limit:
        try:
            info = {line.split(":")[0]: int(line.split()[1]) * 1024
                    for line in Path(os.environ.get("TRUMANBOX_MEMINFO", "/proc/meminfo")).read_text().splitlines()
                    if line.startswith(("MemTotal:", "MemAvailable:"))}
            limit, used = info["MemTotal"], info["MemTotal"] - info["MemAvailable"]
        except (OSError, ValueError, KeyError, IndexError):
            return {"used_mb": None, "limit_mb": None, "percent": None}
    return {"used_mb": round(used / 1048576, 1), "limit_mb": round(limit / 1048576, 1),
            "percent": round(100 * used / limit, 1) if limit else None}


async def revive(box: Box, wake: bool = True) -> list[str]:
    """Find what is down and restart only that. Returns what was done; an empty list means all was well.

    A sleeping box wakes up, unless ``wake`` is false: then only its screen and RDP are looked after.
    """
    async with _lock(box):
        actions: list[str] = []
        await ensure_host()
        await _ensure_user(box)
        await _ensure_dirs(box)
        was_asleep = asleep(box)
        if was_asleep and not wake:
            if not await _display_ok(box):
                await _kill(box, "display")
                await _start_display(box)
                actions.append("display: was down, started")
            if not _rdp_ok(box):
                await _kill(box, "rdp")
                actions.append("rdp: was down, started" if await _start_rdp(box)
                               else "rdp: could not be started (the box works without it)")
            return actions
        _stopped_marker(box).unlink(missing_ok=True)

        if not await _display_ok(box):
            hung = _pid(box, "display") is not None
            await _kill(box, "browser")  # it was drawing on the screen that is gone
            await _kill(box, "display")
            await _start_display(box)
            actions.append(f"display: {'not answering, restarted' if hung else 'was down, started'}")

        if await cdp_version(box) is None:
            hung = await _kill(box, "browser")
            await _start_browser(box)  # with the windows of its last session, whatever ended it
            if was_asleep and not hung:
                actions.append("browser: was asleep, woken up (its windows were restored)")
            else:
                actions.append(f"browser: {'not answering, restarted' if hung else 'was down, started'}"
                               " (profile and cookies untouched, its windows restored)")
        _asleep_marker(box).unlink(missing_ok=True)
        _activity[box.name] = time.time()

        if not _rdp_ok(box):
            await _kill(box, "rdp")
            if await _start_rdp(box):
                actions.append("rdp: was down, started")
            else:
                actions.append("rdp: could not be started (the box works without it)")
        if actions:
            log.info("box %s: %s", box.name, "; ".join(actions))
        return actions


async def restart_browser(box: Box) -> bool:
    """Restart a running browser so it reads the box's Chrome settings again (its pinned profile, sync): it
    exits the normal way (cookies written) and comes back with its windows. A box that is asleep or stopped
    is left alone: it uses them at its next start. True if it was restarted."""
    async with _lock(box):
        if await cdp_version(box) is None:
            return False
        await _kill(box, "browser")
        await _start_browser(box)
        _activity[box.name] = time.time()
        log.info("box %s: browser restarted for its new Chrome profile settings", box.name)
        return True


async def ensure_up(box: Box) -> None:
    """Start whatever is not running, waking the box if it sleeps. Returns when CDP answers."""
    if await _display_ok(box) and await cdp_version(box) is not None and wanted(box) and not asleep(box):
        return
    await revive(box)


async def stop(box: Box) -> None:
    """Stop the box and remember it, so the supervisor does not bring it back."""
    async with _lock(box):
        await _halt(box)
        if box.state_dir.is_dir():
            _stopped_marker(box).touch()
        _asleep_marker(box).unlink(missing_ok=True)  # stopped is the stronger word


async def shutdown(box: Box) -> None:
    """Stop the box's processes without marking it as stopped (daemon exit)."""
    async with _lock(box):
        await _halt(box)


async def _halt(box: Box) -> None:
    if not run_dir(box).is_dir():
        return
    await _kill(box, "rdp", grace=2)
    await _kill(box, "browser")  # a clean exit first: that is when Chromium writes its cookies
    await _kill(box, "display", grace=3)
    for stale in (f"/tmp/.X{box.index}-lock", f"/tmp/.X11-unix/X{box.index}"):
        Path(stale).unlink(missing_ok=True)


async def reset(box: Box) -> None:
    """Wipe the box's data: stop it and delete its profile, downloads, output and state (logs and the
    box user's home included). The Linux user, the password and the configuration stay, so
    ``start_asleep`` brings it back as a new box with the same name, settings, ports and password."""
    async with _lock(box):
        await _halt(box)
        if box.dir.exists():
            for child in box.dir.iterdir():
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
        for kind in ("display", "browser", "rdp"):
            _pidfile(box, kind).unlink(missing_ok=True)
    _activity.pop(box.name, None)
    _memory.pop(box.name, None)


async def remove(box: Box, purge: bool = False) -> None:
    """Stop the box and delete its Linux user. The data stays (owned by root) unless ``purge``."""
    await shutdown(box)
    shutil.rmtree(run_dir(box), ignore_errors=True)
    for leftover in _rdp_dir().glob(f"{box.name}.*"):
        leftover.unlink(missing_ok=True)
    if _is_root():
        try:
            pwd.getpwnam(box.user)
            await _run("userdel", box.user)
        except KeyError:
            pass
    if purge:
        shutil.rmtree(box.dir, ignore_errors=True)
    elif box.dir.exists() and _is_root():
        # Otherwise the next box that gets this index (and so this uid) could read the old profile.
        await _run("chown", "-R", "0:0", str(box.dir), timeout=300)
    _locks.pop(box.name, None)
    _activity.pop(box.name, None)
    _memory.pop(box.name, None)


def screen_clients(box: Box) -> int:
    """How many clients are connected to the box's screen: web viewers and RDP sessions alike (both
    reach it as VNC connections to its Xvnc). Read from /proc, nothing connects."""
    suffix = f":{box.vnc_port:04X}"
    count = 0
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            rows = Path(table).read_text().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            cols = row.split()
            if len(cols) > 3 and cols[3] == "01" and cols[1].endswith(suffix):
                count += 1
    return count


def _box_pids(box: Box) -> list[int]:
    """Every process of the box: those of its Linux user (as root), or of its three process sessions."""
    leaders = {pid for pid in (_pid(box, kind) for kind in KINDS) if pid}
    uid = _uid(box) if _is_root() else None
    pids = []
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            if uid is not None and entry.stat().st_uid == uid:
                pids.append(int(entry.name))
                continue
            sid = int(Path(entry.path, "stat").read_text().rsplit(")", 1)[1].split()[3])
        except (OSError, ValueError, IndexError):
            continue
        if sid in leaders:
            pids.append(int(entry.name))
    return pids


def _rss_private_kb(pid: int) -> int:
    """Fallback when smaps_rollup cannot be read: anonymous and shared-memory resident pages."""
    total = 0
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith(("RssAnon:", "RssShmem:")):
                total += int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return total


_PSS_SCRIPT = 'for p in "$@"; do echo "pid $p"; cat "/proc/$p/smaps_rollup" 2>/dev/null; done; true'


async def memory_mb(box: Box, max_age: float = 10) -> float | None:
    """Memory the box is using, in MB: the PSS (private memory plus its share of shared pages) of all
    the processes of its screen and browser. None when nothing runs.

    Cached for a few seconds: the kernel walks every page table to answer. In the container the daemon
    is root without CAP_SYS_PTRACE and may not read another user's smaps_rollup, so the box user reads
    its own; a process that still refuses is counted by its resident anonymous and shared memory.
    """
    cached = _memory.get(box.name)
    if cached and time.monotonic() - cached[0] < max_age:
        return cached[1]
    pids = _box_pids(box)
    pss: dict[int, int] = {}
    if pids:
        _, out, _ = await _run("sh", "-c", _PSS_SCRIPT, "sh", *map(str, pids), ids=_as_user(box), timeout=10)
        current = None
        for line in out.decode(errors="replace").splitlines():
            if line.startswith("pid "):
                current = int(line.split()[1])
            elif line.startswith("Pss:") and current is not None:
                pss[current] = int(line.split()[1])
    total = sum(pss[pid] if pid in pss else _rss_private_kb(pid) for pid in pids)
    value = round(total / 1024, 1) if pids else None
    _memory[box.name] = (time.monotonic(), value)
    return value


async def screenshot(box: Box, max_width: int | None = None) -> bytes:
    """PNG of the whole screen (all windows, as a person sees it), optionally scaled down to ``max_width``."""
    if not await _display_ok(box):
        raise BoxError(f"box {box.name} has no screen up")
    width, _ = _screen_size(box)
    scale = ""
    if max_width and 16 <= int(max_width) < width:
        scale = f" | pamscale -xsize {int(max_width)}"
    pipeline = f"xwd -root -silent | xwdtopnm 2>/dev/null{scale} | pnmtopng 2>/dev/null"
    rc, out, err = await _run("sh", "-c", pipeline, env=_env(box), ids=_as_user(box), timeout=20)
    if not out.startswith(b"\x89PNG"):
        raise BoxError(f"could not capture the screen of box {box.name}: {err.decode(errors='replace')[-200:]}")
    return out


async def screen_image(box: Box, edge: int | None = None, jpeg: int | None = None) -> tuple[bytes, tuple[int, int]]:
    """The whole screen for an agent: scaled to fit ``edge`` pixels on its long edge, as JPEG at quality ``jpeg``
    (PNG without it). Returns the image and the screen's own size, so clicks can be mapped back."""
    if not await _display_ok(box):
        raise BoxError(f"box {box.name} has no screen up")
    width, height = _screen_size(box)
    scale = f" | pamscale -xysize {int(edge)} {int(edge)}" if edge and max(width, height) > int(edge) else ""
    encode = f"pnmtojpeg -quality {int(jpeg)}" if jpeg else "pnmtopng"
    pipeline = f"xwd -root -silent | xwdtopnm 2>/dev/null{scale} | {encode} 2>/dev/null"
    rc, out, err = await _run("sh", "-c", pipeline, env=_env(box), ids=_as_user(box), timeout=20)
    if not (out.startswith(b"\x89PNG") or out.startswith(b"\xff\xd8")):
        raise BoxError(f"could not capture the screen of box {box.name}: {err.decode(errors='replace')[-200:]}")
    return out, (width, height)


async def _xdo(box: Box, *args: str, data: bytes | None = None, timeout: float = 30) -> None:
    if not await _display_ok(box):
        raise BoxError(f"box {box.name} has no screen up")
    rc, _, err = await _run("xdotool", *args, env=_env(box), ids=_as_user(box), data=data, timeout=timeout)
    if rc:
        raise BoxError(f"xdotool failed on box {box.name}: {err.decode(errors='replace').strip()[-200:]}")


POINTER_STEPS = 6


async def _focus_something(box: Box) -> None:
    """Without a window manager nobody hands out keyboard focus. If no window has it, give it to the top one."""
    env, ids = _env(box), _as_user(box)
    rc, out, _ = await _run("xdotool", "getwindowfocus", env=env, ids=ids, timeout=4)
    if rc == 0 and out.strip() not in (b"", b"0", b"1"):
        rc, geo, _ = await _run("xdotool", "getwindowgeometry", out.strip().decode(), env=env, ids=ids, timeout=4)
        match = re.search(rb"Geometry: (\d+)x(\d+)", geo)
        if rc == 0 and match and int(match.group(1)) >= 200:
            return
    rc, tree, _ = await _run("xwininfo", "-root", "-children", env=env, ids=ids, timeout=4)
    for line in tree.decode(errors="replace").splitlines():  # top of the stack first
        match = re.match(r"\s+(0x[0-9a-f]+) .* (\d+)x(\d+)\+", line)
        if match and int(match.group(2)) >= 400 and int(match.group(3)) >= 300 and "has no name" not in line:
            await _run("xdotool", "windowfocus", match.group(1), env=env, ids=ids, timeout=4)
            return


async def screen_click(box: Box, x: int, y: int, button: str = "left", double: bool = False) -> None:
    """Real mouse click at screen pixel (x, y)."""
    if button not in _BUTTONS:
        raise BoxError("button is left, middle or right")
    width, height = _screen_size(box)
    x, y = int(x), int(y)
    if not (0 <= x < width and 0 <= y < height):
        raise BoxError(f"({x}, {y}) is outside the {width}x{height} screen")
    await _xdo(box, "mousemove", "--sync", str(x), str(y),
               "click", "--repeat", "2" if double else "1", str(_BUTTONS[button]))


_pointer_at: dict[str, tuple[int, int]] = {}  # box name -> where the pointer was when we last looked


async def glide_pointer(box: Box, x: int, y: int, window: tuple[int, int, int, int], title: str = "",
                        person: bool = False) -> bool:
    """Move the screen's pointer to (x, y) in a few eased steps, for whoever is watching. It never
    clicks and never touches a window. Done only when the window on top of the screen is the caller's
    (``window`` is its x, y, width, height; ``title`` its page title) and, with a ``person`` on the
    screen, only if they have not moved the pointer since the last look. False when it was skipped."""
    width, height = _screen_size(box)
    x, y = int(x), int(y)
    if not (0 <= x < width and 0 <= y < height):
        return False
    env, ids = _env(box), _as_user(box)
    _, out, _ = await _run("sh", "-c", "xwininfo -root -children; xdotool getmouselocation",
                           env=env, ids=ids, timeout=4)
    text = out.decode(errors="replace")
    top = None
    for line in text.splitlines():  # top of the stack first
        match = re.match(r"\s+0x[0-9a-f]+ .* (\d+)x(\d+)\+(-?\d+)\+(-?\d+)", line)
        if match and int(match.group(1)) >= 400 and int(match.group(2)) >= 300 and "has no name" not in line:
            w, h, left, upper = map(int, match.groups())
            top = (left, upper, w, h) if not title.isascii() or title in line else None
            break
    here = re.search(r"x:(\d+) y:(\d+)", text)
    if top is None or here is None or any(abs(a - b) > 8 for a, b in zip(top, window)):
        return False
    start = (int(here.group(1)), int(here.group(2)))
    seen, _pointer_at[box.name] = _pointer_at.get(box.name), start
    if person and seen != start:
        return False  # the person is using the mouse: it is theirs
    moves: list[str] = []
    for i in range(1, POINTER_STEPS + 1):
        eased = 1 - (1 - i / POINTER_STEPS) ** 3
        moves += ["mousemove", str(round(start[0] + (x - start[0]) * eased)),
                  str(round(start[1] + (y - start[1]) * eased)), "sleep", "0.03"]
    rc, _, _ = await _run("xdotool", *moves[:-2], env=env, ids=ids, timeout=5)
    if rc == 0:
        _pointer_at[box.name] = (x, y)
    return rc == 0


async def vnc_connect(box: Box) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Connect to the box's Xvnc and authenticate with the box password.

    Returns the stream at the point where the client sends ClientInit. Raises ConnectionError or OSError.
    """
    reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", box.vnc_port), 5)
    try:
        await asyncio.wait_for(reader.readexactly(12), 5)
        writer.write(b"RFB 003.008\n")
        count = (await asyncio.wait_for(reader.readexactly(1), 5))[0]
        if count == 0:
            raise ConnectionError("the screen refused the connection")
        types = await asyncio.wait_for(reader.readexactly(count), 5)
        if 2 in types:
            writer.write(b"\x02")
            challenge = await asyncio.wait_for(reader.readexactly(16), 5)
            writer.write(secrets.vnc_response(secrets.box_password(box.name), challenge))
        elif 1 in types:
            writer.write(b"\x01")
        else:
            raise ConnectionError("the screen offers no authentication TrumanBox knows")
        if await asyncio.wait_for(reader.readexactly(4), 5) != b"\0\0\0\0":
            raise ConnectionError("the screen rejected the box password")
    except asyncio.IncompleteReadError as exc:
        writer.close()
        raise ConnectionError("the screen closed the connection") from exc
    except BaseException:
        writer.close()
        raise
    return reader, writer


_TYPE_SPLIT = re.compile(r"[\n\t]+|[^\n\t]+")


async def _paste(box: Box, text: str) -> None:
    """Put text on the box's clipboard and press ctrl+v. The clipboard keeps the text afterwards."""
    env, ids = _env(box), _as_user(box)
    try:
        owner = await asyncio.create_subprocess_exec(
            "xclip", "-quiet", "-selection", "clipboard", "-i", env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, **ids)
    except FileNotFoundError as exc:
        raise BoxError("typing text outside ASCII needs the xclip program") from exc
    try:
        owner.stdin.write(text.encode())
        await owner.stdin.drain()
        owner.stdin.close()
        await asyncio.sleep(0.25)  # xclip owns the clipboard from here until it is killed
        await _xdo(box, "key", "--clearmodifiers", "ctrl+v")
        await asyncio.sleep(0.4)
    finally:
        if owner.returncode is None:
            owner.kill()
        await owner.wait()


async def clear_clipboard(box: Box) -> None:
    """Empty the box's clipboard and primary selection (xclip keeps serving an empty one in the background
    until something else is copied)."""
    env, ids = _env(box), _as_user(box)
    for selection in ("clipboard", "primary"):
        try:
            proc = await asyncio.create_subprocess_exec(
                "xclip", "-selection", selection, "-i", "/dev/null", env=env, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, **ids)
        except FileNotFoundError as exc:
            raise BoxError("emptying the clipboard needs the xclip program") from exc
        await asyncio.wait_for(proc.wait(), 5)


async def screen_type(box: Box, text: str, delay_ms: int | None = None) -> None:
    """Type text into whatever has the keyboard focus. Any Unicode text. ``delay_ms`` is the pause
    between keys (the box's pace, trumanbox/mcp/pace.py); None is the fast default.

    Enter and Tab are always real key presses, and so is a stretch of plain ASCII. A stretch (between
    Enters and Tabs) with any other character in it is pasted through the clipboard instead:
    ``xdotool type`` re-points one spare key at each new character and Chromium does not follow, so text
    outside ASCII would come out wrong. Pasting replaces what the box's clipboard held.
    """
    if not text:
        return
    await _focus_something(box)
    for part in _TYPE_SPLIT.findall(text.replace("\r\n", "\n").replace("\r", "\n")):
        if part.isascii() and all(c in "\n\t" or " " <= c for c in part):
            delay = 12 if delay_ms is None else max(0, int(delay_ms))
            await _xdo(box, "type", "--clearmodifiers", "--delay", str(delay), "--file", "-", data=part.encode(),
                       timeout=30 + len(part) * (0.1 + delay / 1000))
        else:
            await _paste(box, part)


async def screen_key(box: Box, keys: str) -> None:
    """Press keys or chords, separated by spaces: ``ctrl+l``, ``Return``, ``shift+Tab Tab``."""
    names = keys.split()
    if not names:
        raise BoxError("no key given")
    for name in names:
        if not _KEY_RE.match(name) or name in _XDOTOOL_WORDS:
            raise BoxError(f"not a key name: {name!r} (examples: ctrl+l, Return, Escape, Page_Down)")
    await _focus_something(box)
    await _xdo(box, "key", "--clearmodifiers", "--delay", "40", *names)


async def screen_scroll(box: Box, direction: str, amount: int = 3) -> None:
    """Turn the mouse wheel where the pointer is: ``up``, ``down``, ``left`` or ``right``."""
    if direction not in _WHEEL:
        raise BoxError("direction is up, down, left or right")
    amount = max(1, min(int(amount), 100))
    await _xdo(box, "click", "--repeat", str(amount), "--delay", "50", str(_WHEEL[direction]))
