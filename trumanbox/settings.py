"""The settings file: ``<data>/settings.json``, what the person customizes, like an editor's settings.json.

Every key is declared once in ``SPEC`` below (type, default, limits, environment variable, whether a box may
override it, whether agents may read it). The JSON Schema (``docs/settings.schema.json``), the panel's form,
``trumanbox settings`` and ``docs/settings.md`` all come from that table, so a new setting is one entry.

Where a value comes from, first match wins::

    environment (TRUMANBOX_*)  >  settings.json "boxes": {"<box>": {...}}  >  settings.json  >  default

``config.toml`` (written by the panel and by agents' ``box_update``) sits under settings.json: a key set in
settings.json wins over the same key there. Keys marked ``box_field`` are the box's own settings
(``pace``, ``autonomy``, ``show_pointer``, ``idle_sleep_minutes``): at the top level they are the default for
new boxes (``idle_sleep_minutes``: for every box without its own), and under ``boxes.<name>`` they pin that
box's value, which the panel and agents then cannot change (``config.Pinned``).

The file is read again when it changes (its size and modification time are checked on each read, which is
one ``stat``). Nothing here raises on a bad file: an unknown key is a warning, a bad value falls back to the
next source, a file that is not JSON counts as empty, and each is logged once per version of the file.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config

log = logging.getLogger("trumanbox.settings")

SCHEMA_URL = "https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/docs/settings.schema.json"
_UNSET = object()


@dataclass(frozen=True)
class Setting:
    key: str                      # dotted: "activity.max_mb" is {"activity": {"max_mb": ...}} in the file
    type: str                     # "bool" | "int" | "number" | "enum" | "string" | "list"
    default: Any
    description: str
    choices: tuple = ()           # enum values
    minimum: float | None = None
    maximum: float | None = None
    pattern: str | None = None    # strings, and each item of a list
    nullable: bool = False        # null is a value of its own ("not set here")
    env: str | None = None        # the environment variable that overrides it
    per_box: bool = False         # may be set under "boxes": {"<box>": {...}}
    box_field: bool = False       # a field of config.Box: top level is the default for new boxes, per box pins it
    agent: bool = False           # agents read its effective value (box_info "settings")
    security: bool = False        # never shown to agents; only the person changes it
    applies: str = "now"          # "now" (next call or poll), "new_boxes", "restart" (next start of the box)
    form: bool = True             # shown in the panel's form (every key is in the raw editor)
    example: Any = _UNSET


SPEC: tuple[Setting, ...] = (
    Setting("pace", "enum", "natural", "How fast agents drive the browser of a new box: natural leaves short, "
            "person-like pauses; fast leaves none. Per box it pins the box's pace (agents can no longer switch it).",
            choices=config.PACES, env="TRUMANBOX_PACE", per_box=True, box_field=True, agent=True,
            applies="new_boxes", example="fast"),
    Setting("autonomy", "enum", "ask", "Autonomy of a new box: ask (agents confirm before sending, paying, "
            "publishing or deleting) or full. Per box it pins the box's autonomy.",
            choices=config.AUTONOMY, per_box=True, box_field=True, agent=True, applies="new_boxes", example="full"),
    Setting("show_pointer", "bool", True, "Glide the screen's pointer to what agents click, for whoever watches. "
            "Top level: the default of new boxes. TRUMANBOX_SHOW_POINTER=0 turns it off everywhere.",
            env="TRUMANBOX_SHOW_POINTER", per_box=True, box_field=True, agent=True, applies="new_boxes"),
    Setting("image_quality", "enum", "normal", "Screenshots agents get from a new box: low (1024 px JPEG), normal "
            "(1280 px JPEG) or high (full size). An agent can still ask for another quality per call. Per box it pins "
            "the box's setting.", choices=config.QUALITIES, per_box=True, box_field=True, agent=True,
            applies="new_boxes", example="low"),
    Setting("idle_sleep_minutes", "int", 30, "Minutes without use after which a box stops its browser to free "
            "memory (logins are kept). 0 never sleeps.", minimum=0, maximum=config.MAX_IDLE_SLEEP_MINUTES,
            env="TRUMANBOX_IDLE_SLEEP_MINUTES", per_box=True, box_field=True, agent=True, example=120),
    Setting("screen", "string", "1600x1000", "Size of a box's screen, WIDTHxHEIGHT in pixels (the browser "
            "window fills it). Takes effect when the box starts again.", pattern=r"^\d{3,5}x\d{3,5}$",
            env="TRUMANBOX_SCREEN", per_box=True, agent=True, applies="restart", example="1920x1080"),
    Setting("memory_pressure_percent", "int", 80, "Above this share of the container's memory, idle boxes go to "
            "sleep early. 0 turns it off.", minimum=0, maximum=100, env="TRUMANBOX_MEMORY_PRESSURE_PERCENT"),
    Setting("locale", "enum", "auto", "Language of the panel when the browser has no saved choice: auto follows "
            "the browser.", choices=("auto", "en", "es"), env="TRUMANBOX_LOCALE", example="es"),
    Setting("share_link", "enum", "always", "When an agent starts working in a box, it gives you the link to watch: "
            "always (the viewer link, or the wall link when it uses several boxes), when_needed (only when it needs "
            "you: a sign-in, a code, a decision) or never (only if you ask). What you tell the agent in the chat wins.",
            choices=("always", "when_needed", "never"), env="TRUMANBOX_SHARE_LINK", agent=True, example="when_needed"),
    Setting("update_check", "bool", True, "Let the panel ask GitHub, from your browser and at most once a day, "
            "whether a newer TrumanBox exists. The server itself never calls out.", env="TRUMANBOX_UPDATE_CHECK"),
    Setting("allow_run_code", "bool", False, "Offer agents browser_run_code_unsafe, which runs code outside the "
            "page with the browser's full powers (it can reach saved passwords). Leave off unless you know why.",
            env="TRUMANBOX_ALLOW_RUN_CODE", security=True),
    Setting("agent_allow_pages", "list", [], "Browser pages agents may open besides the built-in list (new tab, "
            "history, downloads, version), e.g. chrome://gpu. Pages with saved credentials stay closed to agents.",
            pattern=r"^[a-z][a-z0-9+.-]*:[^\s]*$", env="TRUMANBOX_AGENT_ALLOW_PAGES", security=True,
            example=["chrome://gpu"]),
    Setting("alerts.enabled", "bool", True, "Record sensitive actions (an agent filled a box secret, or sent the "
            "form right after) and show them in the viewer and the panel.", env="TRUMANBOX_ALERTS", per_box=True,
            security=True),
    Setting("vault.auto_lock_minutes", "int", None, "With a vault passphrase: lock the box secrets after this many "
            "minutes without use (0 never). null keeps what was chosen when unlocking.", minimum=0,
            maximum=7 * 24 * 60, nullable=True, env="TRUMANBOX_VAULT_AUTO_LOCK_MINUTES", security=True, example=60),
    Setting("activity.enabled", "bool", True, "Keep the activity log: one line per agent tool call (time, box, "
            "agent, tool, site origin, result, duration). Never what was typed, read or seen.",
            env="TRUMANBOX_ACTIVITY", per_box=True, agent=True),
    Setting("activity.max_mb", "number", 15, "Most space the activity log takes, in MB: the oldest lines go first.",
            minimum=1, maximum=1024, env="TRUMANBOX_ACTIVITY_MAX_MB"),
    Setting("activity.max_days", "int", 7, "Days an activity line is kept.", minimum=1, maximum=365,
            env="TRUMANBOX_ACTIVITY_MAX_DAYS"),
)

BY_KEY: dict[str, Setting] = {s.key: s for s in SPEC}
TOP_LEVEL_EXTRA = ("$schema", "boxes")


def register(setting: Setting) -> None:
    """Add a setting (for modules that own one). Its key must be new."""
    global SPEC
    if setting.key in BY_KEY:
        raise ValueError(f"setting {setting.key} is declared twice")
    SPEC = (*SPEC, setting)
    BY_KEY[setting.key] = setting
    _cache.clear()


def path() -> Path:
    return config.data_dir() / "settings.json"


# ---------------------------------------------------------------------- values

class Invalid(ValueError):
    pass


def _env_value(s: Setting, raw: str) -> Any:
    raw = raw.strip()
    if s.type == "bool":
        low = raw.lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
        raise Invalid(f"{s.env} is 1 or 0")
    if s.type == "list":
        return [x.strip() for x in raw.split(",") if x.strip()]
    if s.type in ("int", "number"):
        try:
            return int(raw) if s.type == "int" else float(raw)
        except ValueError:
            raise Invalid(f"{s.env} is a number") from None
    return raw.lower() if s.type == "enum" else raw


def check(s: Setting, value: Any) -> Any:
    """The value, cleaned, or ``Invalid`` saying what is wrong."""
    if value is None:
        if s.nullable:
            return None
        raise Invalid(f"{s.key} cannot be null")
    if s.type == "bool":
        if not isinstance(value, bool):
            raise Invalid(f"{s.key} is true or false")
        return value
    if s.type in ("int", "number"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise Invalid(f"{s.key} is a number")
        if s.type == "int":
            if isinstance(value, float) and not value.is_integer():
                raise Invalid(f"{s.key} is a whole number")
            value = int(value)
        if (s.minimum is not None and value < s.minimum) or (s.maximum is not None and value > s.maximum):
            raise Invalid(f"{s.key} is from {_num(s.minimum)} to {_num(s.maximum)}")
        return value
    if s.type == "enum":
        if value not in s.choices:
            raise Invalid(f"{s.key} is one of: {', '.join(map(str, s.choices))}")
        return value
    if s.type == "string":
        if not isinstance(value, str):
            raise Invalid(f"{s.key} is a text")
        if s.pattern and not re.fullmatch(s.pattern, value):
            raise Invalid(f"{s.key} does not have the expected shape" + (f" (e.g. {s.example})" if s.example is not _UNSET else ""))
        return value
    if s.type == "list":
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise Invalid(f"{s.key} is a list of texts")
        if s.pattern:
            bad = [x for x in value if not re.fullmatch(s.pattern, x)]
            if bad:
                raise Invalid(f"{s.key}: {bad[0]!r} does not have the expected shape")
        return list(value)
    raise Invalid(f"{s.key}: unknown type {s.type}")


def _num(x: float | None) -> str:
    return "" if x is None else str(int(x)) if float(x).is_integer() else str(x)


def parse_value(s: Setting, text: str) -> Any:
    """A value typed on a command line: JSON when it parses (``true``, ``15``, ``["a"]``, ``null``), else text;
    a list also takes ``a,b``."""
    try:
        value = json.loads(text)
    except ValueError:
        value = text
    if s.type == "list" and isinstance(value, str):
        value = [x.strip() for x in value.split(",") if x.strip()]
    if s.type in ("string", "enum") and not isinstance(value, str) and value is not None:
        value = text
    return check(s, value)


# ---------------------------------------------------------------------- the file

def _flatten(obj: dict, prefix: str = "") -> dict[str, Any]:
    """``{"activity": {"max_mb": 5}}`` -> ``{"activity.max_mb": 5}``; an object that is itself a setting's
    value (none today) would stay whole. Keys under ``boxes`` are not touched here."""
    out: dict[str, Any] = {}
    for k, v in obj.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and key not in BY_KEY:
            out.update(_flatten(v, key + "."))
        else:
            out[key] = v
    return out


@dataclass
class Loaded:
    """One version of the file, checked: the values that hold, and what was wrong."""
    exists: bool = False
    text: str = ""
    raw: dict = field(default_factory=dict)              # the parsed file as it is
    values: dict[str, Any] = field(default_factory=dict)  # valid top-level values, by dotted key
    boxes: dict[str, dict[str, Any]] = field(default_factory=dict)  # valid per-box values
    problems: list[dict] = field(default_factory=list)   # {"level": "error"|"warning", "key", "message"}


def check_document(text: str) -> Loaded:
    """Parse and check the text of a settings file. Never raises."""
    out = Loaded(exists=True, text=text)
    if not text.strip():
        return out
    try:
        raw = json.loads(text)
    except ValueError as e:
        out.problems.append({"level": "error", "key": "", "message": f"not valid JSON: {e}"})
        return out
    if not isinstance(raw, dict):
        out.problems.append({"level": "error", "key": "", "message": "the file must hold one JSON object"})
        return out
    out.raw = raw
    for key, value in _flatten({k: v for k, v in raw.items() if k not in TOP_LEVEL_EXTRA}).items():
        s = BY_KEY.get(key)
        if s is None:
            out.problems.append({"level": "warning", "key": key, "message": f"unknown setting {key}: ignored"})
            continue
        try:
            out.values[key] = check(s, value)
        except Invalid as e:
            out.problems.append({"level": "error", "key": key, "message": f"{e}; using the default"})
    boxes = raw.get("boxes", {})
    if not isinstance(boxes, dict):
        out.problems.append({"level": "error", "key": "boxes", "message": "boxes is an object: {\"<box>\": {...}}"})
        boxes = {}
    for name, per in boxes.items():
        if not config.NAME_RE.match(str(name)) or not isinstance(per, dict):
            out.problems.append({"level": "error", "key": f"boxes.{name}",
                                 "message": f"boxes.{name}: a box name with an object of settings"})
            continue
        got: dict[str, Any] = {}
        for key, value in _flatten(per).items():
            s = BY_KEY.get(key)
            where = f"boxes.{name}.{key}"
            if s is None or not s.per_box:
                out.problems.append({"level": "warning", "key": where, "message":
                                     f"{key} cannot be set per box: ignored" if s else f"unknown setting {key}: ignored"})
                continue
            try:
                got[key] = check(s, value)
            except Invalid as e:
                out.problems.append({"level": "error", "key": where, "message": f"{where}: {e}; ignored"})
        out.boxes[str(name)] = got
    return out


_cache: dict[str, Any] = {}
_lock = threading.Lock()


def load() -> Loaded:
    """The file as it is now (cached while its size and modification time stay the same)."""
    p = path()
    try:
        st = p.stat()
        stamp = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = (str(p), None, None)
    with _lock:
        if _cache.get("stamp") == stamp:
            return _cache["loaded"]
    if stamp[1] is None:
        loaded = Loaded()
    else:
        try:
            loaded = check_document(p.read_text())
        except OSError as e:
            loaded = Loaded(problems=[{"level": "error", "key": "", "message": f"cannot read {p}: {e}"}])
        for problem in loaded.problems:
            (log.error if problem["level"] == "error" else log.warning)("settings.json: %s", problem["message"])
    with _lock:
        _cache.update(stamp=stamp, loaded=loaded)
    return loaded


def env_value(key: str) -> Any:
    """The environment's value of a setting, or ``_UNSET``. A bad one is logged and ignored."""
    s = BY_KEY[key]
    if not s.env or not os.environ.get(s.env, "").strip():
        return _UNSET
    try:
        return check(s, _env_value(s, os.environ[s.env]))
    except Invalid as e:
        log.warning("ignoring %s=%r: %s", s.env, os.environ[s.env], e)
        return _UNSET


def resolve(key: str, box: str | None = None) -> tuple[Any, str]:
    """``(value, source)``: source is ``env``, ``box`` (settings.json, boxes.<box>), ``file`` or ``default``."""
    s = BY_KEY[key]
    value = env_value(key)
    if value is not _UNSET:
        return value, "env"
    loaded = load()
    if box is not None and s.per_box and key in loaded.boxes.get(box, {}):
        return loaded.boxes[box][key], "box"
    if key in loaded.values:
        return loaded.values[key], "file"
    return (list(s.default) if isinstance(s.default, list) else s.default), "default"


def get(key: str, box: str | None = None) -> Any:
    """The effective value of a setting, for one box when ``box`` is given."""
    return resolve(key, box)[0]


def pinned(box: str) -> dict[str, Any]:
    """The box fields that settings.json pins for this box: ``{"pace": "fast"}``."""
    return {k: v for k, v in load().boxes.get(box, {}).items() if BY_KEY[k].box_field}


def file_value(key: str) -> Any:
    """The top-level value written in settings.json, or ``_UNSET``."""
    return load().values.get(key, _UNSET)


def effective(box: str | None = None, *, agent: bool = False) -> dict[str, dict]:
    """Every setting's ``{"value", "source"}``; with ``agent`` only those agents may read (never security)."""
    cfg = config.load()
    the_box = cfg.boxes.get(box) if box is not None else None
    out = {}
    for s in SPEC:
        if agent and (not s.agent or s.security):
            continue
        value, source = resolve(s.key, box)
        # Values the panel or an agent keep in config.toml sit between settings.json and the default.
        if s.box_field and the_box is not None and source in ("file", "default"):
            own = getattr(the_box, s.key)
            if s.key == "idle_sleep_minutes":
                own = cfg.idle_sleep(the_box)
                source = "config" if the_box.idle_sleep_minutes is not None else (
                    source if own == value else "config")
            else:
                source = "config"  # the box's own value (a new box took the top level as its default)
            value = own
        elif s.key in config.FILE_KEYS and source == "default" and getattr(cfg, s.key) != value:
            value, source = getattr(cfg, s.key), "config"
        out[s.key] = {"value": value, "source": source}
    return out


def for_agent(box: str) -> dict[str, Any]:
    """What ``box_info`` shows: the values agents may read, for this box."""
    return {k: v["value"] for k, v in effective(box, agent=True).items()}


# ---------------------------------------------------------------------- writing

def _set_in(doc: dict, dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    for part in parts[:-1]:
        nxt = doc.get(part)
        if not isinstance(nxt, dict):
            nxt = doc[part] = {}
        doc = nxt
    doc[parts[-1]] = value


def _del_in(doc: dict, dotted: str) -> bool:
    parts = dotted.split(".")
    trail = [doc]
    for part in parts[:-1]:
        nxt = trail[-1].get(part)
        if not isinstance(nxt, dict):
            return False
        trail.append(nxt)
    if parts[-1] not in trail[-1]:
        return False
    del trail[-1][parts[-1]]
    for parent, part in zip(reversed(trail[:-1]), reversed(parts[:-1])):  # drop objects left empty
        if parent[part] == {}:
            del parent[part]
    return True


def _document() -> dict:
    loaded = load()
    if loaded.exists and loaded.text.strip() and not loaded.raw and any(p["level"] == "error" and not p["key"]
                                                                        for p in loaded.problems):
        raise Invalid(f"{path()} is not valid JSON: fix it (trumanbox settings validate) before changing a key")
    return json.loads(json.dumps(loaded.raw)) if loaded.raw else {}


def write_text(text: str) -> Loaded:
    """Replace the whole file. Refused (``Invalid``, nothing written) when it has errors; warnings are fine."""
    checked = check_document(text)
    errors = [p for p in checked.problems if p["level"] == "error"]
    if errors:
        raise Invalid("; ".join(p["message"] for p in errors))
    _write(text if text.endswith("\n") else text + "\n")
    return load()


def _write(text: str) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text)
    os.chmod(tmp, 0o644)
    tmp.replace(p)


def dump(doc: dict) -> str:
    if "$schema" not in doc:
        doc = {"$schema": SCHEMA_URL, **doc}
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def set_value(key: str, value: Any, box: str | None = None) -> Any:
    """Write one key (validated) at the top level or under ``boxes.<box>``. Returns the cleaned value."""
    s = BY_KEY.get(key)
    if s is None:
        raise Invalid(f"unknown setting {key} (trumanbox settings show lists them)")
    if box is not None:
        if not s.per_box:
            raise Invalid(f"{key} cannot be set per box")
        if not config.NAME_RE.match(box):
            raise Invalid(f"{box!r} is not a box name")
    value = check(s, value)
    doc = _document()
    if box is None:
        _set_in(doc, key, value)
    else:
        boxes = doc.get("boxes") if isinstance(doc.get("boxes"), dict) else {}
        per = boxes.get(box) if isinstance(boxes.get(box), dict) else {}
        _set_in(per, key, value)
        boxes[box] = per
        doc["boxes"] = boxes
    _write(dump(doc))
    return value


def unset_value(key: str, box: str | None = None) -> bool:
    """Remove a key from the file (it goes back to the next source). True when it was there."""
    if key not in BY_KEY:
        raise Invalid(f"unknown setting {key}")
    doc = _document()
    where = f"boxes.{box}.{key}" if box is not None else key
    if box is not None and isinstance(doc.get("boxes"), dict) and isinstance(doc["boxes"].get(box), dict):
        gone = _del_in(doc["boxes"][box], key)
        if not doc["boxes"][box]:
            del doc["boxes"][box]
        if not doc["boxes"]:
            del doc["boxes"]
    elif box is None:
        gone = _del_in(doc, key)
    else:
        gone = False
    if gone:
        _write(dump(doc))
    log.debug("unset %s: %s", where, gone)
    return gone


def ensure_file() -> None:
    """Write a starter file (only ``$schema``) when there is none, so there is something to open and edit."""
    p = path()
    if p.exists():
        return
    try:
        _write(dump({}))
    except OSError as e:
        log.warning("could not create %s: %s", p, e)


# ---------------------------------------------------------------------- schema and spec

def _schema_of(s: Setting) -> dict:
    base: dict[str, Any] = {"bool": {"type": "boolean"}, "int": {"type": "integer"}, "number": {"type": "number"},
                            "enum": {"type": "string", "enum": list(s.choices)}, "string": {"type": "string"},
                            "list": {"type": "array", "items": {"type": "string"}}}[s.type]
    base = json.loads(json.dumps(base))
    if s.minimum is not None:
        base["minimum"] = s.minimum
    if s.maximum is not None:
        base["maximum"] = s.maximum
    if s.pattern:
        (base["items"] if s.type == "list" else base)["pattern"] = s.pattern
    if s.nullable:
        base["type"] = [base["type"], "null"]
    out = {"description": s.description + _env_note(s), **base}
    out["default"] = s.default
    if s.example is not _UNSET:
        out["examples"] = [s.example]
    return out


def _env_note(s: Setting) -> str:
    return f" Environment: {s.env}." if s.env else ""


def _nest(settings: list[Setting]) -> dict:
    props: dict[str, Any] = {}
    for s in settings:
        parts = s.key.split(".")
        node = props
        for part in parts[:-1]:
            node = node.setdefault(part, {"type": "object", "additionalProperties": False, "properties": {}})["properties"]
        node[parts[-1]] = _schema_of(s)
    return props


def json_schema() -> dict:
    """The JSON Schema of settings.json (docs/settings.schema.json is this, written out)."""
    props = _nest(list(SPEC))
    per_box = _nest([s for s in SPEC if s.per_box])
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMA_URL,
        "title": "TrumanBox settings",
        "description": "settings.json in TrumanBox's data directory (/data in the container). Environment "
                       "variables win over this file; see docs/settings.md.",
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "$schema": {"type": "string"},
            **props,
            "boxes": {"type": "object", "description": "Settings of one box, by its name. They win over the "
                                                       "top level for that box.",
                      "propertyNames": {"pattern": config.NAME_RE.pattern},
                      "additionalProperties": {"type": "object", "additionalProperties": False,
                                               "properties": per_box}},
        },
    }


def spec_doc() -> list[dict]:
    """The table, as the panel and ``trumanbox settings show --json`` get it."""
    return [{"key": s.key, "type": s.type, "default": s.default, "description": s.description,
             "choices": list(s.choices), "minimum": s.minimum, "maximum": s.maximum, "pattern": s.pattern,
             "nullable": s.nullable, "env": s.env, "per_box": s.per_box, "box_field": s.box_field,
             "agent": s.agent and not s.security, "security": s.security, "applies": s.applies, "form": s.form}
            for s in SPEC]
