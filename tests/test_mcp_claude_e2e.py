"""End to end with the real Claude Code CLI: Claude opens a local page through the box and reads it.

Costs a model call, so it only runs when asked:

    TRUMANBOX_E2E_CLAUDE=1 pytest tests/test_mcp_claude_e2e.py -s

The server is registered for that one run with ``--mcp-config`` and ``--strict-mcp-config``: the
user's Claude configuration is not modified and none of their other MCP servers are loaded.
"""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil

import pytest

from mcp_support import HTTP_PORT, SCRATCH, BOX, TOKEN, browser_pages, browser_rig, rig  # noqa: F401

pytestmark = [pytest.mark.asyncio(loop_scope="module"),
              pytest.mark.skipif(os.environ.get("TRUMANBOX_E2E_CLAUDE") != "1" or not shutil.which("claude"),
                                 reason="set TRUMANBOX_E2E_CLAUDE=1 (needs the claude CLI, logged in)")]

MODEL = os.environ.get("TRUMANBOX_E2E_MODEL", "claude-sonnet-5")


async def test_claude_reads_a_page_title_through_the_box(browser_rig):
    rig = browser_rig
    title = f"trumanbox-e2e-{secrets.token_hex(4)}"
    rig.pages["e2e"] = f"<!doctype html><title>{title}</title><h1>Hello from the box</h1>"
    work = SCRATCH / "claude-e2e"
    work.mkdir(parents=True, exist_ok=True)
    mcp_config = work / "mcp.json"
    mcp_config.write_text(json.dumps({"mcpServers": {"trumanbox-work": {
        "type": "http", "url": f"http://127.0.0.1:{HTTP_PORT}/mcp/{BOX}",
        "headers": {"Authorization": f"Bearer {TOKEN}"}}}}))
    prompt = (f"Use the trumanbox-work browser tools to open http://127.0.0.1:{HTTP_PORT}/pages/e2e and read the page "
              "title. Then call box_release. Answer with the exact page title and nothing else.")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_", "CLAUDECODE"))}
    rig.requests.clear()
    before = set(await browser_pages())

    proc = await asyncio.create_subprocess_exec(
        "claude", "-p", prompt, "--model", MODEL, "--mcp-config", str(mcp_config), "--strict-mcp-config",
        "--allowedTools", "mcp__trumanbox-work", "--output-format", "json",
        cwd=str(work), env=env, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await asyncio.wait_for(proc.communicate(), 300)
    assert proc.returncode == 0, (out.decode()[-2000:], err.decode()[-2000:])
    answer = json.loads(out)
    print("\nclaude answered:", answer.get("result"), "| turns:", answer.get("num_turns"))
    for r in rig.requests:
        print("  ", {k: v for k, v in r.items() if v not in (None, False, "")})

    assert title in answer["result"]
    methods = [(r.get("method"), r.get("tool")) for r in rig.requests]
    assert ("initialize", None) in methods, "Claude Code ended up on a session (after its stateless probe)"
    assert ("tools/call", "browser_navigate") in methods
    assert all(r["agent"].startswith("claude-code/") for r in rig.requests)
    assert set(await browser_pages()) == before or ("tools/call", "box_release") in methods
