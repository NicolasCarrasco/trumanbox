"""Shared configuration: where data lives and what boxes exist.

Every part of TrumanBox reads boxes through this module. See docs/ARCHITECTURE.md.
"""
from __future__ import annotations

import os
import re
import shutil
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,23}$")
DAEMON_PORT = 6900
# The name people are shown instead of "localhost": browsers resolve every *.localhost name to this
# machine with nothing to install. Agents and RDP clients keep plain "localhost" (not every command-line
# tool resolves *.localhost).
FRIENDLY_HOST = "trumanbox.localhost"
VNC_BASE = 5900
CDP_BASE = 9200
RDP_BASE = 3389
AUTONOMY = ("ask", "full")
PACES = ("natural", "fast")  # how fast a box's browser is driven: trumanbox/mcp/pace.py
QUALITIES = ("low", "normal", "high")  # size of the screenshots agents get: trumanbox/mcp/lean.py
MAX_IDLE_SLEEP_MINUTES = 7 * 24 * 60

# The shape of everything under the data directory has a number, written as ``schema`` in config.toml.
# A change that an older TrumanBox could not read adds 1 here and a step below: a function that takes the
# parsed config.toml of the schema before it (and may rewrite other files of the data directory) and
# returns it in the new shape. The daemon runs the missing steps when it starts (``migrate``).
SCHEMA = 1
MIGRATIONS = {
    1: lambda raw: raw,  # files written before the number existed already have this shape
}


class NewerData(Exception):
    """The data directory was written by a newer TrumanBox than this one."""


def data_dir() -> Path:
    return Path(os.environ.get("TRUMANBOX_DATA", "/data"))


@dataclass(frozen=True)
class Box:
    name: str
    index: int
    purpose: str = ""
    autonomy: str = "ask"  # "ask": confirm with the person before sending, paying, publishing, deleting; "full"
    idle_sleep_minutes: int | None = None  # None: the installation's default; 0: this box never sleeps
    show_pointer: bool = True  # glide the screen's pointer to what the agent's page tools act on
    pace: str = "natural"  # "natural": short pauses before page loads, clicks and typing; "fast": none
    image_quality: str = "normal"  # screenshots for agents: "low" 1024 px, "normal" 1280 px JPEG, "high" as is

    @property
    def display(self) -> str:
        return f":{self.index}"

    @property
    def vnc_port(self) -> int:
        return VNC_BASE + self.index

    @property
    def cdp_port(self) -> int:
        return CDP_BASE + self.index

    @property
    def rdp_port(self) -> int:
        return RDP_BASE + self.index

    @property
    def user(self) -> str:
        return f"box-{self.name}"

    @property
    def dir(self) -> Path:
        return data_dir() / "boxes" / self.name

    @property
    def profile_dir(self) -> Path:
        return self.dir / "profile"

    @property
    def downloads_dir(self) -> Path:
        return self.dir / "downloads"

    @property
    def output_dir(self) -> Path:
        return self.dir / "output"

    @property
    def state_dir(self) -> Path:
        return self.dir / "state"


@dataclass
class Config:
    boxes: dict[str, Box] = field(default_factory=dict)
    screen: str = "1600x1000"
    browser: str = "chromium"  # "chromium" or "chrome", or an absolute path
    bind: str = "127.0.0.1"
    public_scheme: str = "http"  # "https" when a TLS proxy stands in front of the daemon
    public_host: str = "localhost"  # host shown in links and commands
    public_port: int = DAEMON_PORT  # host port the daemon is published on
    public_rdp_base: int = RDP_BASE  # host port of box index 0 (box N is base + N)
    focus_minutes: int = 10
    session_idle_minutes: int = 20  # an MCP session with windows ends after this long without a call
    idle_sleep_minutes: int = 30  # a box nobody uses for this long stops its browser; 0 disables
    memory_pressure_percent: int = 80  # above this share of the container's memory, idle boxes sleep; 0 disables

    @property
    def public_url(self) -> str:
        """Address of the panel as people and agents reach it; the default port of the scheme is left out."""
        default = {"http": 80, "https": 443}.get(self.public_scheme)
        port = "" if self.public_port == default else f":{self.public_port}"
        return f"{self.public_scheme}://{self.public_host}{port}"

    @property
    def people_url(self) -> str:
        """The address shown to people (the panel, viewer links): ``public_url`` with
        ``trumanbox.localhost`` in the place of ``localhost``. A host that was configured stays as it is."""
        if self.public_host.lower() != "localhost":
            return self.public_url
        return self.public_url.replace("://localhost", f"://{FRIENDLY_HOST}", 1)

    def idle_sleep(self, box: Box) -> int:
        """Minutes without use after which this box sleeps (0: never)."""
        return self.idle_sleep_minutes if box.idle_sleep_minutes is None else box.idle_sleep_minutes

    def next_index(self) -> int:
        used = {s.index for s in self.boxes.values()}
        i = 1
        while i in used:
            i += 1
        return i


def path() -> Path:
    return data_dir() / "config.toml"


def migrate() -> tuple[int, int] | None:
    """Bring the data directory up to this version's schema. Called once, when the daemon starts.

    Returns ``(old, new)`` when something was migrated (the file as it was stays next to it, as
    ``config.toml.bak-<old>``), None when there was nothing to do. Raises ``NewerData`` when the data
    comes from a newer TrumanBox: this version must not guess at it."""
    p = path()
    if not p.exists():
        return None
    raw = tomllib.loads(p.read_text())
    found = int(raw.get("schema", 0))
    if found > SCHEMA:
        raise NewerData(f"the data in {data_dir()} was written by a newer TrumanBox (schema {found}; this "
                        f"version reads up to {SCHEMA}). Run the newer version again: nothing was changed.")
    if found == SCHEMA:
        return None
    shutil.copy2(p, p.with_name(f"config.toml.bak-{found}"))
    for number in range(found + 1, SCHEMA + 1):
        raw = MIGRATIONS[number](raw)
    save(_parse(raw, environment=False))
    return found, SCHEMA


def load() -> Config:
    p = path()
    return _parse(tomllib.loads(p.read_text()) if p.exists() else {})


def _parse(raw: dict, environment: bool = True) -> Config:
    cfg = Config()
    for key in ("screen", "browser", "bind", "public_host", "public_scheme"):
        if key in raw:
            setattr(cfg, key, str(raw[key]))
    for key in ("public_port", "public_rdp_base", "focus_minutes", "session_idle_minutes", "idle_sleep_minutes",
                "memory_pressure_percent"):
        if key in raw:
            setattr(cfg, key, int(raw[key]))
    for env, key, cast in (
        ("TRUMANBOX_BIND", "bind", str),
        ("TRUMANBOX_PUBLIC_SCHEME", "public_scheme", str),
        ("TRUMANBOX_PUBLIC_HOST", "public_host", str),
        ("TRUMANBOX_PUBLIC_PORT", "public_port", int),
        ("TRUMANBOX_PUBLIC_RDP_BASE", "public_rdp_base", int),
        ("TRUMANBOX_BROWSER", "browser", str),
        ("TRUMANBOX_SCREEN", "screen", str),
        ("TRUMANBOX_IDLE_SLEEP_MINUTES", "idle_sleep_minutes", int),
        ("TRUMANBOX_MEMORY_PRESSURE_PERCENT", "memory_pressure_percent", int),
    ):
        if environment and os.environ.get(env):
            setattr(cfg, key, cast(os.environ[env]))
    cfg.public_scheme = "https" if cfg.public_scheme.strip().lower() == "https" else "http"
    for name, s in (raw.get("boxes") or {}).items():
        autonomy = str(s.get("autonomy", "ask"))
        idle = s.get("idle_sleep_minutes")
        cfg.boxes[name] = Box(name=name, index=int(s["index"]), purpose=str(s.get("purpose", "")),
                              autonomy=autonomy if autonomy in AUTONOMY else "ask",
                              idle_sleep_minutes=None if idle is None else max(0, int(idle)),
                              show_pointer=s.get("show_pointer") is not False,
                              pace=s.get("pace") if s.get("pace") in PACES else "natural",
                              image_quality=s.get("image_quality") if s.get("image_quality") in QUALITIES
                              else "normal")
    return cfg


def _q(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def save(cfg: Config) -> None:
    lines = [
        f"schema = {SCHEMA}",
        f"screen = {_q(cfg.screen)}",
        f"browser = {_q(cfg.browser)}",
        f"bind = {_q(cfg.bind)}",
        f"public_scheme = {_q(cfg.public_scheme)}",
        f"public_host = {_q(cfg.public_host)}",
        f"public_port = {cfg.public_port}",
        f"public_rdp_base = {cfg.public_rdp_base}",
        f"focus_minutes = {cfg.focus_minutes}",
        f"session_idle_minutes = {cfg.session_idle_minutes}",
        f"idle_sleep_minutes = {cfg.idle_sleep_minutes}",
        f"memory_pressure_percent = {cfg.memory_pressure_percent}",
        "",
    ]
    for box in sorted(cfg.boxes.values(), key=lambda s: s.index):
        lines += [f"[boxes.{box.name}]", f"index = {box.index}", f"purpose = {_q(box.purpose)}",
                  f"autonomy = {_q(box.autonomy)}"]
        if box.idle_sleep_minutes is not None:
            lines.append(f"idle_sleep_minutes = {box.idle_sleep_minutes}")
        if not box.show_pointer:
            lines.append("show_pointer = false")
        if box.pace != "natural":
            lines.append(f"pace = {_q(box.pace)}")
        if box.image_quality != "normal":
            lines.append(f"image_quality = {_q(box.image_quality)}")
        lines.append("")
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text("\n".join(lines))
    tmp.replace(p)


def slug(name: str) -> str:
    """The name a box is stored under: ``"My Shop"`` is ``my-shop``. It may still not be a valid name."""
    return re.sub(r"\s+", "-", name.strip()).lower()


def add_box(cfg: Config, name: str, purpose: str = "") -> Box:
    if not NAME_RE.match(name):
        raise ValueError("box names are lowercase letters, digits and dashes, starting with a letter")
    if name in cfg.boxes:
        raise ValueError(f"box {name!r} already exists")
    box = Box(name=name, index=cfg.next_index(), purpose=purpose)
    cfg.boxes[name] = box
    return box


_UNSET = object()


def update_box(cfg: Config, name: str, *, purpose=_UNSET, autonomy=_UNSET, idle_sleep_minutes=_UNSET,
               show_pointer=_UNSET, pace=_UNSET, image_quality=_UNSET) -> Box:
    """Change a box's settings in ``cfg`` (validated; the caller saves). ``idle_sleep_minutes=None``
    goes back to the installation's default."""
    box = cfg.boxes[name]
    changes: dict = {}
    if purpose is not _UNSET:
        if not isinstance(purpose, str):
            raise ValueError("purpose is a text")
        changes["purpose"] = purpose.strip()[:200]
    if autonomy is not _UNSET:
        if autonomy not in AUTONOMY:
            raise ValueError('autonomy is "ask" or "full"')
        changes["autonomy"] = autonomy
    if idle_sleep_minutes is not _UNSET:
        value = idle_sleep_minutes
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)
                                  or not 0 <= value <= MAX_IDLE_SLEEP_MINUTES):
            raise ValueError(f"idle_sleep_minutes is a whole number of minutes from 0 (never) to "
                             f"{MAX_IDLE_SLEEP_MINUTES}, or null for the default")
        changes["idle_sleep_minutes"] = value
    if show_pointer is not _UNSET:
        if not isinstance(show_pointer, bool):
            raise ValueError("show_pointer is true or false")
        changes["show_pointer"] = show_pointer
    if pace is not _UNSET:
        if pace not in PACES:
            raise ValueError('pace is "natural" or "fast"')
        changes["pace"] = pace
    if image_quality is not _UNSET:
        if image_quality not in QUALITIES:
            raise ValueError('image_quality is "low", "normal" or "high"')
        changes["image_quality"] = image_quality
    box = cfg.boxes[name] = replace(box, **changes)
    return box
