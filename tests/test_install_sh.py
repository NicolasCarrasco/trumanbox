"""install.sh, the parts that run without Docker: the remote-access options and their safety checks."""
from __future__ import annotations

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
