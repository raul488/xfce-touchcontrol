"""Turn recognizer events into output: pointer/keyboard via uinput, commands via subprocess."""
import logging
import shlex
import string
import subprocess
import time
from typing import List

from .config import Config
from .recognizer import Event

NOTCH_PX = 40  # finger pixels per wheel notch
UNITS_PER_PX = 120 / NOTCH_PX  # high-resolution wheel units (120 = one notch) per finger pixel
SUB = 16  # pointer sub-steps per pixel on the virtual device
CLICK_SETTLE = 0.012  # s between moving the pointer and pressing, so hover-driven widgets see it

_MODS = {"ctrl": "KEY_LEFTCTRL", "control": "KEY_LEFTCTRL", "alt": "KEY_LEFTALT",
         "shift": "KEY_LEFTSHIFT", "super": "KEY_LEFTMETA", "win": "KEY_LEFTMETA",
         "meta": "KEY_LEFTMETA"}
_KEYS = {"left": "KEY_LEFT", "right": "KEY_RIGHT", "up": "KEY_UP", "down": "KEY_DOWN",
         "return": "KEY_ENTER", "enter": "KEY_ENTER", "escape": "KEY_ESC", "esc": "KEY_ESC",
         "tab": "KEY_TAB", "space": "KEY_SPACE", "home": "KEY_HOME", "end": "KEY_END",
         "page_up": "KEY_PAGEUP", "page_down": "KEY_PAGEDOWN", "delete": "KEY_DELETE",
         "backspace": "KEY_BACKSPACE", "plus": "KEY_EQUAL", "equal": "KEY_EQUAL",
         "minus": "KEY_MINUS"}
_KEYS.update({c: "KEY_" + c.upper() for c in string.ascii_lowercase + string.digits})
_KEYS.update({"f%d" % i: "KEY_F%d" % i for i in range(1, 13)})


def parse_combo(spec: str) -> List[str]:
    """'Ctrl+Alt+Right' -> ['KEY_LEFTCTRL', 'KEY_LEFTALT', 'KEY_RIGHT']; ValueError if unknown."""
    names = []
    for part in spec.split("+"):
        p = part.strip().lower()
        code = _MODS.get(p) or _KEYS.get(p)
        if not code:
            raise ValueError("unknown key %r in %r" % (part, spec))
        names.append(code)
    return names


class UinputOutput:
    """One virtual device: absolute pointer + wheels + keyboard."""

    # no "touch" in the name: GTK would classify the device as a touchscreen and treat its
    # (emulated mouse) clicks differently
    def __init__(self, screen, name="tc-gestures virtual input"):
        from evdev import UInput, AbsInfo, ecodes as e  # imported late: optional at import time
        self.e = e
        # X maps the axis to pixels as v * (size - 1) / max, so a range of (size - 1) * SUB gives
        # SUB steps per pixel; without it every placement lands a pixel short and a restored
        # cursor drifts by one pixel per touch
        self.mx, self.my = max(screen[0] - 1, 1) * SUB, max(screen[1] - 1, 1) * SUB
        keys = {getattr(e, n) for n in set(_MODS.values()) | set(_KEYS.values())}
        caps = {
            # BTN_MIDDLE: with only left+right, libinput "emulates" a middle button and holds
            # every left press back ~50 ms, which swallows the start of every drawn stroke
            e.EV_KEY: sorted(keys | {e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE}),
            e.EV_REL: [e.REL_WHEEL, e.REL_HWHEEL, e.REL_WHEEL_HI_RES, e.REL_HWHEEL_HI_RES],
            e.EV_ABS: [(e.ABS_X, AbsInfo(0, 0, self.mx, 0, 0, 0)),
                       (e.ABS_Y, AbsInfo(0, 0, self.my, 0, 0, 0))],
        }
        self.ui = UInput(caps, name=name)
        self.down = set()
        self.acc = {"y": 0, "x": 0}

    def _key(self, code, down):
        self.ui.write(self.e.EV_KEY, code, 1 if down else 0)
        (self.down.add if down else self.down.discard)(code)

    def move(self, x, y):
        # +1 unit (1/SUB px) keeps float fuzz from flooring onto the previous pixel
        self.ui.write(self.e.EV_ABS, self.e.ABS_X, max(0, min(self.mx, int(x * SUB) + 1)))
        self.ui.write(self.e.EV_ABS, self.e.ABS_Y, max(0, min(self.my, int(y * SUB) + 1)))
        self.ui.syn()

    def button(self, n, down):
        self._key({1: self.e.BTN_LEFT, 3: self.e.BTN_RIGHT}[n], down)
        self.ui.syn()

    def scroll(self, dx_units, dy_units):
        """High-resolution scroll, 120 units per notch; positive = down/right. Apps get smooth
        fractions of a notch; the legacy whole-notch event is sent as the kernel convention asks."""
        e = self.e
        for axis, units, hi, legacy, sign in (("y", dy_units, e.REL_WHEEL_HI_RES, e.REL_WHEEL, -1),
                                              ("x", dx_units, e.REL_HWHEEL_HI_RES, e.REL_HWHEEL, 1)):
            if not units:
                continue
            self.ui.write(e.EV_REL, hi, sign * units)
            self.acc[axis] += units
            notches = int(self.acc[axis] / 120)
            if notches:
                self.acc[axis] -= notches * 120
                self.ui.write(e.EV_REL, legacy, sign * notches)
        self.ui.syn()

    def wheel(self, n, ctrl=False):
        """n whole notches (positive = down), optionally with Ctrl held (zoom)."""
        if ctrl:
            self._key(self.e.KEY_LEFTCTRL, True)
        for _ in range(abs(n)):
            step = 1 if n > 0 else -1
            self.ui.write(self.e.EV_REL, self.e.REL_WHEEL_HI_RES, -120 * step)
            self.ui.write(self.e.EV_REL, self.e.REL_WHEEL, -step)  # evdev: +1 = up
            self.ui.syn()
        if ctrl:
            self._key(self.e.KEY_LEFTCTRL, False)
            self.ui.syn()

    def key_combo(self, spec):
        codes = [getattr(self.e, n) for n in parse_combo(spec)]
        for c in codes:
            self._key(c, True)
        for c in reversed(codes):
            self._key(c, False)
        self.ui.syn()

    def release_all(self):
        for c in list(self.down):
            self._key(c, False)
        self.ui.syn()

    def close(self):
        self.ui.close()


_POINTER_KINDS = {"move", "press", "release", "click", "longpress", "tap"}


class Dispatcher:
    def __init__(self, cfg: Config, out, run=subprocess.Popen, sleep=time.sleep, pointer=None):
        self.cfg, self.out, self.run, self.sleep = cfg, out, run, sleep
        self.pointer = pointer      # () -> (x, y) | None: where the real cursor is
        self.home = self.at = None  # cursor position before this touch / where we last put it
        self.acc_x = self.acc_y = 0.0
        self.last = (0.0, 0.0)

    def _put(self, x, y) -> None:
        """Move the pointer under the finger, remembering where the cursor was."""
        if self.home is None and self.pointer and self.cfg.keep_cursor:
            self.home = self.pointer()
        self.out.move(x, y)
        self.at = (int(x), int(y))

    def _restore(self) -> None:
        """Put the cursor back, unless the user has moved the real mouse in the meantime."""
        if self.home is not None and self.at is not None:
            cur = self.pointer()
            if cur and abs(cur[0] - self.at[0]) <= 2 and abs(cur[1] - self.at[1]) <= 2:
                self.out.move(*self.home)
        self.home = self.at = None

    def _click(self, button: int, pos):
        self._put(*pos)
        self.sleep(CLICK_SETTLE)
        self.out.button(button, True)
        self.out.button(button, False)

    def handle(self, ev: Event) -> None:
        k = ev.kind
        if k in _POINTER_KINDS and (ev.x or ev.y):
            self.last = (ev.x, ev.y)
        if k == "idle":
            self._restore()
        elif k == "move":
            self._put(ev.x, ev.y)
        elif k == "press":
            self.out.button(1, True)
        elif k == "release":
            self.out.button(1, False)
        elif k == "click":
            self._click(1, self.last)
        elif k == "scroll":
            self.acc_x += ev.dx * UNITS_PER_PX
            self.acc_y += ev.dy * UNITS_PER_PX
            ux, uy = int(self.acc_x), int(self.acc_y)  # whole units out, fraction carried
            self.acc_x -= ux
            self.acc_y -= uy
            if ux or uy:
                self.out.scroll(ux, uy)
        else:
            for g in self.cfg.gestures:
                if g.kind == k and g.fingers == ev.fingers:
                    self._act(g, ev)
                    return

    def _act(self, g, ev: Event) -> None:
        if g.action_type == "builtin":
            self._builtin(g.action, ev)
        elif ev.step:  # key/command fire once per gesture, not once per pinch step
            return
        elif g.action_type == "key":
            try:
                parse_combo(g.action)  # validate before touching the device
                self.out.key_combo(g.action)
            except ValueError as e:
                logging.warning("gesture %s: %s", g.kind, e)
        elif g.action_type == "command":
            try:
                self.run(shlex.split(g.action), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
            except (OSError, ValueError) as e:
                logging.warning("gesture %s: cannot run %r: %s", g.kind, g.action, e)

    def _builtin(self, name: str, ev: Event) -> None:
        if name == "zoom_in":
            self.out.wheel(-1, ctrl=True)
        elif name == "zoom_out":
            self.out.wheel(1, ctrl=True)
        elif name == "workspace_next":
            self.out.key_combo("ctrl+alt+Right")
        elif name == "workspace_prev":
            self.out.key_combo("ctrl+alt+Left")
        elif name == "right_click":
            self._click(3, self.last)
        elif name == "osk_toggle":
            from . import tablet  # lazy: only needed for this builtin
            msg = tablet.toggle_osk()
            if msg:
                logging.warning("%s", msg)
