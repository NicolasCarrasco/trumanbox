"""Fewer tokens per call (trumanbox/mcp/lean.py), site notes and the daily count, without a browser.
The same against a real browser is in test_mcp_browser.py ("tokens")."""
from __future__ import annotations

import base64
import struct
import zlib
from types import SimpleNamespace

import pytest

from trumanbox import config, memory
from trumanbox.mcp import lean, tally, tools
from trumanbox.mcp.windows import BoxError

VIEW = 800  # viewport height of the made-up snapshots


def snapshot(items: int = 40) -> str:
    """A page: a banner and a heading on screen, a long list running far below the view, a heading below."""
    lines = ["- generic [ref=e1] [box=0,0,1280,5000]:",
             "  - banner [ref=e2] [box=0,0,1280,60]:",
             '    - link "Home" [ref=e3] [cursor=pointer] [box=10,10,80,20]:',
             "      - /url: /",
             '  - heading "Today" [level=1] [ref=e4] [box=10,80,400,40]',
             "  - list [ref=e5] [box=0,130,1280,4000]:"]
    for i in range(items):
        y = 130 + i * 100
        lines += [f"    - listitem [ref=e{10 + i}] [box=0,{y},1280,90]:",
                  f'      - link "Story {i}" [ref=e{100 + i}] [cursor=pointer] [box=10,{y},300,20]']
    lines.append('  - heading "Archive" [level=2] [ref=e9] [box=10,4500,300,30]')
    return "\n".join(lines)


def test_a_compact_snapshot_keeps_what_is_on_screen_and_an_outline_of_the_rest():
    done = lean.compact(snapshot(), VIEW)
    text = done.yaml
    assert "[box=" not in text and "[cursor=pointer]" not in text
    assert 'link "Home" [ref=e3]' in text and 'heading "Today"' in text
    assert 'link "Story 0"' in text and 'link "Story 7"' in text, "items within the view (and a little below)"
    assert 'link "Story 30"' not in text, "items far below the view are left out"
    assert "headings outside the view" in text and 'heading "Archive" [level=2] [ref=e9]' in text
    assert text.count('heading "Archive"') == 1
    assert done.below > 0 and done.above == 0 and done.left_out == done.below
    assert len(text) < len(snapshot()) / 3


def test_without_a_viewport_only_long_lists_are_cut():
    done = lean.compact(snapshot(), None)
    assert done.lists_cut == 40 - lean.LIST_KEEP
    assert 'link "Story 9"' in done.yaml and 'link "Story 10"' not in done.yaml
    assert f'… {40 - lean.LIST_KEEP} more listitem (browser_snapshot {{target: "e5"}} shows them)' in done.yaml


def test_a_compact_result_says_how_to_get_the_whole_page():
    result = {"content": [{"type": "text", "text": "### Page\n- Page URL: https://x.test/\n### Snapshot\n```yaml\n"
                                                    + snapshot() + "\n```"}]}
    out, done = lean.compact_result(result, VIEW)
    text = out["content"][0]["text"]
    assert text.startswith("### Page") and "Compact snapshot:" in text and "{full: true}" in text
    assert result["content"][0]["text"].count("Story 30") == 1, "the original is not changed"
    assert lean.page_url(out) == "https://x.test/"


def test_changes_are_a_short_diff_or_nothing():
    before = lean.plain(snapshot(5))
    after = before.replace('link "Story 2"', 'link "Story 2 (read)"')
    diff, changed = lean.changes(before, after)
    assert changed == 1 and '+       - link "Story 2 (read)"' in diff and '-       - link "Story 2" ' in diff
    assert diff.startswith('      - listitem [ref=e12]:'), "the line above, for context"
    assert lean.changes(before, before) == (None, 0)
    assert lean.changes(before, lean.plain(snapshot(60)), limit=10)[0] is None, "too much changed to diff"


def png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IEND", b""))


def jpeg(width: int, height: int) -> bytes:
    return (b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\0" + b"\0" * 9
            + b"\xff\xc0" + struct.pack(">HBHH", 17, 8, height, width) + b"\0" * 10)


def test_images_are_counted_by_their_pixels_after_the_api_scales_them():
    assert lean.image_size(png(1599, 912)) == (1599, 912) and lean.image_size(jpeg(1280, 737)) == (1280, 737)
    assert lean.image_tokens(1280, 737) == 1258
    assert lean.image_tokens(1599, 912) == lean.image_tokens(3200, 1824) == 1534, "big images are scaled down first"
    cost = lean.estimate({"content": [{"type": "text", "text": "x" * 400},
                                      {"type": "image", "data": base64.b64encode(jpeg(1024, 590)).decode()}]})
    assert cost == {"text": 100, "image": 806, "total": 906}


def test_screenshot_qualities():
    assert lean.shot_plan("normal", 1600, 900) == (0.8, 70)
    assert lean.shot_plan("low", 1024, 500) == (1.0, 60)
    assert lean.shot_plan("high", 1600, 900) == (1.0, None)


def test_snapshot_arguments():
    args = {}
    assert tools._snapshot_args("browser_snapshot", args) == {"mode": "compact", "whole": True} and args == {"boxes": True}
    args = {"full": True}
    assert tools._snapshot_args("browser_snapshot", args)["mode"] == "full" and args == {}
    args = {"changes": True}
    assert tools._snapshot_args("browser_snapshot", args)["mode"] == "changes"
    args = {"target": "e5"}
    assert tools._snapshot_args("browser_snapshot", args) == {"mode": "full", "whole": False}
    assert tools._snapshot_args("browser_click", {}) is None


def test_the_tool_list_offers_the_new_arguments():
    listed = tools.annotate([{"name": "browser_snapshot", "inputSchema": {"type": "object", "properties": {}}},
                             {"name": "browser_take_screenshot", "inputSchema": {"type": "object", "properties": {}}}])
    snap, shot = listed
    assert {"full", "changes"} <= set(snap["inputSchema"]["properties"])
    assert {"quality", "region"} <= set(shot["inputSchema"]["properties"])
    assert "compact by default" in snap["description"]


# ---------------------------------------------------------------------- site notes

@pytest.fixture
def boxes(monkeypatch, tmp_path):
    monkeypatch.setenv("TRUMANBOX_DATA", str(tmp_path / "data"))
    cfg = config.Config()
    for name in ("work", "personal"):
        config.add_box(cfg, name)
    config.save(cfg)
    return config.load().boxes


def test_site_notes_are_checked_like_notes(boxes):
    box = boxes["work"]
    memory.update(box, site_notes={"https://www.Facebook.com/login": "Sign in with the password saved in Chrome, "
                                                                     "account ana@example.com"})
    assert list(memory.load(box)["site_notes"]) == ["facebook.com"]
    with pytest.raises(memory.NoteRefused):
        memory.clean_site_notes({"facebook.com": "password: hunter2!"})
    with pytest.raises(ValueError):
        memory.clean_site_notes({"not a domain": "x"})
    assert memory.clean_site_notes({"facebook.com": ""}) == {}, "an empty note drops the site"


def test_agents_add_and_rewrite_site_notes(boxes):
    box = boxes["work"]
    memory.add_site_note(box, "accounts.google.com", "Pick ana@example.com in the account chooser")
    memory.add_site_note(box, "accounts.google.com", "Asks for a code by SMS to the person")
    note = memory.load(box)["site_notes"]["accounts.google.com"]
    assert note.startswith("Pick ana@example.com") and "\n" in note and "Asks for a code" in note
    assert memory.site_note_for(memory.load(box), "accounts.google.com")[0][0] == "accounts.google.com"
    assert memory.site_note_for(memory.load(box), "mail.google.com") == []
    memory.add_site_note(box, "accounts.google.com", "", replace=True)
    assert memory.load(box)["site_notes"] == {}
    with pytest.raises(memory.NoteRefused):
        memory.add_site_note(box, "github.com", "the code is 482913")


def test_box_note_with_scope_site(boxes):
    box = boxes["work"]
    done = tools.note_box(box, {"site": "github.com", "note": "Signed in as octo-ana; check the avatar before "
                                                              "confirming", "scope": "site"})
    assert not done["isError"] and done["structuredContent"]["site"] == "github.com"
    for args, code in (({"site": "github.com", "note": "x", "scope": "page"}, "invalid_arguments"),
                       ({"note": "x", "scope": "site"}, "invalid_arguments"),
                       ({"site": "github.com", "note": "token ghp_abcdefghijklmnop", "scope": "site"}, "note_refused")):
        with pytest.raises(BoxError) as e:
            tools.note_box(box, args)
        assert e.value.code == code


def test_a_site_note_reaches_a_session_once(boxes):
    box = boxes["work"]
    memory.update(box, site_notes={"google.com": "Use ana@example.com"})
    session = SimpleNamespace(box=box, site_notes_shown=set())
    first = {"content": [{"type": "text", "text": "### Page\n- Page URL: https://accounts.google.com/x"}]}
    tools._site_notes(session, first, ["https://accounts.google.com/x"])
    assert "Site note for google.com" in first["content"][-1]["text"] and "ana@example.com" in first["content"][-1]["text"]
    again = {"content": [{"type": "text", "text": ""}]}
    tools._site_notes(session, again, ["https://mail.google.com/"])
    assert len(again["content"]) == 1, "said once per session"


# ---------------------------------------------------------------------- the daily count

def test_tokens_are_counted_per_box_and_day(boxes, monkeypatch):
    monkeypatch.setattr(tally, "_days", {})
    monkeypatch.setattr(tally, "_loaded", True)
    tally.record("work", "browser_snapshot", 1000)
    tally.record("work", "browser_snapshot", 500)
    tally.record("work", "browser_click", 20)
    tally.record(None, "boxes_list", 99)
    today = tally.today("work")
    assert today["tokens"] == 1520 and today["calls"] == 3
    assert today["top"][0] == {"tool": "browser_snapshot", "tokens": 1500}
    assert tally.today("personal") == {"tokens": 0, "calls": 0, "top": []}


def test_image_quality_is_a_box_setting(boxes):
    cfg = config.load()
    config.update_box(cfg, "work", image_quality="low")
    config.save(cfg)
    assert config.load().boxes["work"].image_quality == "low"
    assert config.load().boxes["personal"].image_quality == "normal"
    with pytest.raises(ValueError):
        config.update_box(cfg, "work", image_quality="huge")


def test_region_is_checked():
    with pytest.raises(BoxError):
        tools._region({"x": 0, "y": 0, "width": "wide", "height": 10})
    assert tools._region({"x": 1, "y": 2, "width": 3, "height": 4}) == (1, 2, 3, 4)
