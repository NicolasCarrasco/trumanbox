"""Small launcher for TrumanBox, published on PyPI so `pipx install trumanbox` works.

TrumanBox itself is a container (Linux users, virtual screens, Chromium, RDP), so pip cannot
install it. This command does two things:

  trumanbox install [options]   download the official installer from GitHub and run it
  trumanbox <anything else>     run the same command inside the TrumanBox container
"""

import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request

__version__ = "0.3.2"

REPO = "https://github.com/NicolasCarrasco/trumanbox"
RAW = "https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main"

HELP = f"""TrumanBox launcher {__version__}: give every AI agent its own computer.

  trumanbox install [options]   install or update TrumanBox (runs the official installer)
  trumanbox install --help      the installer's options
  trumanbox <command>           run a TrumanBox command in the container, for example:
                                  trumanbox status
                                  trumanbox secret list personal

TrumanBox runs in Docker; this package only starts the installer and forwards commands.
Container name: TRUMANBOX_CONTAINER (default trumanbox).
Source and docs: {REPO}
"""


def _download(name: str, folder: str) -> str:
    url = f"{RAW}/{name}"
    print(f"Downloading {url}", file=sys.stderr)
    with urllib.request.urlopen(url, timeout=60) as resp:
        data = resp.read()
    path = os.path.join(folder, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def install(args: list[str]) -> int:
    # A private folder of its own (0700), never the shared temp dir itself: install.sh looks for
    # docker/seccomp.json next to itself, and in /tmp anyone on the machine could have put one there.
    folder = tempfile.mkdtemp(prefix="trumanbox-")
    try:
        if os.name == "nt":
            path = _download("install.ps1", folder)
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path, *args]
        else:
            path = _download("install.sh", folder)
            cmd = ["sh", path, *args]
        return subprocess.call(cmd)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def forward(args: list[str]) -> int:
    docker = shutil.which("docker")
    if not docker:
        print("Docker was not found. Install TrumanBox first:  trumanbox install", file=sys.stderr)
        return 1
    container = os.environ.get("TRUMANBOX_CONTAINER", "trumanbox")
    tty = ["-it"] if sys.stdin.isatty() and sys.stdout.isatty() else ["-i"]
    return subprocess.call([docker, "exec", *tty, container, "trumanbox", *args])


def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(HELP)
        sys.exit(0)
    if args[0] in ("-V", "--version"):
        print(f"trumanbox launcher {__version__}")
        sys.exit(0)
    if args[0] == "install":
        sys.exit(install(args[1:]))
    sys.exit(forward(args))
