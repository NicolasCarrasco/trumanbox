"""runtime.py and secrets.py without Docker: file formats, command lines, input validation.

The parts that need a real screen and browser are covered by tests/test_runtime_live.py.
"""
from __future__ import annotations

import stat
import struct

import pytest

from trumanbox import config, runtime, secrets
from trumanbox.config import Box


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("TRUMANBOX_RUN", str(tmp_path / "run"))
    return tmp_path


BOX = Box(name="work", index=1, purpose="tests")


# ---------------------------------------------------------------- secrets

def test_des_known_vectors():
    assert secrets.des_encrypt_block(bytes.fromhex("0123456789ABCDEF"),
                                     bytes.fromhex("4E6F772069732074")).hex() == "3fa40e8a984d4815"
    assert secrets.des_encrypt_block(bytes.fromhex("133457799BBCDFF1"),
                                     bytes.fromhex("0123456789ABCDEF")).hex() == "85e813540f0ab405"


def test_vnc_password_file_matches_vncpasswd():
    # `printf 'password\n' | vncpasswd -f | xxd -p`
    assert secrets.vnc_password_file("password").hex() == "dbd83cfd727a1458"
    assert len(secrets.vnc_response("password", bytes(16))) == 16
    assert secrets.vnc_response("password", bytes(16)) != secrets.vnc_response("passwore", bytes(16))
    # VNC only looks at 8 characters
    assert secrets.vnc_response("password-and-more", bytes(16)) == secrets.vnc_response("password", bytes(16))


def test_secrets_file_is_private_and_stable():
    token = secrets.agent_token()
    assert token.startswith("tb_") and len(token) > 30
    assert stat.S_IMODE(secrets.path().stat().st_mode) == 0o600
    assert secrets.agent_token() == token
    assert secrets.check_agent_token(token)
    assert not secrets.check_agent_token(token[:-1] + "x")
    assert not secrets.check_agent_token("")
    assert secrets.rotate_agent_token() != token
    assert not secrets.check_agent_token(token)


def test_box_passwords():
    first = secrets.box_password("work")
    assert len(first) == 8 and first.isalnum()
    assert secrets.box_password("work") == first
    assert secrets.box_password("qa") != first
    secrets.forget_box("work")
    assert secrets.box_password("work") != first


def test_admin_password_and_sessions(monkeypatch):
    assert not secrets.setup_done()
    with pytest.raises(ValueError):
        secrets.set_admin_password("short")
    secrets.set_admin_password("correct horse")
    assert secrets.setup_done()
    assert secrets.check_admin_password("correct horse")
    assert not secrets.check_admin_password("correct horsf")
    assert not secrets.check_admin_password(None)
    assert "correct horse" not in secrets.path().read_text()

    session = secrets.new_session()
    assert secrets.check_session(session)
    assert not secrets.check_session(session[:-1] + ("0" if session[-1] != "0" else "1"))
    assert not secrets.check_session("")
    assert not secrets.check_session(secrets.new_session(ttl=-5))
    secrets.set_admin_password("another password")  # signs everybody out
    assert not secrets.check_session(session)


# ---------------------------------------------------------------- generated files and command lines

def test_xauthority_entry_layout():
    entry = runtime.xauthority_entry(7, b"c" * 16)
    assert entry[:2] == b"\xff\xff"                      # FamilyWild: any host name
    assert entry[2:4] == b"\0\0"                          # empty address
    assert entry[4:7] == struct.pack(">H", 1) + b"7"      # display number
    assert entry[7:9] == struct.pack(">H", 18) and entry[9:27] == b"MIT-MAGIC-COOKIE-1"
    assert entry[27:] == struct.pack(">H", 16) + b"c" * 16


def test_xrdp_ini_proxies_to_the_box_screen(tmp_path):
    ini = runtime.xrdp_ini(BOX, "0.0.0.0", tmp_path)
    assert "port=tcp://0.0.0.0:3390" in ini
    section = ini[ini.index("[box]"):]
    for line in ("lib=libvnc.so", "ip=127.0.0.1", "port=5901", "username=na", "password=ask"):
        assert line in section.splitlines()
    assert "autorun=box" in ini
    assert "drdynvc=true" in ini  # without it xrdp 0.10.1 crashes when the client size differs
    assert ini.count("\n[") == 4 and "Xorg" not in ini and "sesman" not in ini.lower()


def test_browser_args():
    args = runtime.browser_args(BOX, 1600, 1000, sandbox=False)
    assert f"--user-data-dir={BOX.profile_dir}" in args
    assert "--remote-debugging-port=9201" in args
    assert "--password-store=basic" in args
    assert "--no-first-run" in args and "--window-size=1600,1000" in args
    assert "--no-sandbox" in args
    assert "--no-sandbox" not in runtime.browser_args(BOX, 1600, 1000, sandbox=True)
    assert not any(a.startswith("--remote-debugging-address=0.0.0.0") for a in args)


def test_browser_always_has_webgl_and_uses_the_gpu_when_it_is_there(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "gpu_render_node", lambda: None)
    args = runtime.browser_args(BOX, 800, 600, sandbox=True)
    assert "--use-gl=angle" in args and "--use-angle=gl-egl" in args  # software WebGL (Mesa), never none
    assert "--enable-gpu-rasterization" not in args and "--disable-gpu-compositing" in args
    monkeypatch.setattr(runtime, "gpu_render_node", lambda: tmp_path)
    args = runtime.browser_args(BOX, 800, 600, sandbox=True)
    assert "--use-gl=angle" in args and "--enable-gpu-rasterization" in args
    assert "--disable-gpu-compositing" not in args
    assert not any("swiftshader" in a for a in args)


def test_the_gpu_group_is_never_root(monkeypatch, tmp_path):
    node = tmp_path / "renderD128"
    node.touch()
    monkeypatch.setattr(runtime, "gpu_render_node", lambda: node)
    monkeypatch.setattr(runtime, "_as_user", lambda box: {"user": 20001, "group": 20001, "extra_groups": []})
    monkeypatch.setattr(runtime.Path, "stat", lambda self, **kw: type("S", (), {"st_gid": 0})())
    assert runtime._gpu_user(BOX)["extra_groups"] == []
    monkeypatch.setattr(runtime.Path, "stat", lambda self, **kw: type("S", (), {"st_gid": 991})())
    assert runtime._gpu_user(BOX)["extra_groups"] == [991]


def test_gpu_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("TRUMANBOX_GPU", "off")
    assert runtime.gpu_render_node() is None


def test_browser_extra_args_from_env(monkeypatch):
    monkeypatch.setenv("TRUMANBOX_CHROMIUM_ARGS", "--lang=es --proxy-server='http://127.0.0.1:3128'")
    args = runtime.browser_args(BOX, 800, 600, sandbox=True)
    assert "--lang=es" in args and "--proxy-server=http://127.0.0.1:3128" in args
    assert args[-1] == "--restore-last-session" and "about:blank" not in args, "every start reopens what was open"
    assert runtime.browser_args(BOX, 800, 600, sandbox=True, restore=False)[-1] == "about:blank"


def test_listening_reads_proc(monkeypatch, tmp_path):
    table = ("  sl  local_address rem_address   st tx_queue rx_queue\n"
             "   0: 00000000:0D3E 00000000:0000 0A 00000000:00000000 00:00000000 00000000\n"
             "   1: 0100007F:170D 0100007F:C350 01 00000000:00000000 00:00000000 00000000\n")
    real_path = runtime.Path

    class FakePath(type(real_path())):
        def read_text(self, *a, **k):
            if str(self) == "/proc/net/tcp":
                return table
            raise OSError

    monkeypatch.setattr(runtime, "Path", FakePath)
    assert runtime._listening(3390)        # 0x0D3E, state LISTEN
    assert not runtime._listening(5901)    # 0x170D is an established connection, not a listener
    assert not runtime._listening(3391)


def test_prefs_point_downloads_at_the_box(data):
    BOX.profile_dir.mkdir(parents=True)
    runtime._write_prefs(BOX)
    import json
    prefs = json.loads((BOX.profile_dir / "Default" / "Preferences").read_text())
    assert prefs["download"]["default_directory"] == str(BOX.downloads_dir)
    assert prefs["download"]["prompt_for_download"] is False
    prefs["something_else"] = {"kept": True}
    (BOX.profile_dir / "Default" / "Preferences").write_text(json.dumps(prefs))
    runtime._write_prefs(BOX)
    assert json.loads((BOX.profile_dir / "Default" / "Preferences").read_text())["something_else"] == {"kept": True}


def test_prefs_keep_session_cookies_even_if_a_person_changed_the_startup_setting(data):
    import json
    path = BOX.profile_dir / "Default" / "Preferences"
    path.parent.mkdir(parents=True)
    runtime._write_prefs(BOX)
    prefs = json.loads(path.read_text())
    assert prefs["session"]["restore_on_startup"] == 1, "continue where you left off: session cookies survive"
    prefs["session"]["restore_on_startup"] = 5  # "open the New Tab page", chosen in the box's settings
    path.write_text(json.dumps(prefs))
    runtime._write_prefs(BOX)
    assert json.loads(path.read_text())["session"]["restore_on_startup"] == 1


# ---------------------------------------------------------------- screen input

@pytest.fixture
def xdo(monkeypatch):
    """Record xdotool calls instead of running them."""
    calls = []

    async def fake_xdo(box, *args, data=None, timeout=30):
        calls.append((args, data))

    async def fake_paste(box, text):
        calls.append((("PASTE",), text))

    async def nothing(box):
        return None

    monkeypatch.setattr(runtime, "_xdo", fake_xdo)
    monkeypatch.setattr(runtime, "_paste", fake_paste)
    monkeypatch.setattr(runtime, "_focus_something", nothing)
    return calls


@pytest.mark.asyncio
@pytest.mark.parametrize("keys", ["exec", "ctrl+l exec id", "a;b", "--help", "sleep", "$(id)", "type", ""])
async def test_screen_key_refuses_what_is_not_a_key(xdo, keys):
    with pytest.raises(runtime.BoxError):
        await runtime.screen_key(BOX, keys)
    assert xdo == []


@pytest.mark.asyncio
async def test_screen_key_accepts_keys_and_chords(xdo):
    await runtime.screen_key(BOX, "ctrl+l")
    await runtime.screen_key(BOX, "shift+Tab Return Page_Down")
    assert xdo[0][0][-1] == "ctrl+l"
    assert xdo[1][0][-3:] == ("shift+Tab", "Return", "Page_Down")


@pytest.mark.asyncio
async def test_screen_type_keys_for_ascii_paste_for_the_rest(xdo):
    await runtime.screen_type(BOX, "user@example.com\tñandú 你好 ok\r\nnext")
    assert [(call[0][0], call[1]) for call in xdo] == [
        ("type", b"user@example.com"),
        ("type", b"\t"),
        ("PASTE", "ñandú 你好 ok"),
        ("type", b"\n"),
        ("type", b"next"),
    ]


@pytest.mark.asyncio
async def test_screen_click_and_scroll_validate(xdo):
    await runtime.screen_click(BOX, 10, 20, button="right", double=True)
    assert xdo[-1][0] == ("mousemove", "--sync", "10", "20", "click", "--repeat", "2", "3")
    for bad in ((-1, 5), (5, 100000)):
        with pytest.raises(runtime.BoxError):
            await runtime.screen_click(BOX, *bad)
    with pytest.raises(runtime.BoxError):
        await runtime.screen_click(BOX, 1, 1, button="exec")
    await runtime.screen_scroll(BOX, "down", 4)
    assert xdo[-1][0] == ("click", "--repeat", "4", "--delay", "50", "5")
    with pytest.raises(runtime.BoxError):
        await runtime.screen_scroll(BOX, "sideways")


def test_stop_marker_is_what_wanted_reads(data):
    assert runtime.wanted(BOX)
    BOX.state_dir.mkdir(parents=True)
    (BOX.state_dir / "stopped").touch()
    assert not runtime.wanted(BOX)


def test_screen_clients_counts_connections_to_the_box_screen(monkeypatch):
    table = ("  sl  local_address rem_address   st tx_queue rx_queue\n"
             "   0: 0100007F:170D 00000000:0000 0A 00000000:00000000 00:00000000 00000000\n"   # Xvnc listening
             "   1: 0100007F:170D 0100007F:C350 01 00000000:00000000 00:00000000 00000000\n"   # a viewer
             "   2: 0100007F:170D 0100007F:C351 01 00000000:00000000 00:00000000 00000000\n"   # an RDP session
             "   3: 0100007F:C350 0100007F:170D 01 00000000:00000000 00:00000000 00000000\n"   # the other ends
             "   4: 0100007F:170E 0100007F:C352 01 00000000:00000000 00:00000000 00000000\n")  # another box
    real_path = runtime.Path

    class FakePath(type(real_path())):
        def read_text(self, *a, **k):
            if str(self) == "/proc/net/tcp":
                return table
            raise OSError

    monkeypatch.setattr(runtime, "Path", FakePath)
    assert runtime.screen_clients(BOX) == 2
    assert runtime.screen_clients(Box(name="qa", index=2)) == 1
    assert runtime.screen_clients(Box(name="idle", index=3)) == 0


@pytest.mark.asyncio
async def test_sleep_stops_only_the_browser_and_revive_wakes_it(data, monkeypatch):
    killed, started, up = [], [], {"cdp": True}

    async def kill(box, kind, grace=6):
        killed.append(kind)
        return kind == "browser" and up["cdp"]  # true only when there was a process to stop

    async def start_browser(box, restore=True):
        started.append(("browser", restore))

    async def nothing(*a, **k):
        return None

    async def yes(*a, **k):
        return True

    async def cdp(box, timeout=3):
        return {"Browser": "x"} if up["cdp"] else None

    for name, fn in (("_kill", kill), ("_start_browser", start_browser), ("ensure_host", nothing),
                     ("_ensure_user", nothing), ("_ensure_dirs", nothing), ("_display_ok", yes),
                     ("cdp_version", cdp)):
        monkeypatch.setattr(runtime, name, fn)
    monkeypatch.setattr(runtime, "_rdp_ok", lambda box: True)
    BOX.state_dir.mkdir(parents=True)
    runtime.run_dir(BOX).mkdir(parents=True)

    assert not runtime.asleep(BOX)
    assert await runtime.sleep(BOX) and runtime.asleep(BOX) and runtime.wanted(BOX)
    assert killed == ["browser"], "the screen and the RDP listener stay up"
    killed.clear()
    assert not await runtime.sleep(BOX), "already asleep"
    up["cdp"] = False

    assert await runtime.revive(BOX, wake=False) == [] and runtime.asleep(BOX), "the supervisor lets it sleep"
    assert started == []
    await runtime.ensure_up(BOX)
    assert started == [("browser", True)] and not runtime.asleep(BOX), "any use wakes it, windows restored"
    assert runtime.idle_seconds(BOX) < 1, "and the idle clock starts again"

    up["cdp"] = True
    await runtime.sleep(BOX)
    await runtime.stop(BOX)
    assert not runtime.asleep(BOX) and not runtime.wanted(BOX), "stopped wins over asleep"
    assert not await runtime.sleep(BOX), "a stopped box does not go to sleep"


@pytest.mark.asyncio
async def test_a_restart_brings_the_windows_back_unless_the_box_was_asleep(data, monkeypatch):
    """After `docker restart` nothing runs: an awake box reopens its tabs, a sleeping one stays asleep."""
    started = []

    async def start_display(box):
        started.append("display")

    async def start_browser(box, restore=True):
        started.append(("browser", restore))

    async def start_rdp(box):
        started.append("rdp")
        return True

    async def nothing(*a, **k):
        return None

    async def no(*a, **k):
        return False

    for name, fn in (("_kill", no), ("_start_display", start_display), ("_start_browser", start_browser),
                     ("_start_rdp", start_rdp), ("ensure_host", nothing), ("_ensure_user", nothing),
                     ("_ensure_dirs", nothing), ("_display_ok", no), ("cdp_version", nothing)):
        monkeypatch.setattr(runtime, name, fn)
    monkeypatch.setattr(runtime, "_rdp_ok", lambda box: False)
    BOX.state_dir.mkdir(parents=True)

    actions = await runtime.revive(BOX, wake=not runtime.asleep(BOX))  # what the supervisor does on boot
    assert started == ["display", ("browser", True), "rdp"], "the tabs of the last session, not about:blank"
    assert any("windows restored" in a for a in actions)

    started.clear()
    runtime._asleep_marker(BOX).touch()  # the marker is on the volume: it survives the restart
    assert await runtime.revive(BOX, wake=not runtime.asleep(BOX)) == ["display: was down, started",
                                                                       "rdp: was down, started"]
    assert started == ["display", "rdp"] and runtime.asleep(BOX), "asleep at shutdown, asleep after it"
    await runtime.ensure_up(BOX)
    assert ("browser", True) in started and not runtime.asleep(BOX), "and the first use wakes it with its tabs"


@pytest.mark.asyncio
async def test_a_browser_with_nothing_to_restore_gets_a_blank_window(monkeypatch):
    asked = []
    pages = {"list": b"[]"}

    async def cdp_http(box, method, path, timeout=3):
        asked.append((method, path))
        return pages["list"] if path == "/json/list" else b"{}"

    monkeypatch.setattr(runtime, "_cdp_http", cdp_http)
    monkeypatch.setattr(runtime, "_RESTORE_WAIT_S", 0.5)
    assert await runtime._ensure_window(BOX), "a new profile has no last session"
    assert asked[-1] == ("PUT", "/json/new?about:blank")

    asked.clear()
    pages["list"] = b'[{"type": "service_worker"}, {"type": "page", "url": "https://example.com/"}]'
    assert not await runtime._ensure_window(BOX)
    assert asked == [("GET", "/json/list")], "restored windows are left as they are"


@pytest.mark.asyncio
async def test_a_browser_that_dies_restoring_is_started_blank(data, monkeypatch):
    spawned, answers = [], iter([False, True])

    async def spawn(box, kind, argv, env, ids):
        spawned.append(argv[-1])

    async def wait(check, seconds, step=0.25):
        return next(answers)

    async def kill(box, kind, grace=6):
        return True

    async def no(box):
        return False

    for name, fn in (("_spawn", spawn), ("_wait", wait), ("_kill", kill), ("_ensure_window", no)):
        monkeypatch.setattr(runtime, name, fn)
    monkeypatch.setattr(runtime, "browser_path", lambda: "/bin/true")
    monkeypatch.setattr(runtime, "_write_prefs", lambda box: None)
    sessions = BOX.profile_dir / "Default" / "Sessions"
    sessions.mkdir(parents=True)
    (sessions / "Session_1").write_text("the windows that crashed it")
    await runtime._start_browser(BOX)
    assert spawned == ["--restore-last-session", "about:blank"]
    assert not sessions.exists(), "the startup setting would reopen them: set aside before the blank start"
    assert (sessions.with_name("Sessions.failed") / "Session_1").exists()


@pytest.mark.asyncio
async def test_browser_stops_with_int_and_its_children_are_waited_for(data):
    """A login made seconds before `docker stop` was lost.

    Chromium exits on TERM without flushing its cookie store; INT is its normal exit, the one that writes
    the cookies. They are written by a child that outlives the main process for a moment.
    """
    import asyncio
    import sys
    written = data / "cookies-written"
    child = f"import time; time.sleep(0.8); open({str(written)!r}, 'w').close()"
    # Like Chromium: on TERM it exits at once and writes nothing; on INT it exits and leaves a child writing.
    leader = (f"import signal, subprocess, sys, time\n"
              f"signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\n"
              f"signal.signal(signal.SIGINT, lambda *a: (subprocess.Popen([sys.executable, '-c', {child!r}]),"
              f" sys.exit(0)))\nprint('ready', flush=True)\ntime.sleep(60)\n")
    proc = await asyncio.create_subprocess_exec(sys.executable, "-c", leader, start_new_session=True,
                                                stdout=asyncio.subprocess.PIPE)
    assert (await proc.stdout.readline()).strip() == b"ready"
    runtime.run_dir(BOX).mkdir(parents=True)
    runtime._procs[(BOX.name, "browser")] = proc

    assert await runtime._kill(BOX, "browser", grace=5)
    assert written.exists(), "the browser got TERM, or its child was killed before it finished writing"
    assert not runtime._group_alive(proc.pid)


@pytest.mark.asyncio
async def test_memory_is_the_pss_of_the_box_processes(monkeypatch):
    import os
    monkeypatch.setattr(runtime, "_box_pids", lambda box: [os.getpid()])
    runtime._memory.clear()
    mb = await runtime.memory_mb(BOX)
    assert mb is not None and 5 < mb < 2000
    monkeypatch.setattr(runtime, "_box_pids", lambda box: [])
    assert await runtime.memory_mb(BOX) == mb, "cached for a few seconds"
    assert await runtime.memory_mb(BOX, max_age=0) is None, "nothing running"


def test_idle_clock(monkeypatch):
    runtime._activity.clear()
    runtime._person_activity.clear()
    assert runtime.idle_seconds(BOX) < 1, "a box seen for the first time counts from now"
    runtime._activity[BOX.name] -= 120
    assert 119 < runtime.idle_seconds(BOX) < 122
    runtime.touch(BOX)
    assert runtime.idle_seconds(BOX) < 1


def test_box_settings_round_trip(data):
    cfg = config.Config()
    config.add_box(cfg, "work", "main")
    config.add_box(cfg, "qa")
    assert cfg.boxes["work"].autonomy == "ask" and cfg.idle_sleep(cfg.boxes["work"]) == 30
    config.update_box(cfg, "work", autonomy="full", idle_sleep_minutes=0, purpose=' say "hi" ')
    config.update_box(cfg, "qa", idle_sleep_minutes=90)
    config.save(cfg)
    loaded = config.load()
    work, qa = loaded.boxes["work"], loaded.boxes["qa"]
    assert (work.autonomy, work.idle_sleep_minutes, work.purpose, work.index) == ("full", 0, 'say "hi"', 1)
    assert (qa.autonomy, qa.idle_sleep_minutes) == ("ask", 90)
    assert loaded.idle_sleep(work) == 0 and loaded.idle_sleep(qa) == 90
    config.update_box(loaded, "qa", idle_sleep_minutes=None)
    assert loaded.idle_sleep(loaded.boxes["qa"]) == 30
    for bad in ({"autonomy": "maybe"}, {"idle_sleep_minutes": -5}, {"idle_sleep_minutes": 1.5}, {"purpose": None}):
        with pytest.raises(ValueError):
            config.update_box(loaded, "qa", **bad)


def test_policy_hides_the_no_sandbox_bar_and_nothing_else(monkeypatch, tmp_path):
    managed = tmp_path / "etc" / "chromium" / "policies" / "managed"
    (tmp_path / "usr/lib/chromium").mkdir(parents=True)
    monkeypatch.setattr(runtime, "_POLICY_DIRS", ((str(managed), str(tmp_path / "usr/lib/chromium")),
                                                  (str(tmp_path / "etc/opt/chrome/policies/managed"),
                                                   str(tmp_path / "opt/google/chrome"))))
    monkeypatch.setattr(runtime, "_is_root", lambda: True)
    runtime._write_policy(True)
    import json
    assert json.loads((managed / runtime._POLICY_FILE).read_text()) == {"CommandLineFlagSecurityWarningsEnabled": False}
    assert not (tmp_path / "etc/opt").exists(), "nothing is written for a browser that is not installed"
    runtime._write_policy(False)
    assert not (managed / runtime._POLICY_FILE).exists(), "with the sandbox on the bar policy is gone"
    assert (managed / runtime._GUARD_POLICY_FILE).exists(), "the guard policy is written either way"


def test_policy_is_written_for_google_chrome_without_etc_opt_chrome(monkeypatch, tmp_path):
    chrome = tmp_path / "etc/opt/chrome/policies/managed"
    (tmp_path / "opt/google/chrome").mkdir(parents=True)  # the package installs here and creates no /etc/opt/chrome
    monkeypatch.setattr(runtime, "_POLICY_DIRS", ((str(tmp_path / "etc/chromium/policies/managed"),
                                                   str(tmp_path / "usr/lib/chromium")),
                                                  (str(chrome), str(tmp_path / "opt/google/chrome"))))
    monkeypatch.setattr(runtime, "_is_root", lambda: True)
    runtime._write_policy(False)
    assert (chrome / runtime._GUARD_POLICY_FILE).exists()
    assert not (tmp_path / "etc/chromium").exists()


def test_guard_policy_blocks_raw_cdp_and_profile_files(monkeypatch, tmp_path):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path))
    cfg = config.Config()
    cfg.boxes["work"] = Box(name="work", index=1)
    cfg.boxes["late"] = Box(name="late", index=12)
    policy = runtime.guard_policy(cfg)
    blocked, allowed = policy["URLBlocklist"], policy["URLAllowlist"]
    assert "file://*" in blocked
    for host in ("127.0.0.1", "localhost", "0.0.0.0", "[::1]"):
        assert f"{host}:9201" in blocked and f"{host}:9210" in blocked and f"{host}:9212" in blocked
    assert f"file://{tmp_path}/boxes/work/downloads" in allowed and f"file://{tmp_path}/boxes/late/output" in allowed
    assert not any("profile" in a or "state" in a for a in allowed), "the profile's own files stay blocked"


def test_numbering_matches_the_contract():
    box = Box(name="qa", index=2)
    assert (box.display, box.vnc_port, box.cdp_port, box.rdp_port, box.user) == (":2", 5902, 9202, 3391, "box-qa")
    assert runtime._uid(box) == runtime.UID_BASE + 2
    assert config.DAEMON_PORT == 6900


def test_container_memory_from_cgroup_then_from_the_machine(tmp_path, monkeypatch):
    cg = tmp_path / "cgroup"
    cg.mkdir()
    (cg / "memory.max").write_text("4294967296\n")
    (cg / "memory.current").write_text(str(3 * 1024 ** 3) + "\n")
    (cg / "memory.stat").write_text("anon 100\ninactive_file 1073741824\nactive_file 5\n")
    monkeypatch.setenv("TRUMANBOX_CGROUP", str(cg))
    assert runtime.container_memory() == {"used_mb": 2048.0, "limit_mb": 4096.0, "percent": 50.0}, \
        "cache the kernel can drop at once is not use"

    (cg / "memory.max").write_text("max\n")  # no limit on the container: the machine's memory stands in
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       8388608 kB\nMemFree:         100 kB\nMemAvailable:   2097152 kB\n")
    monkeypatch.setenv("TRUMANBOX_MEMINFO", str(meminfo))
    assert runtime.container_memory() == {"used_mb": 6144.0, "limit_mb": 8192.0, "percent": 75.0}

    monkeypatch.setenv("TRUMANBOX_CGROUP", str(tmp_path / "none"))
    assert runtime.container_memory()["percent"] == 75.0
    monkeypatch.setenv("TRUMANBOX_MEMINFO", str(tmp_path / "none"))
    assert runtime.container_memory() == {"used_mb": None, "limit_mb": None, "percent": None}


@pytest.mark.asyncio
async def test_a_new_box_gets_its_screen_now_and_its_browser_on_first_use(data, monkeypatch):
    started = []

    async def start_display(box):
        started.append("display")

    async def start_browser(box, restore=True):
        started.append("browser")

    async def start_rdp(box):
        started.append("rdp")
        return True

    async def nothing(*a, **k):
        return None

    async def no(*a, **k):
        return False

    for name, fn in (("_kill", no), ("_start_display", start_display), ("_start_browser", start_browser),
                     ("_start_rdp", start_rdp), ("ensure_host", nothing), ("_ensure_user", nothing),
                     ("_ensure_dirs", nothing), ("_display_ok", no), ("cdp_version", nothing)):
        monkeypatch.setattr(runtime, name, fn)
    monkeypatch.setattr(runtime, "_rdp_ok", lambda box: False)

    await runtime.start_asleep(BOX)
    assert started == ["display", "rdp"], "no Chromium for a box nobody has used"
    assert runtime.asleep(BOX) and runtime.wanted(BOX) and runtime.sleep_info(BOX)["why"] == "new"
    await runtime.ensure_up(BOX)  # the first MCP browser call, the viewer, an RDP client, Start
    assert "browser" in started and not runtime.asleep(BOX) and runtime.sleep_info(BOX) == {}


@pytest.mark.asyncio
async def test_sleep_remembers_why_and_how_much_it_freed(data, monkeypatch):
    sizes = iter([334.6, 14.2])

    async def memory(box, max_age=10):
        return next(sizes)

    async def kill(box, kind, grace=6):
        return True

    monkeypatch.setattr(runtime, "memory_mb", memory)
    monkeypatch.setattr(runtime, "_kill", kill)
    BOX.state_dir.mkdir(parents=True)
    runtime.run_dir(BOX).mkdir(parents=True)
    assert await runtime.sleep(BOX, "memory")
    info = runtime.sleep_info(BOX)
    assert info["why"] == "memory" and info["freed_mb"] == 320.4 and info["since"] > 0
    runtime._asleep_marker(BOX).write_text("")  # a marker written by an older version
    assert runtime.asleep(BOX) and runtime.sleep_info(BOX) == {}


# ---------------------------------------------------------------- the pointer people watch

WINDOWS = """
xwininfo: Window id: 0x4de (the root window) (has no name)

  Root window id: 0x4de (the root window) (has no name)
  Parent window id: 0x0 (none)
     3 children:
     0x40000b (has no name): ()  10x10+0+0  +0+0
     0x400004 "Checkout - Chromium": ("chromium" "Chromium")  1600x1000+0+0  +0+0
     0x600004 "Other - Chromium": ("chromium" "Chromium")  1600x1000+0+0  +0+0
x:%d y:%d screen:0 window:4194308
"""


@pytest.fixture
def pointer(monkeypatch):
    """The screen as xwininfo and xdotool describe it; records the xdotool calls that would move it."""
    calls, at = [], [100, 100]

    async def fake_run(*argv, **kwargs):
        if argv[0] == "sh":
            return 0, (WINDOWS % tuple(at)).encode(), b""
        calls.append(argv)
        return 0, b"", b""

    monkeypatch.setattr(runtime, "_run", fake_run)
    runtime._pointer_at.clear()
    return calls, at


@pytest.mark.asyncio
async def test_the_pointer_glides_to_the_element_and_never_clicks(pointer):
    calls, _ = pointer
    assert await runtime.glide_pointer(BOX, 700, 400, (0, 0, 1600, 1000), title="Checkout")
    (argv,) = calls
    assert argv[0] == "xdotool" and set(argv[1:]) & {"click", "key", "windowraise", "windowfocus", "type"} == set()
    moves = [(int(argv[i + 1]), int(argv[i + 2])) for i, word in enumerate(argv) if word == "mousemove"]
    assert len(moves) == runtime.POINTER_STEPS and moves[-1] == (700, 400)
    assert moves == sorted(moves) and 100 < moves[0][0] < 700, "steps on the way, not a jump"
    assert argv.count("sleep") == runtime.POINTER_STEPS - 1


@pytest.mark.asyncio
async def test_the_pointer_stays_put_when_in_doubt(pointer):
    calls, at = pointer
    window = (0, 0, 1600, 1000)
    assert not await runtime.glide_pointer(BOX, 700, 400, window, title="Other"), "another window is on top"
    assert not await runtime.glide_pointer(BOX, 700, 400, (0, 0, 800, 600), title="Checkout"), "not that window"
    assert not await runtime.glide_pointer(BOX, 1700, 400, window, title="Checkout"), "outside the screen"
    assert not await runtime.glide_pointer(BOX, 700, -5, window, title="Checkout")
    assert calls == []

    # With a person on the screen: only while they leave the mouse alone.
    runtime._pointer_at.clear()
    assert not await runtime.glide_pointer(BOX, 700, 400, window, title="Checkout", person=True), "first look"
    assert await runtime.glide_pointer(BOX, 700, 400, window, title="Checkout", person=True), "they did not move it"
    at[:] = [300, 300]  # the person moved the mouse
    assert not await runtime.glide_pointer(BOX, 900, 500, window, title="Checkout", person=True)
    assert len(calls) == 1
    assert await runtime.glide_pointer(BOX, 900, 500, window, title="Checkout"), "nobody there: it moves"


# ---------------------------------------------------------------- schema of the data directory

def test_old_data_is_migrated_once_with_a_backup_and_newer_data_is_left_alone(data, monkeypatch):
    assert config.migrate() is None, "nothing to migrate before the first setup"
    old = ('public_port = 16900\nidle_sleep_minutes = 45\n\n[boxes.work]\nindex = 1\npurpose = "Mail"\n'
           'autonomy = "full"\nidle_sleep_minutes = 0\n\n[boxes.qa]\nindex = 3\npurpose = ""\nautonomy = "ask"\n')
    config.path().parent.mkdir(parents=True, exist_ok=True)
    config.path().write_text(old)  # written before the schema number existed
    monkeypatch.setenv("TRUMANBOX_PUBLIC_PORT", "7000")  # the environment is not baked into the file

    assert config.migrate() == (0, config.SCHEMA)
    assert config.path().with_name("config.toml.bak-0").read_text() == old
    text = config.path().read_text()
    assert f"schema = {config.SCHEMA}\n" in text and "public_port = 16900" in text
    monkeypatch.delenv("TRUMANBOX_PUBLIC_PORT")
    cfg = config.load()
    work, qa = cfg.boxes["work"], cfg.boxes["qa"]
    assert (work.index, work.purpose, work.autonomy, work.idle_sleep_minutes, work.show_pointer) == (1, "Mail", "full", 0, True)
    assert (qa.index, qa.idle_sleep_minutes, cfg.idle_sleep_minutes, cfg.public_port) == (3, None, 45, 16900)
    assert config.migrate() is None, "once"

    # Steps run in order, each on the result of the one before.
    monkeypatch.setattr(config, "SCHEMA", config.SCHEMA + 1)
    monkeypatch.setitem(config.MIGRATIONS, config.SCHEMA, lambda raw: {**raw, "idle_sleep_minutes": 99})
    assert config.migrate() == (config.SCHEMA - 1, config.SCHEMA) and config.load().idle_sleep_minutes == 99
    assert config.path().with_name(f"config.toml.bak-{config.SCHEMA - 1}").exists()

    newer = config.path().read_text().replace(f"schema = {config.SCHEMA}", f"schema = {config.SCHEMA + 5}")
    config.path().write_text(newer)
    with pytest.raises(config.NewerData, match="newer TrumanBox"):
        config.migrate()
    assert config.path().read_text() == newer, "data from a newer version is never touched"


def test_box_tokens_are_kept_hashed_and_reach_only_their_boxes(data):
    secrets.ensure()
    assert secrets.grant(secrets.agent_token()) == secrets.GLOBAL, "the installation's token: every box"
    made = secrets.new_box_token(["work", " personal ", "work"], label="shop agent")
    token = made["token"]
    assert token.startswith("tb_") and made["boxes"] == ["personal", "work"] and made["label"] == "shop agent"
    stored = (data / "data" / "secrets.json").read_text()
    assert token not in stored, "only a hash of a box token is kept"
    grant = secrets.grant(token)
    assert grant.id == made["id"] and grant.boxes == {"work", "personal"}
    assert grant.allows("work") and not grant.allows("qa") and secrets.check_agent_token(token)
    assert secrets.grant(token + "x") is None and secrets.grant("") is None and secrets.grant("tb_nope") is None
    assert secrets.box_tokens() == [{"id": made["id"], "label": "shop agent", "boxes": ["personal", "work"],
                                     "created": made["created"]}]
    for bad in ([], ["Bad Name"], [""]):
        with pytest.raises(ValueError):
            secrets.new_box_token(bad)

    secrets.forget_box("personal")  # the box was deleted
    assert secrets.grant(token).boxes == {"work"}, "a box made later with that name is not handed to it"
    secrets.rotate_agent_token()
    assert secrets.grant(token).boxes == {"work"}, "rotating the installation's token leaves box tokens alone"
    assert secrets.revoke_box_token(made["id"]) and not secrets.revoke_box_token(made["id"])
    assert secrets.grant(token) is None and secrets.box_tokens() == []


@pytest.mark.asyncio
async def test_reset_wipes_the_box_data_and_keeps_its_password(data, monkeypatch):
    halted = []

    async def halt(box):
        halted.append(box.name)

    monkeypatch.setattr(runtime, "_halt", halt)
    password = secrets.box_password("work")
    for d in (BOX.profile_dir / "Default", BOX.downloads_dir, BOX.output_dir, BOX.state_dir / "home" / ".cache"):
        d.mkdir(parents=True)
        (d / "file").write_text("x")
    (BOX.state_dir / "stopped").touch()
    other = Box(name="qa", index=2)
    other.profile_dir.mkdir(parents=True)
    await runtime.reset(BOX)
    assert halted == ["work"] and BOX.dir.is_dir() and list(BOX.dir.iterdir()) == []
    assert runtime.wanted(BOX), "a reset box is wanted again"
    assert other.profile_dir.is_dir(), "only that box"
    assert secrets.box_password("work") == password, "same password, so RDP clients keep working"
