"""The viewer on a touch screen (trumanbox/web/touch.js): gestures and the math behind zoom and pointing.

touch.js has no DOM, so node runs it here. The end-to-end check (a phone emulated by Playwright, touching a
real box's screen through the viewer) is done by hand against a throwaway container.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")


def run(script: str):
    prelude = 'import * as T from "./trumanbox/web/touch.js";\n'
    out = subprocess.run(["node", "--input-type=module", "-e", prelude + script], cwd=ROOT,
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# A recorder: a fake clock and the gestures the recognizer reports, in order.
RECORDER = """
let now = 0;
const timers = new Map();
let nextId = 1;
const clock = {
  set(fn, ms) { const id = nextId++; timers.set(id, { at: now + ms, fn }); return id; },
  clear(id) { timers.delete(id); },
};
function advance(ms) {
  now += ms;
  for (const [id, tm] of [...timers]) if (tm.at <= now) { timers.delete(id); tm.fn(); }
}
const log = [];
const names = ["pressStart", "pressCancel", "tap", "longPress", "dragStart", "dragMove", "dragEnd",
               "pinchStart", "pinchMove", "pinchEnd", "twoTap", "doubleTwoTap"];
const on = Object.fromEntries(names.map((n) => [n, (...a) => log.push([n, ...a])]));
const g = new T.Gestures(on, clock);
const kinds = () => log.map((e) => e[0]);
"""


def test_a_tap_is_a_click_where_the_finger_went_down():
    got = run(RECORDER + """
      g.start(1, 100, 200, now); advance(80); g.move(1, 104, 203); g.end(1, 104, 203, now);
      console.log(JSON.stringify({ kinds: kinds(), tap: log.find((e) => e[0] === "tap")[1], state: g.state }));
    """)
    assert got["kinds"] == ["pressStart", "pressCancel", "tap"]
    assert got["tap"] == {"x": 100, "y": 200}
    assert got["state"] == "idle"


def test_holding_a_finger_is_a_long_press_once_and_nothing_on_release():
    got = run(RECORDER + """
      g.start(1, 50, 60, now); advance(T.LONG_MS - 1);
      const before = kinds().slice();
      advance(1); g.move(1, 52, 61); g.end(1, 52, 61, now);
      console.log(JSON.stringify({ before, after: kinds(), long: T.LONG_MS }));
    """)
    assert got["before"] == ["pressStart"]
    assert got["after"] == ["pressStart", "longPress"]
    assert 400 <= got["long"] <= 700


def test_a_finger_that_moves_drags_from_where_it_started_and_never_taps():
    got = run(RECORDER + """
      g.start(1, 100, 300, now); advance(50); g.move(1, 100, 280); advance(50); g.move(1, 100, 200);
      advance(T.LONG_MS); g.end(1, 100, 190, now);
      console.log(JSON.stringify({ kinds: kinds(), first: log[2], last: log.at(-1) }));
    """)
    assert got["kinds"] == ["pressStart", "pressCancel", "dragStart", "dragMove", "dragMove", "dragEnd"]
    assert got["first"] == ["dragStart", {"x": 100, "y": 300}]
    assert got["last"] == ["dragEnd", {"x": 100, "y": 190}]


def test_two_fingers_pinch_and_a_second_finger_cancels_the_long_press():
    got = run(RECORDER + """
      g.start(1, 100, 100, now); advance(40); g.start(2, 200, 100, now);
      g.move(2, 260, 100); g.move(1, 80, 100); advance(T.LONG_MS * 2);
      g.end(1, 80, 100, now); g.end(2, 260, 100, now);
      console.log(JSON.stringify({ kinds: kinds(), start: log.find((e) => e[0] === "pinchStart"),
                                   move: log.filter((e) => e[0] === "pinchMove").at(-1) }));
    """)
    assert got["kinds"] == ["pressStart", "pressCancel", "pinchStart", "pinchMove", "pinchMove", "pinchEnd"]
    assert got["start"][1:] == [{"x": 150, "y": 100}, 100]
    assert got["move"][1:] == [{"x": 170, "y": 100}, 180]


def test_a_double_two_finger_tap_resets_and_a_single_one_does_not():
    got = run(RECORDER + """
      const tap2 = () => { g.start(1, 100, 100, now); g.start(2, 150, 100, now); advance(60);
                            g.end(1, 100, 100, now); g.end(2, 150, 100, now); };
      tap2(); const one = kinds().filter((k) => k === "doubleTwoTap").length;
      advance(200); tap2(); const two = kinds().filter((k) => k === "doubleTwoTap").length;
      advance(1000); tap2(); const late = kinds().filter((k) => k === "doubleTwoTap").length;
      console.log(JSON.stringify({ one, two, late, taps: kinds().includes("tap") }));
    """)
    assert got == {"one": 0, "two": 1, "late": 1, "taps": False}


def test_a_third_finger_is_ignored_and_a_cancel_never_clicks():
    got = run(RECORDER + """
      g.start(1, 0, 0, now); g.start(2, 100, 0, now); g.start(3, 50, 50, now);
      g.move(3, 300, 300); g.end(3, 300, 300, now); g.end(1, 0, 0, now); g.end(2, 100, 0, now);
      const three = kinds().slice(); log.length = 0;
      g.start(4, 10, 10, now); g.end(4, 10, 10, now, true);
      console.log(JSON.stringify({ three, cancelled: kinds(), state: g.state }));
    """)
    assert "pinchStart" not in got["three"]
    assert got["cancelled"] == ["pressStart", "pressCancel"]
    assert got["state"] == "idle"


def test_pinch_keeps_the_point_under_the_fingers_and_stays_in_range():
    got = run("""
      const o = { x: 0, y: 48 };
      const m0 = { x: 200, y: 300 }, m = { x: 220, y: 330 };
      const v = T.pinchView({ o, m0, m, d0: 100, d: 250, z0: 40, zMin: 40 });
      const under = T.transformPoint(v, o, m0);
      const big = T.pinchView({ o, m0, m: m0, d0: 10, d: 1000, z0: 100, zMin: 40 });
      const small = T.pinchView({ o, m0, m: m0, d0: 100, d: 10, z0: 100, zMin: 40 });
      const pan = T.pinchView({ o, m0, m, d0: 100, d: 100, z0: 150, zMin: 40 });
      console.log(JSON.stringify({ z: v.z, s: v.s, under, big: big.z, small: small.z, pan }));
    """)
    assert got["z"] == pytest.approx(100) and got["s"] == pytest.approx(2.5)
    assert got["under"]["x"] == pytest.approx(220) and got["under"]["y"] == pytest.approx(330)
    assert got["big"] == 400 and got["small"] == 40
    assert got["pan"]["s"] == 1 and got["pan"]["tx"] == 20 and got["pan"]["ty"] == 30


def test_a_tap_lands_on_the_box_pixel_under_it_when_zoomed_and_scrolled():
    """Zoom in around a point, commit it as scroll offsets, tap: the box pixel is the one that was there."""
    got = run("""
      const W = 1280, H = 800;               // the box's screen
      const area = { w: 390, h: 700, top: 48 };  // a phone in portrait, under the top bar
      const fit = T.fitZoom(W, H, area.w, area.h);
      // At fit the canvas is centered vertically.
      const c0 = { left: 0, top: area.top + (area.h - (H * fit) / 100) / 2, width: (W * fit) / 100, height: (H * fit) / 100 };
      const finger = { x: 300, y: c0.top + c0.height * 0.6 };
      const target = T.clientToBox(finger, c0, W, H);
      const o = { x: 0, y: area.top };
      const view = T.pinchView({ o, m0: finger, m: finger, d0: 100, d: 400, z0: fit, zMin: fit });
      const want = T.transformPoint(view, o, { x: c0.left, y: c0.top });
      // After the commit the canvas is W*z by H*z inside a scroller; its corner at scroll 0 is (0, top).
      const z = view.z, cw = (W * z) / 100, ch = (H * z) / 100;
      const scroll = T.scrollFor(want, { x: 0, y: area.top }, { left: 0, top: 0 });
      const c1 = { left: -scroll.left, top: area.top - scroll.top, width: cw, height: ch };
      const after = T.clientToBox(finger, c1, W, H);
      console.log(JSON.stringify({ fit, z, target, after, scroll }));
    """)
    assert got["fit"] == pytest.approx(390 / 1280 * 100)
    assert got["z"] == pytest.approx(got["fit"] * 4)
    assert abs(got["after"]["x"] - got["target"]["x"]) <= 1 and abs(got["after"]["y"] - got["target"]["y"]) <= 1
    assert got["scroll"]["left"] > 0 and got["scroll"]["top"] > 0


def test_scrolling_follows_the_finger_and_keys_cover_tildes_and_backspace():
    got = run("""
      const up = T.wheelDelta(0, -100, 0.5);  // finger up 100 px on a half-size picture
      const zoomed = T.wheelDelta(30, 0, 2);
      const keys = [..."aZ~ñáü€\\n"].map(T.charKeysym);
      const diffs = [T.textDiff(" ", " hola"), T.textDiff(" hola", " hol"), T.textDiff(" ", ""),
                     T.textDiff(" hola", " hola mundo"), T.textDiff(" que", " qué"), T.textDiff(" a", " 😀")];
      console.log(JSON.stringify({ up, zoomed, keys, diffs }));
    """)
    assert got["up"]["dy"] > 0 and got["up"]["dx"] == 0
    # 100 client px at half size is 200 box px: 2.5 wheel steps of 80 box px, 50 delta each in noVNC.
    assert got["up"]["dy"] == pytest.approx(125)
    assert got["zoomed"]["dx"] < 0
    assert got["keys"] == [0x61, 0x5A, 0x7E, 0xF1, 0xE1, 0xFC, 0x010020AC, 0xFF0D]
    assert got["diffs"] == [
        {"back": 0, "text": "hola"}, {"back": 1, "text": ""}, {"back": 1, "text": ""},
        {"back": 0, "text": " mundo"}, {"back": 1, "text": "é"}, {"back": 1, "text": "😀"},
    ]


def test_the_viewer_uses_its_own_touch_handling_and_says_it_in_both_languages():
    viewer = (ROOT / "trumanbox/web/viewer.js").read_text()
    html = (ROOT / "trumanbox/web/viewer.html").read_text()
    assert 'from "./touch.js"' in viewer
    assert "capture: true, passive: false" in viewer  # before noVNC's canvas handler, and allowed to cancel
    assert "user-scalable=no" in html and "viewport-fit=cover" in html
    i18n = (ROOT / "trumanbox/web/i18n.js").read_text()
    for key in ("viewer.touch.keyboard", "viewer.touch.right", "viewer.touch.select", "viewer.touch.hint",
                "viewer.handoff.done.short", "viewer.handoff.show", "viewer.handoff.hide", "viewer.more"):
        assert i18n.count(f'"{key}":') == 2, key


def test_a_phone_gets_one_compact_row_with_done_in_it():
    """On a phone the bar is one row: Done stays in it, the request folds over the screen, the rest is a menu."""
    viewer = (ROOT / "trumanbox/web/viewer.js").read_text()
    css = (ROOT / "trumanbox/web/trumanbox.css").read_text()
    assert "compactMq" in viewer and "answerDone(doneBtn)" in viewer and "answerDone(done)" in viewer
    assert 'role: "menu"' in viewer and "setSheet(false)" in viewer
    assert "body:not(.compact) .viewer-done" in css and ".compact .viewer-tools" in css


def test_hold_then_move_is_a_press_hold_drag_for_sliders():
    got = run(RECORDER + """
      on.longMove = (p) => log.push(["longMove", p]);
      on.longEnd = (p) => log.push(["longEnd", p]);
      g.start(1, 50, 60, now); advance(T.LONG_MS); g.move(1, 90, 61); g.move(1, 150, 62); g.end(1, 150, 62, now);
      console.log(JSON.stringify({ kinds: kinds(), last: log[log.length - 1][1] }));
    """)
    assert got["kinds"] == ["pressStart", "longPress", "longMove", "longMove", "longEnd"]
    assert got["last"] == {"x": 150, "y": 62}


def test_a_drag_reaches_the_box_in_small_steps():
    got = run("""
      const s = T.steps({ x: 0, y: 0 }, { x: 30, y: 40 }, 4);
      const gaps = s.map((p, i) => Math.hypot(p.x - (i ? s[i - 1].x : 0), p.y - (i ? s[i - 1].y : 0)));
      console.log(JSON.stringify({ n: s.length, last: s[s.length - 1], max: Math.max(...gaps), one: T.steps({x:1,y:1},{x:1,y:1}).length }));
    """)
    assert got["n"] == 13 and got["last"] == {"x": 30, "y": 40} and got["max"] <= 4
    assert got["one"] == 1, "no movement still ends on the point"


def test_zooming_twice_keeps_the_touched_point_in_place():
    got = run("""
      const c = { x: 10, y: 20 }, p = { x: 110, y: 220 };
      const to = T.zoomAround(c, p, 2);
      // the point was 100, 200 px from the corner; at 2x it is 200, 400 from the new corner
      console.log(JSON.stringify({ to, under: { x: to.x + (p.x - c.x) * 2, y: to.y + (p.y - c.y) * 2 } }));
    """)
    assert got["under"] == {"x": 110, "y": 220}


def test_a_quick_tap_that_wanders_a_little_is_still_a_click_and_a_slow_one_is_not():
    """From a phone (Reddit, S24 Ultra): a thumb rolls as it lifts. Quick and within TAP_SLOP_PX: a click where
    it went down. Held longer and moved: a scroll, never a click and never a long press."""
    got = run(RECORDER + """
      g.start(1, 100, 200, now); advance(60); g.move(1, 112, 208, now); advance(40); g.end(1, 114, 209, now);
      const quick = kinds().slice(); const at = log.find((e) => e[0] === "tap")?.[1]; log.length = 0;
      g.start(2, 100, 200, now); advance(T.TAP_MS + 50); g.move(2, 115, 200, now); advance(50); g.end(2, 115, 200, now);
      const slow = kinds().slice(); log.length = 0;
      g.start(3, 100, 200, now); advance(50); g.move(3, 100, 200 + T.TAP_SLOP_PX + 5, now); g.end(3, 100, 230, now);
      const far = kinds().slice(); log.length = 0;
      g.start(4, 100, 200, now); advance(50); g.move(4, 115, 200, now); advance(T.LONG_MS); g.end(4, 115, 200, now);
      const held = kinds().slice();
      console.log(JSON.stringify({ quick, at, slow, far, held }));
    """)
    assert got["quick"] == ["pressStart", "pressCancel", "tap"] and got["at"] == {"x": 100, "y": 200}
    assert "tap" not in got["slow"] and "dragStart" in got["slow"]
    assert "tap" not in got["far"] and "dragStart" in got["far"]
    assert "tap" not in got["held"] and "longPress" not in got["held"]


def test_zoom_goes_out_past_75_to_fit_and_no_further_than_25_or_fit():
    """From a phone: the - button stopped at 75%, a desktop screen fits a phone at about 30%."""
    got = run("""
      const walk = (from, dir, fit) => { const out = []; let z = from;
        for (let i = 0; i < 20; i++) { const n = T.nextZoom(z, dir, fit); if (n === null) break; out.push(n); z = n === "fit" ? fit : n; }
        return out; };
      console.log(JSON.stringify({ phone: walk(100, -1, 24), phoneUp: walk(24, 1, 24), desk: walk(100, -1, 80),
                                   floors: [T.zoomFloor(24), T.zoomFloor(80), T.zoomFloor(0)] }));
    """)
    assert got["phone"] == [75, 67, 50, 33, "fit"]
    assert got["phoneUp"][:2] == [33, 50] and got["phoneUp"][-1] == 200
    assert got["desk"] == ["fit", 75, 67, 50, 33, 25]  # fitting (80%) is a stop on the way
    assert got["floors"] == [24, 25, 25]


def test_an_i_beam_is_a_text_cursor_and_an_arrow_or_a_hand_is_not():
    got = run("""
      const img = (w, h, on) => { const a = new Uint8Array(w * h * 4);
        for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (on(x, y)) a[(y * w + x) * 4 + 3] = 255; return a; };
      const beam = img(24, 24, (x, y) => y >= 3 && y <= 20 && (x === 11 || ((y <= 4 || y >= 19) && x >= 8 && x <= 14)));
      const arrow = img(24, 24, (x, y) => y >= 1 && y <= 19 && x >= 1 && x <= 1 + y * 0.6);
      const hand = img(24, 24, (x, y) => y >= 2 && y <= 21 && x >= 4 && x <= 19);
      const empty = img(24, 24, () => false);
      console.log(JSON.stringify([beam, arrow, hand, empty].map((a) => T.isTextCursor(a, 24, 24))));
    """)
    assert got == [True, False, False, False]


def test_the_phone_keyboard_is_labelled_offered_on_text_and_its_enter_is_not_lost():
    viewer = (ROOT / "trumanbox/web/viewer.js").read_text()
    css = (ROOT / "trumanbox/web/trumanbox.css").read_text()
    i18n = (ROOT / "trumanbox/web/i18n.js").read_text()
    # Gboard and Samsung keep a word composing until a space; their Enter (keyCode 13) must still go out.
    assert 'e.key === "Enter" && e.keyCode === 13' in viewer
    assert "viewer-kbd-label" in viewer and "watchCursor(rfb)" in viewer and "offerKeyboard()" in viewer
    # No page zoom from anywhere on the viewer page, Safari included.
    assert "touch-action: pan-x pan-y" in css and '"gesturestart"' in viewer
    for key in ("viewer.touch.type", "viewer.touch.type.hint"):
        assert i18n.count(f'"{key}":') == 2, key
