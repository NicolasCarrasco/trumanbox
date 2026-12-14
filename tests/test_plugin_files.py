"""Files the Claude Code plugin ships that must agree with the rest of the repository."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def helper():
    spec = importlib.util.spec_from_file_location("trumanbox_plugin_helper", ROOT / "plugin/scripts/trumanbox.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_plugin_registers_the_single_server_and_holds_no_install_logic():
    """Installing is install.sh / install.ps1; the plugin only connects Claude Code to what runs."""
    from trumanbox import api
    kb = helper()
    assert kb.SERVER == api.HUB_SERVER == "trumanbox"
    assert not hasattr(kb, "cmd_up") and not (ROOT / "plugin/scripts/seccomp.json").exists()
    setup = (ROOT / "plugin/skills/setup/SKILL.md").read_text()
    assert "install.sh" in setup and "install.ps1" in setup and "docker run" not in setup


def test_the_sandbox_profile_keeps_the_rule_chromium_needs():
    rules = json.loads((ROOT / "docker/seccomp.json").read_text())["syscalls"]
    assert any({"clone", "unshare", "setns"} <= set(rule.get("names", [])) and rule.get("action") == "SCMP_ACT_ALLOW"
               and not rule.get("args") for rule in rules), "the rule Chromium's sandbox needs is gone"


def test_the_installers_and_the_daemon_agree():
    """The image, the server name and the setup command are written in the installers too."""
    from trumanbox import api
    for name in ("install.sh", "install.ps1"):
        text = (ROOT / name).read_text()
        assert f"{api.IMAGE}:latest" in text, name
        flat = text.replace("'", "").replace('"', "")
        assert "trumanbox setup --generate --boxes work,personal --lang" in flat, name
        assert "mcp add --transport http -s user trumanbox http://localhost:" in flat, name
        assert "trumanbox.localhost" in text, name


def test_agents_are_told_when_to_use_a_box_in_the_same_words_everywhere():
    from trumanbox.mcp import tools
    rule = ("If the service has its own API, CLI or MCP server available to you, use that first: it is faster "
            "and more reliable. Use a box for what those can't reach: sites and internal tools with no API, "
            "steps that only exist in the web UI, checking what a person actually sees, downloads behind a "
            "login, and anything that needs the signed-in session.")
    assert rule in " ".join(tools._INSTRUCTIONS.split()) and rule in " ".join(tools._HUB_INSTRUCTIONS.split())
    for path in ("plugin/skills/browser-boxes/SKILL.md", "docs/agent-instructions.md",
                 "docs/es/agent-instructions.md"):
        assert rule in " ".join((ROOT / path).read_text().split()), path


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_panel_knows_when_an_agent_is_working_and_says_everything_in_both_languages():
    """The viewer's "an agent is working in <box>" notice and the bay's badge share one rule (web/api.js)."""
    script = """
      import { isWorking, WORKING_MS } from "./trumanbox/web/api.js";
      const now = Date.now();
      const text = (await import("node:fs")).readFileSync("trumanbox/web/i18n.js", "utf8");
      const keys = (name) => new Set([...text.split(`const ${name} = {`)[1].split("\\n};")[0].matchAll(/^  "([^"]+)":/gm)].map((m) => m[1]));
      const [en, es] = [keys("en"), keys("es")];
      console.log(JSON.stringify({
        busy: isWorking({ busy: true, lastUsed: null }),
        recent: isWorking({ busy: false, lastUsed: now - 5000 }),
        old: isWorking({ busy: false, lastUsed: now - WORKING_MS - 1000 }),
        never: isWorking({ busy: false, lastUsed: null }),
        window: WORKING_MS,
        missing: [...en].filter((k) => !es.has(k)).concat([...es].filter((k) => !en.has(k))),
        has: ["viewer.elsewhere", "viewer.elsewhere.open", "login.forgot.windows", "wall.title", "viewer.zoom.in", "feedback.button", "nudge.text", "update.pill", "update.later", "update.notes", "conf.key.update_check", "conf.desc.update_check", "conf.key.share_link", "conf.desc.share_link", "conf.opt.share_link.when_needed", "star.button", "star.hint", "feedback.star"].every((k) => en.has(k)),
      }));
    """
    out = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["busy"] and got["recent"] and not got["old"] and not got["never"]
    assert 10_000 <= got["window"] <= 20_000
    assert got["missing"] == [] and got["has"]


def test_the_feedback_menu_only_links_to_the_repo_and_prefills_a_real_field():
    """The panel's feedback links open GitHub in a new tab; the bug link fills the form's version field."""
    js = (ROOT / "trumanbox/web/feedback.js").read_text()
    assert "fetch(" not in js and "sendBeacon" not in js and "XMLHttpRequest" not in js, "links only, nothing sent"
    hosts = set(re.findall(r"https?://([^/\"`]+)", js))
    assert hosts == {"github.com"}, hosts
    assert 'target: "_blank", rel: "noopener noreferrer"' in js
    form = (ROOT / ".github/ISSUE_TEMPLATE/bug_report.yml").read_text()
    assert 'template: "bug_report.yml"' in js and "id: version" in form and 'q.set("version"' in js
    # Star: its own link in the top bar (no star count fetched), and in the menu only where the bar has no room
    assert 'star: REPO' in js and 'const REPO = "https://github.com/NicolasCarrasco/trumanbox"' in js
    assert 'outLink(LINKS.star, "btn outline small star-btn")' in js and 'narrow(item(LINKS.star' in js
    app = (ROOT / "trumanbox/web/app.js").read_text()
    assert "updateBtn, star, feedback, prefsControls()" in app, "order: update pill, Star, Feedback, the rest"
    css = (ROOT / "trumanbox/web/trumanbox.css").read_text()
    assert ".top-actions .star-btn {\n    display: none;" in css and ".fb-menu .fb-narrow {\n    display: flex;" in css


def test_only_the_panel_looks_for_new_versions_and_without_cookies_or_referrer():
    """The update check runs in the person's browser (web/app.js), honours update_check and sends nothing of ours."""
    js = (ROOT / "trumanbox/web/app.js").read_text()
    calls = re.findall(r"fetch\(([^;]+)", js)
    assert len(calls) == 1 and "RELEASES" in calls[0], calls
    assert 'credentials: "omit"' in calls[0] and 'referrerPolicy: "no-referrer"' in calls[0]
    assert "autoCheck(result.state.updateCheck)" in js and "if (!enabled" in js
    for path in (ROOT / "trumanbox").rglob("*.py"):
        assert "api.github.com" not in path.read_text(), f"{path}: the server never calls out"
