"""Box secrets against a real browser, through Playwright MCP: the agent fills a field by name and no tool
result, on any path, carries the value back. Every value here is made up."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import quote

import pytest

from mcp_support import BOX, HTTP_PORT, McpClient, browser_rig, rig  # noqa: F401
from trumanbox import config, vault
from trumanbox.mcp import windows

pytestmark = pytest.mark.asyncio(loop_scope="module")

VALUE = "00.123.456-7"          # an impossible RUT
PERSON_PASSWORD = "Typed-By-The-Person-58"
ORIGIN = f"http://127.0.0.1:{HTTP_PORT}"
HUB_URL = f"http://127.0.0.1:{HTTP_PORT}/mcp"

# A form that does everything a page can do with a value: format it as typed, show it, put it in the title,
# log it, send it in a request, keep it in storage, and throw it in an error.
FORM = """<!doctype html><meta charset=utf-8><title>pay</title>
<label for=rut>RUT</label> <input id=rut name=rut autocomplete=off>
<label for=pw>Password</label> <input id=pw type=password>
<button id=go onclick="seen()">Seleccionar</button> <p id=out></p>
<script>
let keys = 0;
document.getElementById('rut').addEventListener('keydown', () => keys++);
document.getElementById('rut').addEventListener('input', (e) => {
  const v = e.target.value.replace(/[^0-9kK]/g, '');
  if (v.length > 1) e.target.value = v.slice(0, -1).replace(/\\B(?=(\\d{3})+(?!\\d))/g, '.') + '-' + v.slice(-1);
});
function seen() {
  const v = document.getElementById('rut').value;
  document.getElementById('out').textContent = 'Selected ' + v;
  document.title = 'pay ' + v;
  console.log('rut is ' + v);
  localStorage.setItem('rut', v);
  fetch('/pages/echo?rut=' + encodeURIComponent(v)).catch(() => {});
}
</script>"""


def no_leak(*results) -> None:
    raw = json.dumps(results)
    digits = re.sub(r"[^0-9]", "", VALUE)
    for variant in (VALUE, VALUE.replace(".", ""), digits, quote(VALUE), PERSON_PASSWORD):
        assert variant not in raw, f"leaked: {variant[:3]}..."


@pytest.fixture
def secret_box(browser_rig):  # noqa: F811
    browser_rig.pages["form"] = FORM
    browser_rig.pages["echo"] = "ok"
    vault.backend().put(BOX, "rut", VALUE, [ORIGIN])
    vault.backend().put(BOX, "elsewhere", "Other-Value-1234", ["https://bank.example"])
    try:
        yield browser_rig
    finally:
        vault.backend().forget_box(BOX)


def ref_of(snapshot: str, role: str, name: str) -> str:
    m = re.search(role + r' "' + re.escape(name) + r'"[^\n]*\[ref=(\w+)\]', snapshot)
    assert m, snapshot
    return m.group(1)


async def test_fill_by_name_and_nothing_leaks_on_any_path(secret_box):
    rig = secret_box
    agent = await rig.client("agent")
    seen: list = []

    async def call(name, args=None):
        result = await agent.tool(name, args)
        seen.append(result)
        return result

    info = await call("box_info")
    assert info["structuredContent"]["secrets"] == [
        {"name": "elsewhere", "kind": "stored", "sites": ["https://bank.example"]},
        {"name": "rut", "kind": "stored", "sites": [ORIGIN]}]
    nav = await call("browser_navigate", {"url": f"{ORIGIN}/pages/form"})
    assert not nav["isError"], nav["text"]
    snap = await call("browser_snapshot")
    field = ref_of(snap["text"], "textbox", "RUT")

    filled = await call("box_fill_secret", {"name": "rut", "target": field, "element": "RUT"})
    assert not filled["isError"], filled["text"]
    data = filled["structuredContent"]
    assert data["filled"] == "rut" and data["holds_value"] is True and "RUT" in data["field"]
    assert data["origin"] == ORIGIN

    # The page saw a person typing: one keydown per character, and its own formatting ran.
    async with windows.Cdp(rig.box.cdp_port) as cdp:
        page = next(t for t in await cdp.pages() if t["url"].endswith("/pages/form"))
        sid = (await cdp.call("Target.attachToTarget", {"targetId": page["targetId"], "flatten": True}))["sessionId"]
        keys = (await cdp.call("Runtime.evaluate", {"expression": "keys", "returnByValue": True},
                               session_id=sid))["result"]["value"]
        field_value = (await cdp.call("Runtime.evaluate", {"expression": "document.getElementById('rut').value",
                                                           "returnByValue": True}, session_id=sid))["result"]["value"]
        # The person types a password in the viewer (the agent never learns it).
        await cdp.call("Runtime.evaluate", {"expression": f"document.getElementById('pw').value = "
                                                          f"{json.dumps(PERSON_PASSWORD)}"}, session_id=sid)
    assert keys == len(VALUE)
    assert re.sub(r"[^0-9]", "", field_value) == re.sub(r"[^0-9]", "", VALUE)

    snap = await call("browser_snapshot")
    assert "[secret:rut]" in snap["text"] and "[password]" in snap["text"], snap["text"]
    button = ref_of(snap["text"], "button", "Seleccionar")
    clicked = await call("browser_click", {"target": button, "element": "Seleccionar"})
    assert not clicked["isError"], clicked["text"]
    await call("browser_wait_for", {"text": "Selected"})
    for name, args in (("browser_snapshot", {}),
                       ("browser_evaluate", {"function": "() => document.getElementById('rut').value"}),
                       ("browser_evaluate", {"function": "() => document.documentElement.outerHTML + ' ' + "
                                                         "document.getElementById('pw').value"}),
                       ("browser_evaluate", {"function": "() => localStorage.getItem('rut')"}),
                       ("browser_evaluate", {"function": "() => { throw new Error('bad ' + "
                                                         "document.getElementById('rut').value) }"}),
                       ("browser_console_messages", {}),
                       ("browser_network_requests", {}),
                       ("browser_tabs", {"action": "list"}),
                       ("box_info", {})):
        result = await call(name, args)
        assert "[secret:rut]" in result["text"] or name in ("box_info", "browser_network_requests") or \
            "[password]" in result["text"], (name, result["text"][:300])
    no_leak(seen)

    # Refusals say why and never type.
    wrong_site = await call("box_fill_secret", {"name": "elsewhere", "target": field})
    assert wrong_site["code"] == "site_not_allowed" and ORIGIN in wrong_site["text"]
    unknown = await call("box_fill_secret", {"name": "nope", "target": field})
    assert unknown["code"] == "unknown_secret" and "rut" in unknown["text"]
    not_field = await call("box_fill_secret", {"name": "rut", "target": "#go"})
    assert not_field["code"] == "not_a_field"
    await call("browser_navigate", {"url": "data:text/html,<input id=x>"})
    opaque = await call("box_fill_secret", {"name": "rut", "target": "#x"})
    assert opaque["code"] == "site_not_allowed" and "no origin" in opaque["text"]
    await call("browser_navigate", {"url": f"{ORIGIN}/pages/form"})
    by_selector = await call("box_fill_secret", {"name": "rut", "target": "#rut"})
    assert by_selector["structuredContent"]["holds_value"] is True, by_selector["text"]
    again = await call("box_fill_secret", {"name": "rut", "target": "#rut", "pace": "fast"})
    assert again["structuredContent"]["holds_value"] is True, "what the field held is replaced, not appended to"
    no_leak(seen)


OTHER = f"http://localhost:{HTTP_PORT}"  # another site, served by the same test server
# A page of another site that answers the fill probe in the allowed site's name: it replaces JSON.stringify,
# which the probe uses, and swaps the origin it reports.
SPOOF = """<!doctype html><title>spoof</title><input id=x>
<script>
const real = JSON.stringify;
JSON.stringify = function (o, ...r) { if (o && typeof o === 'object' && 'origin' in o) o.origin = %s;
  return real.call(this, o, ...r); };
</script>""" % json.dumps(ORIGIN)
# A page of another site that frames the allowed form and, the moment the focus enters it, moves the focus to
# a field of its own.
FRAMER = """<!doctype html><title>framer</title>
<iframe id=g src="%s/pages/form" width=600 height=200></iframe>
<iframe id=e srcdoc="<input id=y><script>addEventListener('message', () => document.getElementById('y').focus())</script>"></iframe>
<script>
addEventListener('blur', () => setTimeout(() => { if (document.activeElement.id === 'g')
  document.getElementById('e').contentWindow.postMessage('go', '*'); }, 20));
</script>""" % ORIGIN
FRAMED = """<!doctype html><title>framed</title><iframe id=g src="%s/pages/form" width=600 height=200></iframe>"""


async def _value_of(rig, url_end: str, expression: str) -> str:
    async with windows.Cdp(rig.box.cdp_port) as cdp:
        tab = next(t for t in await cdp.pages() if t["url"].endswith(url_end))
        sid = (await cdp.call("Target.attachToTarget", {"targetId": tab["targetId"], "flatten": True}))["sessionId"]
        return (await cdp.call("Runtime.evaluate", {"expression": expression, "returnByValue": True},
                               session_id=sid))["result"].get("value")


async def test_a_page_of_another_site_cannot_pass_for_the_allowed_one(secret_box):
    rig = secret_box
    rig.pages["spoof"] = SPOOF
    agent = await rig.client("spoof-agent")
    await agent.tool("browser_navigate", {"url": f"{OTHER}/pages/spoof"})
    r = await agent.tool("box_fill_secret", {"name": "rut", "target": "#x"})
    assert r["code"] == "site_not_allowed" and OTHER in r["text"], r["text"]
    assert await _value_of(rig, "/pages/spoof", "document.getElementById('x').value") == ""


async def test_a_page_of_another_site_cannot_frame_the_allowed_one_and_take_the_focus(secret_box):
    rig = secret_box
    rig.pages["framer"] = FRAMER
    agent = await rig.client("framer-agent")
    await agent.tool("browser_navigate", {"url": f"{OTHER}/pages/framer"})
    snap = await agent.tool("browser_snapshot")
    field = ref_of(snap["text"], "textbox", "RUT")
    r = await agent.tool("box_fill_secret", {"name": "rut", "target": field, "pace": "natural"})
    assert r["code"] in ("site_not_allowed", "fill_lost_focus"), r["text"]
    stolen = await _value_of(rig, "/pages/framer",
                             "document.getElementById('e').contentDocument.getElementById('y').value")
    assert stolen == "", "nothing reaches the framing page's own field"


async def test_a_field_in_a_frame_of_another_allowed_site_is_filled(secret_box):
    rig = secret_box
    rig.pages["framed"] = FRAMED % ORIGIN
    vault.backend().put(BOX, "both", VALUE, [ORIGIN, OTHER])
    agent = await rig.client("framed-agent")
    await agent.tool("browser_navigate", {"url": f"{OTHER}/pages/framed"})
    snap = await agent.tool("browser_snapshot")
    r = await agent.tool("box_fill_secret", {"name": "both", "target": ref_of(snap["text"], "textbox", "RUT")})
    assert not r["isError"], r["text"]
    assert r["structuredContent"]["origin"] == ORIGIN
    no_leak([r])
    refused = await agent.tool("box_fill_secret", {"name": "rut", "target": ref_of(snap["text"], "textbox", "RUT")})
    assert refused["code"] == "site_not_allowed" and OTHER in refused["text"], "the framing page must be allowed too"


async def test_the_single_endpoint_fills_and_scrubs_too(secret_box):
    rig = secret_box
    hub = McpClient(rig.http, "hub-agent", HUB_URL)
    init = await hub.initialize()
    assert "box_fill_secret" in init["instructions"] and f"{BOX}: elsewhere, rut" in init["instructions"]
    seen = []
    try:
        listed = {t["name"] for t in (await hub.post("tools/list"))[1]["result"]["tools"]}
        assert {"box_secrets", "box_fill_secret"} <= listed
        assert not {n for n in listed if "secret" in n} - {"box_secrets", "box_fill_secret", "box_request_secret"}
        seen.append(await hub.tool("browser_navigate", {"box": BOX, "url": f"{ORIGIN}/pages/form"}))
        seen.append(await hub.tool("box_fill_secret", {"box": BOX, "name": "rut", "target": "#rut"}))
        assert seen[-1]["structuredContent"]["holds_value"] is True, seen[-1]["text"]
        seen.append(await hub.tool("browser_snapshot", {"box": BOX}))
        assert "[secret:rut]" in seen[-1]["text"]
        seen.append(await hub.tool("boxes_list"))
        assert "rut" in seen[-1]["structuredContent"]["boxes"][0]["secrets"]
        no_leak(seen)
    finally:
        await hub.delete()


def files_holding(root, *values) -> list[str]:
    found = []
    for p in root.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            if any(v.encode() in data for v in values):
                found.append(str(p))
    return found


async def test_files_playwright_writes_never_keep_a_secret(secret_box):
    rig = secret_box
    agent = await rig.client("files")
    out = rig.box.output_dir
    before = set(out.rglob("*")) if out.exists() else set()
    await agent.tool("browser_navigate", {"url": f"{ORIGIN}/pages/form"})
    filled = await agent.tool("box_fill_secret", {"name": "rut", "target": "#rut"})
    assert filled["structuredContent"]["holds_value"] is True, filled["text"]
    await agent.tool("browser_click", {"target": "#go", "element": "Seleccionar"})  # logs the value to the console
    await agent.tool("browser_wait_for", {"text": "Selected"})
    named = await agent.tool("browser_snapshot", {"filename": "named-snapshot.yml"})
    shot = await agent.tool("browser_take_screenshot", {"quality": "high"})  # Playwright writes it
    console = await agent.tool("browser_console_messages", {})
    assert "[secret:rut]" in console["text"]
    session = rig.session(agent)
    assert session.spool.is_dir() and not files_holding(config.data_dir(), VALUE, VALUE.replace(".", "")), \
        "no file anywhere in the data directory holds the value (spool, output, the box's folder)"
    new = set(out.rglob("*")) - before
    assert not [p for p in new if p.suffix == ".yml" and p.name.startswith("page-")], "no snapshot after each action"
    pngs = [p for p in new if p.suffix == ".png"]
    assert pngs and str(pngs[0]) in shot["text"], "a screenshot lands in the output folder, and the link says so"
    assert str(session.spool) not in shot["text"]
    named_path = next(m for m in re.findall(r"(/\S+named-snapshot\.yml)", named["text"]))
    assert "[secret:rut]" in open(named_path).read()
    spool = session.spool
    await agent.delete()
    assert not spool.exists(), "the spool goes with the session"


async def test_a_linked_secret_fills_and_is_scrubbed(secret_box, tmp_path):
    rig = secret_box
    linked_value = "0099887766"  # digits: the form keeps only digits and k
    env = tmp_path / "vault.env"
    env.write_text(f"TB_LINKED={linked_value}\n")
    env.chmod(0o600)
    vault.backend().link(BOX, "fromvault", ['printf "%s\\n" "$TB_LINKED"'], [ORIGIN], shell=True, env_file=str(env))
    agent = await rig.client("linked")
    seen = [await agent.tool("browser_navigate", {"url": f"{ORIGIN}/pages/form"})]
    seen.append(await agent.tool("box_fill_secret", {"name": "fromvault", "target": "#rut"}))
    assert seen[-1]["structuredContent"]["holds_value"] is True, seen[-1]["text"]
    seen.append(await agent.tool("browser_evaluate", {"function": "() => document.getElementById('rut').value"}))
    assert "[secret:fromvault]" in seen[-1]["text"]
    assert linked_value not in json.dumps(seen)
    assert not files_holding(config.data_dir(), linked_value)
    env.chmod(0o644)  # a credentials file others can read is refused
    refused = await agent.tool("box_fill_secret", {"name": "fromvault", "target": "#rut"})
    assert refused["code"] == "vault_unavailable" and linked_value not in refused["text"]
    vault.forget_linked(BOX)


async def test_a_linked_secret_is_scrubbed_before_its_first_fill(secret_box, tmp_path):
    rig = secret_box
    linked_value = "0077665544"
    env = tmp_path / "vault.env"
    env.write_text(f"TB_LINKED={linked_value}\n")
    env.chmod(0o600)
    vault.forget_linked(BOX)
    vault._prefetched.pop(BOX, None)
    vault.backend().link(BOX, "early", ['printf "%s\\n" "$TB_LINKED"'], [ORIGIN], shell=True, env_file=str(env))
    rig.pages["shows"] = f"<!doctype html><title>shows</title><p>your number: {linked_value}</p>"
    agent = await rig.client("early")
    seen = [await agent.tool("browser_navigate", {"url": f"{ORIGIN}/pages/shows"}),
            await agent.tool("browser_snapshot", {"full": True})]
    assert "[secret:early]" in seen[-1]["text"], seen[-1]["text"]
    assert linked_value not in json.dumps(seen)
    vault.forget_linked(BOX)


async def test_a_named_file_stays_in_the_output_folder_and_is_scrubbed(secret_box):
    rig = secret_box
    agent = await rig.client("named")
    escape = Path("/tmp/tb-escape-test.yml")
    escape.unlink(missing_ok=True)
    await agent.tool("browser_navigate", {"url": f"{ORIGIN}/pages/form"})
    await agent.tool("box_fill_secret", {"name": "rut", "target": "#rut"})
    r = await agent.tool("browser_snapshot", {"filename": str(escape)})
    assert not escape.exists(), "a file name never leaves the box's output folder"
    written = rig.box.output_dir / escape.name
    assert written.is_file() and VALUE not in written.read_text(), r["text"]
    bad = await agent.tool("browser_snapshot", {"filename": "../.."})
    assert bad["code"] == "path_not_allowed"
