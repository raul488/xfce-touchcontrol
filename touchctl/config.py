"""Config: JSON on disk, validated field by field; bad input never raises."""
import json
import logging
import os
from dataclasses import dataclass, field, fields, asdict
from typing import List

CONFIG_PATH = os.path.join(
    os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
    "touch-control", "config.json")

KINDS = {"swipe_left", "swipe_right", "swipe_up", "swipe_down",
         "pinch_in", "pinch_out", "tap", "longpress"}
ACTION_TYPES = {"builtin", "key", "command"}
# finger counts that can actually fire: 1-finger taps are plain clicks, 1-2 finger drags are
# scroll/mouse-drag, pinch is always 2 fingers
_FINGERS = {"swipe": (3, 5), "pinch": (2, 2), "tap": (2, 5), "longpress": (1, 5)}
BUILTINS = {"workspace_next", "workspace_prev", "zoom_in", "zoom_out",
            "right_click", "osk_toggle"}


@dataclass
class Gesture:
    kind: str
    fingers: int
    action_type: str
    action: str


def _default_gestures() -> List[Gesture]:
    b = lambda k, n, a: Gesture(k, n, "builtin", a)
    return [b("pinch_out", 2, "zoom_in"), b("pinch_in", 2, "zoom_out"),
            b("longpress", 1, "right_click"),
            b("swipe_left", 3, "workspace_next"), b("swipe_right", 3, "workspace_prev")]


@dataclass
class Config:
    scroll_fingers: int = 2
    natural_scroll: bool = True
    kinetic: bool = True
    longpress_ms: int = 500
    move_tolerance: int = 15
    swipe_min_px: int = 80
    pinch_step: float = 0.15
    tablet_mode: bool = False
    theme: str = "system"
    paused: bool = False
    keep_cursor: bool = True  # put the mouse cursor back where it was after a touch
    draw_mode: bool = False   # one finger draws (drag) instead of scrolling
    gestures: List[Gesture] = field(default_factory=_default_gestures)


# per-field validators: value -> bool
_VALID = {
    "scroll_fingers": lambda v: v in (1, 2) and not isinstance(v, bool),
    "natural_scroll": lambda v: isinstance(v, bool),
    "kinetic": lambda v: isinstance(v, bool),
    "longpress_ms": lambda v: isinstance(v, int) and not isinstance(v, bool) and 100 <= v <= 3000,
    "move_tolerance": lambda v: isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 200,
    "swipe_min_px": lambda v: isinstance(v, int) and not isinstance(v, bool) and 10 <= v <= 1000,
    "pinch_step": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and 0.02 <= v <= 1,
    "tablet_mode": lambda v: isinstance(v, bool),
    "theme": lambda v: v in ("system", "light", "dark"),
    "paused": lambda v: isinstance(v, bool),
    "keep_cursor": lambda v: isinstance(v, bool),
    "draw_mode": lambda v: isinstance(v, bool),
}


def gesture_error(g: Gesture):
    """Return a human-readable problem with a gesture, or None if fine."""
    if not isinstance(g.kind, str) or g.kind not in KINDS:
        return "unknown gesture kind %r" % (g.kind,)
    if not isinstance(g.fingers, int) or isinstance(g.fingers, bool):
        return "fingers must be a number"
    lo, hi = _FINGERS[g.kind.split("_")[0]]
    if not lo <= g.fingers <= hi:
        return "%s needs %s fingers" % (g.kind, ("%d-%d" % (lo, hi)) if lo != hi else lo)
    if not isinstance(g.action_type, str) or g.action_type not in ACTION_TYPES:
        return "unknown action type %r" % (g.action_type,)
    if not isinstance(g.action, str) or not g.action.strip():
        return "action is empty"
    if g.action_type == "builtin" and g.action not in BUILTINS:
        return "unknown builtin %r" % (g.action,)
    return None


def _gestures(raw) -> List[Gesture]:
    out = []
    for item in raw if isinstance(raw, list) else []:
        try:
            g = Gesture(**item)
        except TypeError:
            logging.warning("config: malformed gesture %r dropped", item)
            continue
        err = gesture_error(g)
        if err:
            logging.warning("config: gesture %r dropped: %s", item, err)
        else:
            out.append(g)
    return out


def load(path: str = CONFIG_PATH) -> Config:
    try:
        with open(path) as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("top level is not an object")
    except FileNotFoundError:
        return Config()
    except (OSError, ValueError) as e:
        logging.warning("config: %s unreadable (%s); using defaults", path, e)
        return Config()
    cfg = Config()
    for name, ok in _VALID.items():
        if name in raw:
            if ok(raw[name]):
                setattr(cfg, name, raw[name])
            else:
                logging.warning("config: bad value for %s: %r", name, raw[name])
    if "gestures" in raw:
        cfg.gestures = _gestures(raw["gestures"])
    return cfg


def save(cfg: Config, path: str = CONFIG_PATH) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(asdict(cfg), f, indent=2)
    os.replace(tmp, path)
