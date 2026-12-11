"""The real thing: a running TrumanBox container with at least one box.

Skipped unless told where it is::

    TRUMANBOX_LIVE_URL=http://127.0.0.1:16900 TRUMANBOX_LIVE_CONTAINER=trumanbox-dev \\
    TRUMANBOX_LIVE_RDP_IMAGE=trumanbox:dev-test pytest tests/test_runtime_live.py

``TRUMANBOX_LIVE_RDP_IMAGE`` is the ``test`` stage of docker/Dockerfile (it has FreeRDP). The RDP tests start a
throwaway container that shares the network of the TrumanBox container, connect to the box with ``xfreerdp3``
on a private screen, and look at what the client shows.
"""
from __future__ import annotations

import json
import os
import struct
import subprocess
import time
import urllib.error
import urllib.request

import pytest

URL = os.environ.get("TRUMANBOX_LIVE_URL", "")
CONTAINER = os.environ.get("TRUMANBOX_LIVE_CONTAINER", "")
RDP_IMAGE = os.environ.get("TRUMANBOX_LIVE_RDP_IMAGE", "")

pytestmark = pytest.mark.skipif(not (URL and CONTAINER), reason="needs TRUMANBOX_LIVE_URL and TRUMANBOX_LIVE_CONTAINER")


def sh(*argv: str, timeout: int = 60, check: bool = True) -> str:
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if check and done.returncode:
        raise AssertionError(f"{' '.join(argv)}\n{done.stdout}\n{done.stderr}")
    return done.stdout


def inside(script: str, **kw) -> str:
    return sh("docker", "exec", CONTAINER, "sh", "-c", script, **kw)


@pytest.fixture(scope="module")
def token() -> str:
    return inside("trumanbox token").strip()


def call(token: str, method: str, route: str) -> tuple[int, bytes]:
    request = urllib.request.Request(URL + route, method=method, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.status, response.read()


@pytest.fixture(scope="module")
def box(token) -> dict:
    _, body = call(token, "GET", "/api/state")
    boxes = json.loads(body)["boxes"]
    assert boxes, "the container has no boxes"
    call(token, "POST", f"/api/boxes/{boxes[0]['name']}/start")
    return boxes[0]


def png_size(png: bytes) -> tuple[int, int]:
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", png[16:24])


def test_box_is_up_and_isolated(token, box):
    _, body = call(token, "GET", "/api/state")
    status = next(s for s in json.loads(body)["boxes"] if s["name"] == box["name"])["status"]
    assert status["display"] and status["browser"] and status["rdp"]
    name, index = box["name"], box["index"]
    owners = inside("ps -eo user:32,args | grep -E 'Xvnc|remote-debugging-port|xrdp' | grep -v -e grep -e type=")
    assert f"box-{name}" in owners and "xrdp " in owners
    assert not [line for line in owners.splitlines() if line.startswith("root")]  # nothing of a box runs as root
    assert inside(f"stat -c '%a %U' /data/boxes/{name}/profile").split() == ["700", f"box-{name}"]
    assert inside("stat -c %a /data/secrets.json").strip() == "600"
    # Chromium's CDP answers on localhost inside the container and is not published.
    assert "Chrome" in inside(f"curl -s http://127.0.0.1:{9200 + index}/json/version")
    # The X display refuses clients that do not hold the box's cookie.
    refused = subprocess.run(["docker", "exec", CONTAINER, "sh", "-c", f"DISPLAY=:{index} xdotool getdisplaygeometry"],
                             capture_output=True, text=True)
    assert refused.returncode != 0


def test_screenshot_is_a_png_of_the_screen(token, box):
    status, png = call(token, "GET", f"/api/boxes/{box['name']}/screenshot.png")
    assert status == 200 and png_size(png)[0] >= 800
    _, thumb = call(token, "GET", f"/api/boxes/{box['name']}/screenshot.png?w=480")
    assert png_size(thumb)[0] == 480 and len(thumb) < len(png)


def test_revive_restarts_only_the_browser(token, box):
    name = box["name"]
    display_pid = inside(f"cat /run/trumanbox/{name}/display.pid").strip()
    inside(f"kill -9 $(cat /run/trumanbox/{name}/browser.pid)")
    _, body = call(token, "POST", f"/api/boxes/{name}/revive")
    done = json.loads(body)
    assert done["status"]["browser"] is True
    assert inside(f"cat /run/trumanbox/{name}/display.pid").strip() == display_pid
    assert not any(action.startswith("display") for action in done["actions"])
    # (the supervisor may have won the race and restarted the browser first: then there is nothing to report)
    assert all(action.startswith("browser") for action in done["actions"])


def mcp(token: str, box: str, method: str, params: dict | None = None, headers: dict | None = None,
        notification: bool = False) -> tuple[int, dict, dict]:
    """One MCP message to the real gateway, answered as plain JSON. Returns (status, reply headers, body)."""
    message: dict = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if not notification:
        message["id"] = 1
    request = urllib.request.Request(
        f"{URL}/mcp/{box}" if box else f"{URL}/mcp", data=json.dumps(message).encode(), method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                 "Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            raw = response.read()
            return response.status, dict(response.headers), json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        raw = error.read()
        return error.code, dict(error.headers), json.loads(raw) if raw else {}


def box_state(token: str, name: str) -> dict:
    _, body = call(token, "GET", "/api/state")
    return next(b for b in json.loads(body)["boxes"] if b["name"] == name)


def test_a_2025_11_25_session_client_drives_the_browser(token, box):
    name = box["name"]
    status, headers, reply = mcp(token, name, "initialize", {
        "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "live-session", "version": "1"}})
    assert status == 200 and reply["result"]["protocolVersion"] == "2025-11-25"
    assert "Autonomy of this box:" in reply["result"]["instructions"]
    session = {"Mcp-Session-Id": headers["Mcp-Session-Id"], "MCP-Protocol-Version": "2025-11-25"}
    assert mcp(token, name, "notifications/initialized", headers=session, notification=True)[0] == 202
    tools = {t["name"] for t in mcp(token, name, "tools/list", headers=session)[2]["result"]["tools"]}
    assert {"browser_navigate", "box_info", "screen_capture"} <= tools
    try:
        page = "data:text/html,<title>live-session-era</title><h1>hello</h1>"
        result = mcp(token, name, "tools/call", {"name": "browser_navigate", "arguments": {"url": page}},
                     headers=session)[2]["result"]
        assert not result.get("isError"), result
        assert "live-session-era" in json.dumps(result)
    finally:
        request = urllib.request.Request(f"{URL}/mcp/{name}", method="DELETE",
                                         headers={"Authorization": f"Bearer {token}", **session})
        assert urllib.request.urlopen(request, timeout=60).status == 200
    assert mcp(token, name, "tools/list", headers=session)[0] == 404


def test_the_single_server_reaches_a_box_by_name_and_leaves_no_session(token, box):
    """/mcp: one server for every box. Listing wakes nothing; a call names its box; release leaves nothing."""
    name = box["name"]
    status, headers, reply = mcp(token, "", "initialize", {
        "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "live-hub", "version": "1"}})
    assert status == 200 and reply["result"]["capabilities"]["tools"]["listChanged"] is True
    session = {"Mcp-Session-Id": headers["Mcp-Session-Id"], "MCP-Protocol-Version": "2025-11-25"}
    tools = {t["name"]: t for t in mcp(token, "", "tools/list", headers=session)[2]["result"]["tools"]}
    assert {"boxes_list", "box_create", "box_update", "box_sleep", "box_wake", "browser_navigate"} <= set(tools)
    assert "box" in tools["browser_navigate"]["inputSchema"]["required"]
    assert not {"box_delete", "box_remove", "box_password"} & set(tools)

    def tool(tool_name: str, **arguments) -> dict:
        result = mcp(token, "", "tools/call", {"name": tool_name, "arguments": arguments}, headers=session)[2]["result"]
        return result

    try:
        listed = tool("boxes_list")
        assert not listed.get("isError") and name in json.dumps(listed)
        assert all(s["client"] != "live-hub 1" for s in box_state(token, name)["sessions"]), "listing opened a session"
        page = "data:text/html,<title>live-single-server</title><h1>hello</h1>"
        result = tool("browser_navigate", box=name, url=page)
        assert not result.get("isError") and "live-single-server" in json.dumps(result), result
        assert any(s["client"].startswith("live-hub") for s in box_state(token, name)["sessions"])
        assert "unknown_box" in json.dumps(tool("browser_navigate", box="no-such-box", url=page))
        assert not tool("box_release").get("isError")
        assert not any(s["client"].startswith("live-hub") for s in box_state(token, name)["sessions"]), \
            "a released session still shows in the box"
    finally:
        request = urllib.request.Request(f"{URL}/mcp", method="DELETE",
                                         headers={"Authorization": f"Bearer {token}", **session})
        assert urllib.request.urlopen(request, timeout=60).status == 200
    assert mcp(token, "", "tools/list", headers=session)[0] == 404


def test_a_2026_07_28_stateless_client_drives_the_browser(token, box):
    name, version = box["name"], "2026-07-28"

    def stateless(method: str, params: dict | None = None, handle: str | None = "live-stateless", **extra):
        meta = {"io.modelcontextprotocol/protocolVersion": version,
                "io.modelcontextprotocol/clientInfo": {"name": "live-stateless", "version": "1"},
                "io.modelcontextprotocol/clientCapabilities": {}}
        headers = {"MCP-Protocol-Version": version, "Mcp-Method": method, **extra}
        if handle:
            headers["Trumanbox-Session"] = handle
        return mcp(token, name, method, {**(params or {}), "_meta": meta}, headers=headers)

    status, headers, reply = stateless("server/discover", handle=None)
    assert status == 400 and reply["error"]["code"] == -32000, "without a name for its session it is sent to initialize"
    status, headers, reply = stateless("server/discover")
    assert status == 200 and reply["result"]["supportedVersions"] == [version] and "Mcp-Session-Id" not in headers
    assert "box_view" in {t["name"] for t in stateless("tools/list")[2]["result"]["tools"]}
    page = "data:text/html,<title>live-stateless-era</title><h1>hello</h1>"
    result = stateless("tools/call", {"name": "browser_navigate", "arguments": {"url": page}},
                       **{"Mcp-Name": "browser_navigate"})[2]["result"]
    assert not result.get("isError") and result["resultType"] == "complete", result
    assert "live-stateless-era" in json.dumps(result)
    info = stateless("tools/call", {"name": "box_info", "arguments": {}}, **{"Mcp-Name": "box_info"})[2]["result"]
    assert info["structuredContent"]["my_windows"] == 1, "the same handle is the same session, with its window"
    released = stateless("tools/call", {"name": "box_release", "arguments": {}}, **{"Mcp-Name": "box_release"})[2]
    assert released["result"]["structuredContent"]["closed_windows"] == 1


def test_sleep_frees_the_browser_memory_and_a_tool_call_wakes_it(token, box):
    name = box["name"]
    call(token, "POST", f"/api/boxes/{name}/start")
    time.sleep(11)  # memory_mb is cached for 10 s
    awake = box_state(token, name)
    assert awake["status"]["up"] and not awake["status"]["asleep"] and awake["memory_mb"] > 150
    display_pid = inside(f"cat /run/trumanbox/{name}/display.pid").strip()

    _, body = call(token, "POST", f"/api/boxes/{name}/sleep?force=1")
    assert json.loads(body)["actions"]
    asleep = box_state(token, name)
    assert asleep["status"]["asleep"] and not asleep["status"]["up"] and not asleep["status"]["stopped"]
    assert asleep["status"]["display"] and asleep["status"]["rdp"], "people can still connect"
    assert asleep["memory_mb"] < 100 and asleep["memory_mb"] < awake["memory_mb"] / 3
    assert inside(f"cat /run/trumanbox/{name}/display.pid").strip() == display_pid
    assert call(token, "GET", f"/api/boxes/{name}/screenshot.png?w=200")[0] == 200
    time.sleep(20)  # longer than the supervisor's round: it must leave a sleeping box alone
    assert box_state(token, name)["status"]["asleep"]

    status, headers, reply = mcp(token, name, "initialize", {
        "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "live-waker", "version": "1"}})
    session = {"Mcp-Session-Id": headers["Mcp-Session-Id"], "MCP-Protocol-Version": "2025-11-25"}
    assert box_state(token, name)["status"]["asleep"], "connecting does not wake the box"
    info = mcp(token, name, "tools/call", {"name": "box_info", "arguments": {}}, headers=session)[2]["result"]
    assert info["structuredContent"]["asleep"] is True and info["structuredContent"]["browser_up"] is False
    assert box_state(token, name)["status"]["asleep"], "asking a box what it is does not wake it"
    started = time.time()
    tabs = mcp(token, name, "tools/call", {"name": "browser_tabs", "arguments": {"action": "list"}},
               headers=session)[2]["result"]
    took = time.time() - started
    assert not tabs.get("isError") and took < 30, "the first call that needs the browser wakes it"
    info = mcp(token, name, "tools/call", {"name": "box_info", "arguments": {}}, headers=session)[2]["result"]
    assert info["structuredContent"]["browser_up"] is True and info["structuredContent"]["asleep"] is False
    after = box_state(token, name)
    assert after["status"]["up"] and not after["status"]["asleep"]
    print(f"\nmemory awake {awake['memory_mb']} MB, asleep {asleep['memory_mb']} MB, woke in {took:.1f} s")
    request = urllib.request.Request(f"{URL}/mcp/{name}", method="DELETE",
                                     headers={"Authorization": f"Bearer {token}", **session})
    urllib.request.urlopen(request, timeout=60)


RDP_SCRIPT = r"""
Xvnc :90 -geometry 1700x1100 -SecurityTypes None -localhost -rfbport 5990 >/dev/null 2>&1 &
sleep 1.5
DISPLAY=:90 timeout 12 xfreerdp3 /v:127.0.0.1:$1 /u:$2 /p:$3 /cert:ignore /size:$4 >/dev/null 2>&1 &
sleep 8
DISPLAY=:90 xwininfo -root -children | grep -c FreeRDP
DISPLAY=:90 xwd -root -silent | xwdtopnm 2>/dev/null | ppmtopgm | pamsumm -mean -normalize -brief
"""


def rdp_client(port: int, user: str, password: str, size: str = "1600x1000") -> tuple[int, float]:
    """Connect with FreeRDP on a throwaway screen. Returns (client windows, mean brightness 0..1)."""
    out = sh("docker", "run", "--rm", "--memory=1g", "--network", f"container:{CONTAINER}", "--entrypoint", "sh",
             RDP_IMAGE, "-c", RDP_SCRIPT, "rdp", str(port), user, password, size, timeout=90).split()
    return int(out[0]), float(out[1])


@pytest.mark.skipif(not RDP_IMAGE, reason="needs TRUMANBOX_LIVE_RDP_IMAGE")
def test_rdp_shows_the_box_screen_and_rejects_a_wrong_password(box):
    name, port = box["name"], 3389 + box["index"]
    password = inside(f"python3 -c \"from trumanbox import secrets; print(secrets.box_password('{name}'))\"").strip()
    geometry = inside(f"XAUTHORITY=/run/trumanbox/{name}/Xauthority DISPLAY=:{box['index']} xdotool getdisplaygeometry")

    windows, brightness = rdp_client(port, name, password)
    assert windows >= 1 and brightness > 0.3, "the RDP client should be showing the browser"

    # Any user name works: only the box password counts.
    windows, brightness = rdp_client(port, "someone-else", password, size="1280x800")
    assert windows >= 1 and brightness > 0.3
    # A client of another size does not resize the screen the agent is using.
    assert inside(f"XAUTHORITY=/run/trumanbox/{name}/Xauthority DISPLAY=:{box['index']} xdotool getdisplaygeometry") == geometry

    wrong = "".join(reversed(password))
    if wrong == password:
        wrong = "x" + password[1:]
    _, brightness = rdp_client(port, name, wrong)
    assert brightness < 0.1, "with a wrong password the client must not see the screen"
    time.sleep(0.5)
    # It is Xvnc that says no: xrdp only forwards what the client typed.
    assert "Authentication failed" in inside(f"tail -n 20 /data/boxes/{name}/state/logs/display.log")
