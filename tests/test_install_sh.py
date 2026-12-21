"""install.sh, the parts that run without Docker: the remote-access options and their safety checks."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.sh"

pytestmark = pytest.mark.skipif(not shutil.which("sh"), reason="needs a POSIX shell")


def run(*args: str, tmp_path: Path) -> subprocess.CompletedProcess:
    # docker on the PATH is a stub that fails loudly: none of these cases may reach Docker.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    stub = bin_dir / "docker"
    stub.write_text("#!/bin/sh\necho 'docker was called' >&2\nexit 99\n")
    stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "LANG": "en_US.UTF-8", "LC_ALL": ""}
    env.pop("TRUMANBOX_YES", None)
    return subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True, env=env,
                          stdin=subprocess.DEVNULL, timeout=30)


@pytest.mark.parametrize("args, message", [
    (("--bind", "0.0.0.0"), "private address"),
    (("--bind", "8.8.8.8"), "private address"),
    (("--bind", "100.128.0.1"), "private address"),
    (("--bind", "172.32.0.1"), "private address"),
    (("--bind", "2001:db8::1"), "private address"),
    (("--remote", "wireguard"), "--remote takes tailscale"),
    (("--bind", "10.0.0.2", "--remote", "tailscale"), "Choose one"),
    (("--bind", "10.0.0.2", "--local"), "Choose one"),
    (("--local", "--public-host", "x"), "does not go with --local"),
    (("--public-host", "a b"), "--public-host takes"),
])
def test_unsafe_or_contradictory_remote_options_stop_before_docker(tmp_path, args, message):
    result = run(*args, tmp_path=tmp_path)
    assert result.returncode == 1, result
    assert message in result.stderr
    assert "docker was called" not in result.stderr


def test_private_ranges_are_the_ones_accepted():
    body = SCRIPT.read_text().split("private_address() {", 1)[1].split("\n}\n", 1)[0]
    accepted = ["10.1.2.3", "192.168.1.10", "172.16.0.1", "172.31.255.1", "100.64.0.10", "100.127.1.1",
                "127.0.0.2", "fd7a:115c:a1e0::1", "fc00::1"]
    refused = ["0.0.0.0", "8.8.8.8", "172.15.0.1", "100.63.0.1", "192.169.0.1", "::", "2001:db8::1", "10.1.2"]
    script = "private_address() {" + body + "\n}\n" + "".join(
        f'if private_address "{a}"; then echo "{a} yes"; else echo "{a} no"; fi\n' for a in accepted + refused)
    out = subprocess.run(["sh", "-c", script], capture_output=True, text=True, check=True).stdout.split("\n")
    assert [f"{a} yes" for a in accepted] + [f"{a} no" for a in refused] == out[:-1]


def test_help_lists_the_remote_options():
    out = subprocess.run(["sh", str(SCRIPT), "--help"], capture_output=True, text=True, check=True).stdout
    for option in ("--remote tailscale", "--bind ADDRESS", "--public-host NAME", "--local"):
        assert option in out


def test_no_gpu_is_remembered_by_a_label_not_by_the_missing_device():
    # A container made with --no-gpu carries trumanbox.gpu=off and a re-run keeps it off; one made before the
    # GPU existed has no label and gets the GPU on update. Checked for real (disposable container) before
    # 0.3.0; here, that the pieces stay in the script.
    text = SCRIPT.read_text()
    assert "--label trumanbox.gpu=off" in text
    assert '{{index .Config.Labels "trumanbox.gpu"}}' in text
    out = subprocess.run(["sh", str(SCRIPT), "--help"], capture_output=True, text=True, check=True).stdout
    assert "--gpu " in out and "--no-gpu" in out


# --------------------------------------------------------------------------- Tailscale forwards on uninstall
# Everything below runs with a PATH that holds only stubs and a few plain tools: no real docker, tailscale,
# sudo or claude can be reached, so an install in use on the machine that runs the tests is never touched.

TOOLS = ("sed", "grep", "tr", "cat", "rm", "mkdir", "dirname", "id", "uname", "sort", "awk", "head", "mv")

TS_STUB = """#!/bin/sh
echo "$*" >>"$FAKE_DIR/tailscale.log"
case "$*" in
  "serve status --json") cat "$FAKE_DIR/status.json" ;;
  "status --json") cat "$FAKE_DIR/ts-status.json" 2>/dev/null || echo '{}' ;;
  "ip -4") echo 100.64.0.1 ;;
esac
exit 0
"""

DOCKER_STUB = """#!/bin/sh
echo "$*" >>"$FAKE_DIR/docker.log"
case "$1" in
  version) echo 27.0.0 ;;
  inspect)
    [ "$2" = --format ] && cat "$FAKE_DIR/bindings"
    exit 0 ;;
esac
exit 0
"""


def status_json(forwards: dict[int, str], https: dict[int, str] | None = None) -> str:
    # The shape `tailscale serve status --json` prints, with the ports another service of the machine keeps.
    # ``https``: ports served over HTTPS (the tailnet's certificate), each proxied to the given http:// target.
    tcp = {str(p): {"TCPForward": target} for p, target in forwards.items()}
    tcp["443"] = {"HTTPS": True}
    web = {"host.example.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8796"}}}}
    for p, target in (https or {}).items():
        tcp[str(p)] = {"HTTPS": True}
        web[f"host.example.ts.net:{p}"] = {"Handlers": {"/": {"Proxy": target}}}
    return json.dumps({"TCP": tcp, "Web": web}, indent=2)


def sandbox(tmp_path: Path, forwards: dict[int, str], bindings: str, https: dict[int, str] | None = None) -> dict:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in TOOLS:
        found = shutil.which(tool)
        if found:
            (bin_dir / tool).symlink_to(found)
    for name, body in (("tailscale", TS_STUB), ("docker", DOCKER_STUB)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    (tmp_path / "status.json").write_text(status_json(forwards, https))
    (tmp_path / "bindings").write_text(bindings)
    home = tmp_path / "home"
    home.mkdir()
    return {"PATH": str(bin_dir), "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
            "FAKE_DIR": str(tmp_path), "LANG": "en_US.UTF-8", "LC_ALL": ""}


def record(tmp_path: Path, name: str, ports: list[int]) -> Path:
    rec = tmp_path / "home" / ".config" / "trumanbox" / f"tailscale-serve.{name}"
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text("".join(f"{p}\n" for p in ports))
    return rec


def uninstall(tmp_path: Path, env: dict, name: str) -> subprocess.CompletedProcess:
    return subprocess.run([shutil.which("sh"), str(SCRIPT), "--uninstall", "--no-agent", "--name", name],
                          capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=30)


def removed(tmp_path: Path) -> list[str]:
    log = tmp_path / "tailscale.log"
    lines = log.read_text().splitlines() if log.exists() else []
    return [line for line in lines if line.startswith("serve") and line.endswith(" off")]


# The install in daily use: 6900 and remote desktop on 3390-3399, forwarded by tailscale serve.
DAILY = {p: f"127.0.0.1:{p}" for p in [6900, *range(3390, 3400)]}


def test_uninstall_removes_only_the_forwards_it_recorded(tmp_path):
    env = sandbox(tmp_path, {**DAILY, 16900: "127.0.0.1:16900"}, "6900/tcp=16900\n")
    rec = record(tmp_path, "tb-test", [16900])
    result = uninstall(tmp_path, env, "tb-test")
    assert result.returncode == 0, result
    assert removed(tmp_path) == ["serve --tcp=16900 off"]
    assert not rec.exists()
    assert "16900" in result.stdout


def test_uninstall_leaves_another_installs_forwards_alone(tmp_path):
    # This install's record says 16900 and 3390, but 3390 now forwards elsewhere (a later install took it):
    # only 16900 goes, and the daily install's 6900 and 3390-3399 stay.
    env = sandbox(tmp_path, {**DAILY, 16900: "127.0.0.1:16900", 3390: "127.0.0.1:4390"}, "6900/tcp=16900\n")
    record(tmp_path, "tb-test", [16900, 3390])
    result = uninstall(tmp_path, env, "tb-test")
    assert result.returncode == 0, result
    assert removed(tmp_path) == ["serve --tcp=16900 off"]


def test_uninstall_without_a_record_removes_nothing_and_prints_the_commands(tmp_path):
    # An install from before the record (or a test install made by hand): nothing is removed, and the
    # person gets the commands for this container's own ports only, never the daily install's 3390-3399.
    env = sandbox(tmp_path, {**DAILY, 16900: "127.0.0.1:16900"}, "6900/tcp=16900\n")
    result = uninstall(tmp_path, env, "tb-test")
    assert result.returncode == 0, result
    assert removed(tmp_path) == []
    assert "tailscale serve --tcp=16900 off" in result.stdout
    assert "--tcp=3390" not in result.stdout and "--tcp=6900" not in result.stdout


def test_uninstall_without_a_record_names_the_rdp_ports_the_container_published(tmp_path):
    bindings = "6900/tcp=6900\n" + "".join(f"{p}/tcp={p}\n" for p in range(3390, 3400))
    env = sandbox(tmp_path, DAILY, bindings)
    result = uninstall(tmp_path, env, "trumanbox")
    assert result.returncode == 0, result
    assert removed(tmp_path) == []
    for p in DAILY:
        assert f"tailscale serve --tcp={p} off" in result.stdout


def run_funcs(env: dict, setup: str, body: str) -> subprocess.CompletedProcess:
    """The installer's Tailscale functions on their own (the install path needs Docker), after ``setup``."""
    text = SCRIPT.read_text()
    funcs = text.split("# ---------------------------------------------------------------------------- private networks", 1)[1]
    funcs = funcs.split("# Linux keeps TrumanBox up after a reboot", 1)[0]
    script = ("set -eu\nL=en\nTS_SUDO=0\nNAME=tb-test\n" + setup +
              "say() { printf '%s\\n' \"$1\"; }\nhave() { command -v \"$1\" >/dev/null 2>&1; }\n" + funcs + body)
    return subprocess.run([shutil.which("sh"), "-c", script], capture_output=True, text=True, env=env, timeout=30)


def test_serve_records_what_it_forwards_and_drops_its_own_stale_forwards(tmp_path):
    # tailscale_serve on its own (the install path needs Docker): a run with --port 16901 --no-rdp after one
    # with 16900 removes 16900 (still pointing at itself), records 16901, and never touches the daily ports.
    env = sandbox(tmp_path, {**DAILY, 16900: "127.0.0.1:16900"}, "")
    rec = record(tmp_path, "tb-test", [16900])
    out = run_funcs(env, "PORT=16901\nNO_RDP=1\nPUBLIC_SCHEME=http\n", "tailscale_serve\necho TS_OK=$TS_OK\n")
    assert out.returncode == 0, out
    assert "TS_OK=1" in out.stdout
    assert removed(tmp_path) == ["serve --tcp=16900 off"]
    assert "serve --bg --yes --tcp 16901 tcp://127.0.0.1:16901" in (tmp_path / "tailscale.log").read_text()
    assert rec.read_text() == "16901\n"


def test_serve_puts_the_panel_on_https_and_replaces_its_own_tcp_forward(tmp_path):
    # An install made with the TCP forward, run again where the tailnet has a certificate: the panel's TCP
    # forward goes, the panel comes back over HTTPS on the same port, RDP stays raw TCP.
    env = sandbox(tmp_path, {**DAILY, 16901: "127.0.0.1:16901"}, "")
    record(tmp_path, "tb-test", [16901])
    out = run_funcs(env, "PORT=16901\nNO_RDP=0\nPUBLIC_SCHEME=https\n", "tailscale_serve\necho TS_OK=$TS_OK\n")
    assert out.returncode == 0, out
    assert "TS_OK=1" in out.stdout
    log = (tmp_path / "tailscale.log").read_text()
    assert removed(tmp_path) == ["serve --tcp=16901 off"]
    assert "serve --bg --yes --https=16901 http://127.0.0.1:16901" in log
    assert "serve --bg --yes --tcp 3390 tcp://127.0.0.1:3390" in log
    assert "--https=3390" not in log


def test_serve_back_to_tcp_drops_its_own_https_forward(tmp_path):
    # HTTPS turned off in the tailnet since the last run: the panel goes back to the raw TCP forward.
    env = sandbox(tmp_path, {}, "", https={16901: "http://127.0.0.1:16901"})
    out = run_funcs(env, "PORT=16901\nNO_RDP=1\nPUBLIC_SCHEME=http\n", "tailscale_serve\necho TS_OK=$TS_OK\n")
    assert out.returncode == 0, out
    assert removed(tmp_path) == ["serve --https=16901 off"]
    assert "serve --bg --yes --tcp 16901 tcp://127.0.0.1:16901" in (tmp_path / "tailscale.log").read_text()


def test_uninstall_removes_its_https_forward(tmp_path):
    env = sandbox(tmp_path, DAILY, "6900/tcp=16900\n", https={16900: "http://127.0.0.1:16900"})
    rec = record(tmp_path, "tb-test", [16900])
    result = uninstall(tmp_path, env, "tb-test")
    assert result.returncode == 0, result
    assert removed(tmp_path) == ["serve --https=16900 off"]
    assert not rec.exists()


def test_uninstall_leaves_an_https_forward_to_somewhere_else(tmp_path):
    # 16900 is served over HTTPS but to another backend: not this install's, it stays.
    env = sandbox(tmp_path, DAILY, "6900/tcp=16900\n", https={16900: "http://127.0.0.1:8080"})
    record(tmp_path, "tb-test", [16900])
    result = uninstall(tmp_path, env, "tb-test")
    assert result.returncode == 0, result
    assert removed(tmp_path) == []


@pytest.mark.parametrize("domains, name, ok", [
    (["box.tail1.ts.net"], "box.tail1.ts.net", True),
    (["Box.Tail1.ts.net"], "box.tail1.ts.net", True),
    ([], "box.tail1.ts.net", False),
    (["other.tail1.ts.net"], "box.tail1.ts.net", False),
    (["box.tail1.ts.net"], "100.64.0.1", False),
    (None, "box.tail1.ts.net", False),
])
def test_https_only_with_a_certificate_for_this_name(tmp_path, domains, name, ok):
    env = sandbox(tmp_path, {}, "")
    status = {"Self": {"DNSName": name + "."}}
    if domains is not None:
        status["CertDomains"] = domains
    (tmp_path / "ts-status.json").write_text(json.dumps(status, indent=2))
    out = run_funcs(env, "", f"if ts_https_ok '{name}'; then echo YES; else echo NO; fi\n")
    assert out.returncode == 0, out
    assert out.stdout.strip().splitlines()[-1] == ("YES" if ok else "NO")
