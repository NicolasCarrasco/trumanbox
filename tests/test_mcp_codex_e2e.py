"""End to end with the real OpenAI Codex CLI: it connects over HTTP with the bearer token, opens a
page in the box and reports its title. One model call; opt in with TRUMANBOX_E2E_CODEX=1.

Codex runs with a throwaway ``CODEX_HOME`` that holds a copy of the login (``auth.json``) and the one
MCP server; the user's own ``~/.codex/config.toml`` is neither read nor written.
"""
from __future__ import annotations

import asyncio
import os
import secrets
import shutil
from pathlib import Path

import pytest

from mcp_support import HTTP_PORT, SCRATCH, BOX, TOKEN, browser_pages, browser_rig, rig  # noqa: F401

AUTH = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "auth.json"

pytestmark = [pytest.mark.asyncio(loop_scope="module"),
              pytest.mark.skipif(os.environ.get("TRUMANBOX_E2E_CODEX") != "1" or not shutil.which("codex")
                                 or not AUTH.is_file(),
                                 reason="set TRUMANBOX_E2E_CODEX=1 (needs the codex CLI, logged in)")]

# The whole configuration Codex needs. Without default_tools_approval_mode, `codex exec` refuses every
# MCP tool call ("requires approval, but approval policy is never"); in the interactive TUI it asks.
CONFIG = """\
[mcp_servers.trumanbox-work]
url = "http://127.0.0.1:{port}/mcp/{box}"
bearer_token_env_var = "TRUMANBOX_TOKEN"
default_tools_approval_mode = "approve"
"""


async def test_codex_reads_a_page_title_through_the_box(browser_rig):
    rig = browser_rig
    title = f"trumanbox-codex-{secrets.token_hex(4)}"
    rig.pages["codex"] = f"<!doctype html><title>{title}</title><h1>Hello from the box</h1>"
    home, work = SCRATCH / "codex-home", SCRATCH / "codex-work"
    for d in (home, work):
        d.mkdir(parents=True, exist_ok=True)
    home.chmod(0o700)
    shutil.copyfile(AUTH, home / "auth.json")
    (home / "auth.json").chmod(0o600)
    (home / "config.toml").write_text(CONFIG.format(port=HTTP_PORT, box=BOX))
    prompt = (f"Use the trumanbox-work browser tools to open http://127.0.0.1:{HTTP_PORT}/pages/codex and read the "
              "page title. Then call box_release. Answer with the exact page title and nothing else.")
    env = {**os.environ, "CODEX_HOME": str(home), "TRUMANBOX_TOKEN": TOKEN}
    rig.requests.clear()
    before = set(await browser_pages())
    try:
        proc = await asyncio.create_subprocess_exec(
            "codex", "exec", "--skip-git-repo-check", "-c", 'model_reasoning_effort="low"', prompt,
            cwd=str(work), env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), 300)
    finally:
        (home / "auth.json").unlink(missing_ok=True)
    text = out.decode(errors="replace")
    print("\ncodex answered:", text.strip().splitlines()[-1] if text.strip() else "")
    for r in rig.requests:
        print("  ", {k: v for k, v in r.items() if v not in (None, False, "")})

    assert proc.returncode == 0, (text[-2000:], err.decode(errors="replace")[-2000:])
    assert title in text
    methods = [(r.get("method"), r.get("tool")) for r in rig.requests]
    assert ("initialize", None) in methods and ("tools/call", "browser_navigate") in methods
    assert all(r["status"] < 500 for r in rig.requests)
    assert set(await browser_pages()) == before or ("tools/call", "box_release") in methods
