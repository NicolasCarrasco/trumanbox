// Touch input for the viewer: what a finger means on a phone or tablet.
//
// noVNC ships its own gesture handler (pinch = Ctrl+wheel in the box, long press = right click after 1 s).
// The viewer replaces it: it listens on the element around noVNC's canvas, before the canvas does, and
// turns touches into these actions:
//
//   one finger tap            left click where the finger went down (a quick one may wander TAP_SLOP_PX)
//   one finger long press     double click (after LONG_MS; the viewer shows a ring and vibrates)
//   one finger drag           scroll the page in the box (wheel), or press-move-release in "select" mode
//   hold, then move           in "select" mode: press, hold, move and release (sliders, drag and drop)
//   two fingers pinch / drag  zoom and pan the VIEW (the viewer's own scale, the box does not change)
//   two-finger double tap     back to fit
//
// This file has no DOM: the recognizer gets touch points and calls back, and the math is plain functions,
// so tests/test_viewer_touch.py runs it under node.

export const MOVE_PX = 10; // a finger that moves less than this is still a tap or a long press
export const TAP_SLOP_PX = 24; // a quick touch may wander this far and still be a tap (a thumb rolls as it lifts)
export const TAP_MS = 250; // "quick": lifted within this
export const LONG_MS = 500;
export const TWO_TAP_MS = 300; // two fingers down and up within this is a two-finger tap
export const DOUBLE_MS = 450; // two two-finger taps within this reset the view
export const ZOOM_MAX = 400; // percent of the box's real pixels
export const ZOOM_MIN = 25; // the smallest view, unless fitting the whole screen needs less
export const ZOOM_STEPS = [25, 33, 50, 67, 75, 100, 125, 150, 175, 200]; // the - and + buttons

/** The smallest zoom the view may take: the whole screen in the window, or ZOOM_MIN if that is smaller. */
export function zoomFloor(fit) {
  return Math.min(fit > 0 ? fit : ZOOM_MIN, ZOOM_MIN);
}

/**
 * The zoom the - or + button goes to from `now`: the next step in that direction, where fitting the window
 * counts as one more step (returned as "fit"). null at either end.
 */
export function nextZoom(now, direction, fit) {
  const near = (a, b) => Math.abs(a - b) <= Math.max(1, b * 0.03);
  const stops = [...ZOOM_STEPS.filter((z) => !near(z, fit)), fit].filter((z) => z >= zoomFloor(fit) - 0.01).sort((a, b) => a - b);
  const next = direction > 0 ? stops.find((z) => z > now + 0.5) : [...stops].reverse().find((z) => z < now - 0.5);
  if (next === undefined) return null;
  return next === fit ? "fit" : next;
}
export const REMOTE_PX_PER_NOTCH = 80; // finger travel, in the box's pixels, for one wheel step
export const NOVNC_WHEEL_STEP = 50; // noVNC sends one wheel button press per 50 px of wheel delta

const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
const mid = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
export const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n));

/**
 * The view during a pinch, as a CSS transform of the element that holds the screen (origin at its top-left
 * corner `o`, in client pixels). The point that was under the fingers' midpoint `m0` stays under the
 * midpoint `m`, and the scale follows the distance between the fingers, kept within [zMin, zMax].
 * Returns the new zoom `z` (percent) and the transform `s`, `tx`, `ty`.
 */
export function pinchView({ o, m0, m, d0, d, z0, zMin, zMax = ZOOM_MAX }) {
  const z = clamp(z0 * (d0 > 0 ? d / d0 : 1), Math.min(zMin, z0), Math.max(zMax, z0));
  const s = z / z0;
  return { z, s, tx: m.x - o.x - s * (m0.x - o.x), ty: m.y - o.y - s * (m0.y - o.y) };
}

/** Where a client point `p` is drawn under that transform (same origin `o`). */
export function transformPoint(view, o, p) {
  return { x: o.x + view.tx + view.s * (p.x - o.x), y: o.y + view.ty + view.s * (p.y - o.y) };
}

/**
 * The scroll offsets that put the canvas's top-left corner at `want` (client pixels), given where it is
 * drawn now (`now`) and the scroll offsets now. The browser clamps what is out of range.
 */
export function scrollFor(want, now, scroll) {
  return { left: Math.round(scroll.left + now.x - want.x), top: Math.round(scroll.top + now.y - want.y) };
}

/** The zoom (percent of real pixels) that fits a w x h screen into a cw x ch area. */
export function fitZoom(w, h, cw, ch) {
  return w > 0 && h > 0 && cw > 0 && ch > 0 ? Math.min(cw / w, ch / h) * 100 : 100;
}

/**
 * The box pixel under a client point, for a canvas drawn at `rect` (client pixels) showing a w x h screen.
 * noVNC does the same when it gets a mouse event; this is here so the tests can check what lands where.
 */
export function clientToBox(p, rect, w, h) {
  const x = clamp(p.x - rect.left, 0, rect.width - 1);
  const y = clamp(p.y - rect.top, 0, rect.height - 1);
  return { x: Math.floor((x * w) / rect.width), y: Math.floor((y * h) / rect.height) };
}

/**
 * The wheel delta to send for a finger that moved (dx, dy) client pixels over a picture drawn at `scale`
 * (client px per box px). The page follows the finger: moving it up scrolls down.
 */
export function wheelDelta(dx, dy, scale) {
  const k = NOVNC_WHEEL_STEP / REMOTE_PX_PER_NOTCH / (scale > 0 ? scale : 1);
  return { dx: -dx * k, dy: -dy * k };
}

/**
 * Points between `a` and `b`, at most `step` client pixels apart (b included, a not), so a drag reaches the
 * box as a steady motion: slider checks and drag-and-drop lists follow the pointer, not jumps.
 */
export function steps(a, b, step = 4) {
  const n = Math.max(1, Math.ceil(Math.hypot(b.x - a.x, b.y - a.y) / step));
  return Array.from({ length: n }, (_, i) => ({ x: a.x + ((b.x - a.x) * (i + 1)) / n, y: a.y + ((b.y - a.y) * (i + 1)) / n }));
}

/**
 * The view that zooms by `k` around client point `p`: where the canvas's top-left corner `c` (client px)
 * must go so the point under the finger stays under it.
 */
export function zoomAround(c, p, k) {
  return { x: p.x - (p.x - c.x) * k, y: p.y - (p.y - c.y) * k };
}

/** The X keysym for one character: Latin-1 maps to itself, the rest to the Unicode keysym range. */
export function charKeysym(ch) {
  const cp = ch.codePointAt(0);
  if (ch === "\n" || ch === "\r") return 0xff0d; // Return
  if (ch === "\t") return 0xff09; // Tab
  if ((cp >= 0x20 && cp <= 0x7e) || (cp >= 0xa0 && cp <= 0xff)) return cp;
  return 0x01000000 | cp;
}

/**
 * What changed in a text field, as keystrokes: how many characters were erased at the end of the common
 * part, then what was typed. Mobile keyboards rewrite words while composing, so the viewer compares
 * values instead of trusting key events (Android sends keyCode 229 for everything).
 */
export function textDiff(before, after) {
  const a = Array.from(before);
  const b = Array.from(after);
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i += 1;
  return { back: a.length - i, text: b.slice(i).join("") };
}

/**
 * Whether a cursor image (RGBA, w x h) is a text cursor, the I-beam a box shows over a text field: what is
 * drawn is narrow and tall. An arrow or a hand is about as wide as it is tall.
 */
export function isTextCursor(rgba, w, h) {
  let [x0, y0, x1, y1] = [w, h, -1, -1];
  for (let y = 0; y < h; y += 1) {
    for (let x = 0; x < w; x += 1) {
      if (rgba[(y * w + x) * 4 + 3] > 64) {
        x0 = Math.min(x0, x);
        x1 = Math.max(x1, x);
        y0 = Math.min(y0, y);
        y1 = Math.max(y1, y);
      }
    }
  }
  const bw = x1 - x0 + 1;
  const bh = y1 - y0 + 1;
  return x1 >= 0 && bh >= 12 && bw <= 11 && bh >= bw * 1.8;
}

/**
 * Turns touch points into gestures. Feed it start/move/end/cancel with the touch id, client x, y and the
 * time (move without a time never waits for a quick tap); it calls `on.<name>(...)`: pressStart(p), pressCancel(), tap(p), longPress(p), dragStart(p),
 * dragMove(p, start), dragEnd(p), longMove(p), longEnd(p), pinchStart(m, d), pinchMove(m, d), pinchEnd(), twoTap(),
 * doubleTwoTap().
 * `timers` is { set(fn, ms) -> id, clear(id) }, so tests can run the clock by hand.
 */
export class Gestures {
  constructor(on, timers = { set: (fn, ms) => setTimeout(fn, ms), clear: (id) => clearTimeout(id) }) {
    this.on = on;
    this.timers = timers;
    this.touches = new Map(); // id -> {x0, y0, x, y}
    this.ignored = new Set();
    this.state = "idle"; // idle | press | drag | long | two | pinch | done
    this.timer = null;
    this.lastTwoTap = -Infinity;
  }

  emit(name, ...args) {
    const fn = this.on[name];
    if (fn) fn(...args);
  }

  pair() {
    const [a, b] = [...this.touches.values()];
    return { m: mid(a, b), d: dist(a, b) };
  }

  stopTimer() {
    if (this.timer !== null) this.timers.clear(this.timer);
    this.timer = null;
  }

  start(id, x, y, t) {
    if (this.state === "idle") {
      this.touches.set(id, { x0: x, y0: y, x, y });
      this.state = "press";
      this.pressAt = t;
      this.emit("pressStart", { x, y });
      this.timer = this.timers.set(() => {
        this.timer = null;
        const p = this.touches.get(id);
        if (this.state !== "press" || !p || Math.hypot(p.x - p.x0, p.y - p.y0) > MOVE_PX) return;
        this.state = "long";
        this.emit("longPress", { x, y });
      }, LONG_MS);
      return;
    }
    if (this.state === "press" && this.touches.size === 1) {
      this.stopTimer();
      this.emit("pressCancel");
      this.touches.set(id, { x0: x, y0: y, x, y });
      for (const p of this.touches.values()) Object.assign(p, { x0: p.x, y0: p.y });
      this.state = "two";
      this.twoAt = t;
      const { m, d } = this.pair();
      this.m0 = m;
      this.d0 = d;
      return;
    }
    this.ignored.add(id); // a third finger, or a finger once a drag or a long press has begun
  }

  move(id, x, y, t) {
    const p = this.touches.get(id);
    if (!p) return;
    p.x = x;
    p.y = y;
    const far = Math.hypot(x - p.x0, y - p.y0);
    const moved = far > MOVE_PX;
    // Early in a press a little wander is a tap in the making, not a scroll (or a drag that selects text).
    const settling = this.state === "press" && t !== undefined && t - this.pressAt < TAP_MS && far <= TAP_SLOP_PX;
    if (this.state === "press" && moved && !settling) {
      this.stopTimer();
      this.emit("pressCancel");
      this.state = "drag";
      this.emit("dragStart", { x: p.x0, y: p.y0 });
      this.emit("dragMove", { x, y }, { x: p.x0, y: p.y0 });
    } else if (this.state === "drag") {
      this.emit("dragMove", { x, y }, { x: p.x0, y: p.y0 });
    } else if (this.state === "two" && moved) {
      this.state = "pinch";
      this.emit("pinchStart", this.m0, this.d0);
      const { m, d } = this.pair();
      this.emit("pinchMove", m, d);
    } else if (this.state === "pinch") {
      const { m, d } = this.pair();
      this.emit("pinchMove", m, d);
    } else if (this.state === "long") {
      this.emit("longMove", { x, y }); // a finger held, then moved: press-hold-move (drag mode uses it)
    }
  }

  end(id, x, y, t, cancelled = false) {
    if (this.ignored.delete(id)) return this.maybeIdle();
    const p = this.touches.get(id);
    if (!p) return;
    if (x !== undefined) Object.assign(p, { x, y });
    if (this.state === "press") {
      this.stopTimer();
      this.emit("pressCancel");
      // A wander past MOVE_PX is a tap only when the finger lifted quickly (see move).
      const still = Math.hypot(p.x - p.x0, p.y - p.y0) <= MOVE_PX || t === undefined || t - this.pressAt < TAP_MS;
      if (!cancelled && still) this.emit("tap", { x: p.x0, y: p.y0 });
      this.state = "done";
    } else if (this.state === "drag") {
      this.emit("dragEnd", { x: p.x, y: p.y });
      this.state = "done";
    } else if (this.state === "long") {
      this.emit("longEnd", { x: p.x, y: p.y });
      this.state = "done";
    } else if (this.state === "two") {
      if (!cancelled && t - this.twoAt <= TWO_TAP_MS) {
        this.emit("twoTap");
        if (t - this.lastTwoTap <= DOUBLE_MS) {
          this.lastTwoTap = -Infinity;
          this.emit("doubleTwoTap");
        } else {
          this.lastTwoTap = t;
        }
      }
      this.state = "done";
    } else if (this.state === "pinch") {
      this.emit("pinchEnd");
      this.state = "done";
    }
    this.touches.delete(id);
    this.maybeIdle();
  }

  maybeIdle() {
    if (this.touches.size === 0 && this.ignored.size === 0) {
      this.stopTimer();
      this.state = "idle";
    }
  }
}
