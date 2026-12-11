#!/usr/bin/env python3
"""TrumanBox helper for the Claude Code plugin.

    trumanbox.py connect   register the TrumanBox MCP server (every box) with Claude Code and give the
                          side panel its token

Installing and starting TrumanBox is the job of the repository's install.sh / install.ps1, which
/trumanbox:setup runs.

Standard library only. The agent token is never printed.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_URL = "http://localhost:6900"
DEFAULT_CONTAINER = "trumanbox"
# The single MCP server: every box, and the tools to list, create and manage them (tools mcp__trumanbox__*).
SERVER = "trumanbox"
# Servers of the older form, one per box (trumanbox-<box>, at /mcp/<box>): still served, no longer registered.
SERVER_PREFIX = "trumanbox-"
BOX_NAME = re.compile(r"^[a-z][a-z0-9-]{0,23}$")

EXIT_NOT_RUNNING = 11
EXIT_NO_TOKEN = 12
EXIT_BAD_TOKEN = 13
EXIT_NOT_SET_UP = 14
EXIT_NO_CLAUDE = 15


def say(text: str = "") -> None:
    print(text, flush=True)


def fail(code: int, text: str) -> "NoReturn":  # type: ignore[name-defined]
    print(text, file=sys.stderr, flush=True)
    sys.exit(code)


def run(argv: list[str], stdin: str | None = None, timeout: int = 60):
    """Runs a command quietly. Returns (exit code, stdout, stderr)."""
    try:
        done = subprocess.run(
            argv, input=stdin, capture_output=True, text=True, timeout=timeout
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return 127, "", str(error)
    return done.returncode, done.stdout, done.stderr


def clean_url(raw: str) -> str:
    url = (raw or "").strip() or DEFAULT_URL
    if not re.match(r"^https?://", url, re.I):
        url = "http://" + url
    return url.rstrip("/")


def http_get(url: str, token: str | None = None, timeout: float = 4.0):
    """Returns (status, body). Status 0 means nothing answered."""
    request = urllib.request.Request(url)
    if token:
        request.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.status, answer.read(1_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, ""
    except (urllib.error.URLError, OSError, ValueError):
        return 0, ""


# --------------------------------------------------------------------- claude


def plugin_id() -> str | None:
    """The installed plugin's id (trumanbox@<marketplace>), if the CLI knows it."""
    code, out, _ = run(["claude", "plugin", "list", "--json"])
    if code != 0:
        return None
    try:
        for entry in json.loads(out):
            if str(entry.get("id", "")).startswith("trumanbox@") and entry.get(
                "scope"
            ) != "session":
                return entry["id"]
    except (ValueError, AttributeError, TypeError):
        pass
    return None


def saved_options(pid: str | None) -> dict:
    """The plugin's saved, non-sensitive options."""
    if pid is None:
        return {}
    code, out, _ = run(["claude", "plugin", "configure", pid, "--json"])
    if code != 0:
        return {}
    try:
        inputs = json.loads(out).get("inputs", {})
        return inputs if isinstance(inputs, dict) else {}
    except ValueError:
        return {}


def split_boxes(raw) -> list[str]:
    if isinstance(raw, list):
        names = [str(name) for name in raw]
    else:
        text = str(raw or "").strip()
        if text.startswith("["):
            try:
                return split_boxes(json.loads(text))
            except ValueError:
                pass
        names = re.split(r"[\s,]+", text)
    return [name for name in (n.strip() for n in names) if name]


def registered_servers() -> dict:
    """User-scope MCP servers as Claude Code stores them. Read only."""
    home = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home())
    try:
        data = json.loads((Path(home) / ".claude.json").read_text("utf-8"))
        servers = data.get("mcpServers", {})
        return servers if isinstance(servers, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def token_from_registered(url: str) -> str | None:
    for name, server in registered_servers().items():
        if not (name == SERVER or name.startswith(SERVER_PREFIX)) or not isinstance(server, dict):
            continue
        if not str(server.get("url", "")).rstrip("/").startswith(url + "/mcp"):
            continue
        headers = server.get("headers") or {}
        for key, value in headers.items():
            match = re.match(r"^Bearer\s+(\S+)$", str(value))
            if key.lower() == "authorization" and match:
                return match.group(1)
    return None


def token_from_docker(container: str) -> str | None:
    if shutil.which("docker") is None:
        return None
    code, out, _ = run(["docker", "exec", container, "trumanbox", "token"], timeout=20)
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    if code != 0 or not lines:
        return None
    token = lines[-1]
    return token if re.match(r"^[A-Za-z0-9._~+/=-]{16,}$", token) else None


# -------------------------------------------------------------------- connect


def read_state(url: str, token: str):
    status, body = http_get(url + "/api/state", token)
    if status == 0:
        return "down", None
    if status in (401, 403):
        return "unauthorized", None
    if status != 200:
        return f"HTTP {status}", None
    try:
        state = json.loads(body)
        assert isinstance(state["boxes"], list) and isinstance(state["setup_done"], bool)
    except (ValueError, KeyError, TypeError, AssertionError):
        return "unexpected answer", None
    return "ok", state


def cmd_connect(args) -> int:
    if shutil.which("claude") is None:
        fail(EXIT_NO_CLAUDE, "The 'claude' command is not on PATH.")

    pid = plugin_id()
    saved = saved_options(pid)
    url = clean_url(
        args.url or os.environ.get("TRUMANBOX_URL", "") or str(saved.get("url") or "")
    )
    wanted = split_boxes(args.boxes) or split_boxes(saved.get("boxes"))

    token = os.environ.get("TRUMANBOX_TOKEN", "").strip() or None
    if token is None and args.ask_token:
        token = getpass.getpass("TrumanBox agent token: ").strip() or None
    deadline = time.monotonic() + args.wait
    state = None
    while True:
        status, _ = http_get(url + "/api/health", timeout=2)
        if status == 0:
            fail(
                EXIT_NOT_RUNNING,
                f"TrumanBox is not running at {url}. Run /trumanbox:setup to start it.",
            )
        token = token or token_from_docker(args.container) or token_from_registered(url)
        if token:
            result, state = read_state(url, token)
            if result == "unauthorized":
                fail(
                    EXIT_BAD_TOKEN,
                    f"TrumanBox at {url} refused the agent token. If it was rotated, "
                    "run this again; the current one is read from the container.",
                )
            if result != "ok":
                fail(1, f"TrumanBox at {url} gave no state ({result}).")
            names = [
                str(box.get("name"))
                for box in state["boxes"]
                if isinstance(box, dict) and BOX_NAME.match(str(box.get("name")))
            ]
            if state["setup_done"] is True:
                break
        if time.monotonic() >= deadline:
            if not token:
                fail(
                    EXIT_NO_TOKEN,
                    "Could not read the agent token. On the machine that runs "
                    f"TrumanBox it comes from `docker exec {args.container} trumanbox "
                    "token`. For a TrumanBox elsewhere, run this script in your own "
                    "terminal with --ask-token (the token is in the panel).",
                )
            fail(
                EXIT_NOT_SET_UP,
                f"TrumanBox is running but its first-run setup is not done. Run /trumanbox:setup "
                f"(or open {url}), then /trumanbox:connect.",
            )
        time.sleep(3)

    missing = [name for name in wanted if name not in names]
    before = registered_servers()
    per_box = sorted(
        server for server, config in before.items()
        if server.startswith(SERVER_PREFIX) and isinstance(config, dict)
        and str(config.get("url", "")).startswith(url + "/mcp/")
    )

    def register(server: str, address: str) -> str | None:
        """Registers (or replaces) one MCP server. Returns what went wrong, if anything."""
        if args.dry_run:
            return None
        if server in before:
            run(["claude", "mcp", "remove", server, "-s", args.scope])
        code, _, err = run(
            [
                "claude", "mcp", "add", "--transport", "http", "-s", args.scope,
                server, address,
                "--header", f"Authorization: Bearer {token}",
            ]  # fmt: skip
        )
        return None if code == 0 else err.replace(token, "***").strip()[-300:]

    failed = register(SERVER, f"{url}/mcp")

    # Loaded with --plugin-dir there are no saved settings: the panel then finds the token by itself
    # (TRUMANBOX_TOKEN, or `docker exec <container> trumanbox token` for a TrumanBox on this machine).
    panel = ("the plugin is not installed (loaded for one session, or not at all): its panel reads the "
             "token from TRUMANBOX_TOKEN or from the local container" if pid is None else "unchanged")
    if pid is not None and not args.dry_run:
        code, _, err = run(
            ["claude", "plugin", "configure", pid, "--values-stdin"],
            stdin=json.dumps({"url": url, "token": token}),
        )
        panel = (
            "token saved for the side panel"
            if code == 0
            else "could not save the token for the side panel: "
            + err.replace(token, "***").strip()[-200:]
        )

    purposes = {
        str(box.get("name")): str(box.get("purpose") or "")
        for box in state["boxes"]
        if isinstance(box, dict)
    }
    dry = " (dry run)" if args.dry_run else ""
    if failed:
        say(f"TrumanBox at {url}: registering the MCP server '{SERVER}' FAILED: {failed}")
    else:
        say(f"TrumanBox at {url}: connected as the MCP server '{SERVER}' (tools mcp__{SERVER}__*){dry}.")
        say("It reaches every box (the tools take a \"box\" argument) and can create new ones (box_create).")
        for name in names:
            if not wanted or name in wanted:
                say(f"  {name}: {purposes.get(name, '')}".rstrip().rstrip(":"))
        if not names:
            say("  No boxes yet: ask Claude to create one, or use the TrumanBox panel.")
        if per_box:
            say("Older servers, one per box, are still registered and still work: " + ", ".join(per_box) + ".")
            say("The single server replaces them; remove each with: claude mcp remove <name> -s user")
    if missing:
        say("Listed in the plugin's settings but not found: " + ", ".join(missing))
    say(f"Side panel: {panel}.")
    say("The tools load when a session starts: start a new session (or restart this one).")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    connect = sub.add_parser("connect", help="register the TrumanBox MCP server (every box)")
    connect.add_argument("--url", default="")
    connect.add_argument("--boxes", default="", help="boxes the side panel is limited to; default: the plugin's setting")
    connect.add_argument("--container", default=os.environ.get("TRUMANBOX_CONTAINER", DEFAULT_CONTAINER))
    connect.add_argument("--scope", default="user", choices=["user", "local"])
    connect.add_argument("--wait", type=int, default=0, help="seconds to wait for the first-run setup to finish")
    connect.add_argument("--ask-token", action="store_true", help="prompt for the token on the terminal")
    connect.add_argument("--dry-run", action="store_true")
    connect.set_defaults(run=cmd_connect)

    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
