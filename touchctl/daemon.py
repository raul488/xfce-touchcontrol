"""Daemon: grab the touchscreen, turn raw evdev touches into gestures, emit via uinput."""
import dataclasses
import glob
import logging
import os
import select
import shlex
import shutil
import signal
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple

from . import config as cfgmod
from . import deps, xpointer
from .actions import Dispatcher, UinputOutput
from .recognizer import Frame, Recognizer

# Linux input constants, numeric so this module (and its tests) import without python-evdev.
EV_SYN, EV_ABS = 0, 3
SYN_REPORT, SYN_DROPPED = 0, 3
ABS_MT_SLOT, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID = 0x2F, 0x35, 0x36, 0x39
INPUT_PROP_DIRECT = 1

PID_PATH = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "touch-control.pid")


def _abs_info(dev, code):
    for c, info in dev.capabilities().get(EV_ABS, []):
        if c == code:
            return info
    return None


def find_touchscreen(devices):
    """First direct-input device with multitouch positions (skips touchpads and mice)."""
    for d in devices:
        if _abs_info(d, ABS_MT_POSITION_X) and INPUT_PROP_DIRECT in d.input_props():
            return d
    return None


def multitouch_slots(dev) -> int:
    info = _abs_info(dev, ABS_MT_SLOT)
    return info.max + 1 if info else 1


class SlotTracker:
    """Multitouch protocol B -> {slot: (x_px, y_px)} on every SYN_REPORT that changed something."""

    def __init__(self, xrange, yrange, screen):
        self.xr, self.yr, self.screen = xrange, yrange, screen
        self.reset()

    def reset(self) -> None:
        self.slot = 0
        self.active = set()
        # last known position per slot: the kernel does not resend an axis that equals the
        # slot's previous value, so a new touch may arrive with only one of x/y
        self.raw: Dict[int, Dict[str, int]] = {}
        self.dirty = False
        self.dropping = False

    def feed(self, etype: int, code: int, value: int) -> Optional[Dict[int, Tuple[float, float]]]:
        if etype == EV_SYN and code == SYN_DROPPED:
            # events were lost: the rest of this report is unreliable and we no longer know
            # which fingers are down (they come back on their next position report)
            self.active.clear()
            self.dropping = True
            return None
        if etype == EV_SYN and code == SYN_REPORT and self.dropping:
            self.dropping = False
            self.dirty = False
            return {}
        if self.dropping:
            return None
        if etype == EV_ABS:
            if code == ABS_MT_SLOT:
                self.slot = value
            elif code == ABS_MT_TRACKING_ID:
                if value < 0:
                    self.active.discard(self.slot)
                else:
                    self.active.add(self.slot)
                self.dirty = True
            elif code in (ABS_MT_POSITION_X, ABS_MT_POSITION_Y):
                self.raw.setdefault(self.slot, {})["x" if code == ABS_MT_POSITION_X else "y"] = value
                self.active.add(self.slot)  # a position means a finger is down
                self.dirty = True
        elif etype == EV_SYN and code == SYN_REPORT and self.dirty:
            self.dirty = False
            sx = (self.screen[0] - 1) / max(self.xr[1] - self.xr[0], 1)
            sy = (self.screen[1] - 1) / max(self.yr[1] - self.yr[0], 1)
            return {s: ((r["x"] - self.xr[0]) * sx, (r["y"] - self.yr[0]) * sy)
                    for s in self.active
                    for r in [self.raw.get(s, {})] if "x" in r and "y" in r}
        return None


class EvdevSource:
    def __init__(self, dev):
        self.dev = dev

    def grab(self): self.dev.grab()

    def ungrab(self):
        try:
            self.dev.ungrab()
        except OSError:
            pass  # already released / device gone

    def poll(self, timeout: float):
        r, _, _ = select.select([self.dev.fd], [], [], timeout)
        return [(e.type, e.code, e.value, e.timestamp()) for e in self.dev.read()] if r else []

    def slot(self) -> Optional[int]:
        """The kernel's current multitouch slot (to resync after dropped events)."""
        info = self.dev.absinfo(ABS_MT_SLOT)
        return info.value if info else None

    def close(self): self.dev.close()


class Daemon:
    def __init__(self, source, out, cfg_loader, tracker, slots=10, clock=time.time, pointer=None, zone=None):
        self.source, self.out, self.cfg_loader = source, out, cfg_loader
        self.tracker, self.slots, self.clock, self.pointer = tracker, slots, clock, pointer
        self.zone = zone  # point -> bool, see Recognizer
        self.grabbed = self.paused = False
        self._stop = self._reload = False

    def stop(self) -> None: self._stop = True
    def reload(self) -> None: self._reload = True

    def _apply_config(self) -> None:
        cfg = self.cfg_loader()
        if self.slots < 2 and cfg.scroll_fingers != 1:
            logging.warning("touchscreen reports a single touch point: using 1-finger scrolling")
            cfg = dataclasses.replace(cfg, scroll_fingers=1)
        self.out.release_all()  # a reload must not strand a held button from the old recognizer
        self.recognizer = Recognizer(cfg, self.zone)
        self.dispatcher = Dispatcher(cfg, self.out, pointer=self.pointer)
        self.paused = cfg.paused
        if self.paused and self.grabbed:
            self.out.release_all()
            self.source.ungrab()
            self.grabbed = False
        elif not self.paused and not self.grabbed:
            self.source.grab()
            self.grabbed = True

    def _dispatch(self, events) -> None:
        for ev in events:
            self.dispatcher.handle(ev)

    def run(self) -> None:
        try:
            self._apply_config()
            while not self._stop:
                wait = self.recognizer.next_tick(self.clock())
                raw = self.source.poll(0.05 if wait is None else wait)
                now = self.clock()
                if self._reload:
                    self._reload = False
                    self._apply_config()
                for item in raw:  # keep tracking while paused so slot state stays right
                    t, c, v = item[:3]
                    points = self.tracker.feed(t, c, v)
                    if t == EV_SYN and c == SYN_DROPPED:
                        slot = getattr(self.source, "slot", lambda: None)()
                        if slot is not None:
                            self.tracker.slot = slot
                    if points is not None and not self.paused:
                        ts = item[3] if len(item) > 3 else now
                        self._dispatch(self.recognizer.feed(Frame(ts, points)))
                if not self.paused:
                    self._dispatch(self.recognizer.tick(now))
        finally:
            try:
                self.out.release_all()
            finally:
                if self.grabbed:
                    self.source.ungrab()
                    self.grabbed = False
                self.source.close()


def screen_size() -> Tuple[int, int]:
    w, h = subprocess.run(["xdotool", "getdisplaygeometry"], capture_output=True,
                          text=True, check=True).stdout.split()
    return int(w), int(h)


def _already_running() -> bool:
    try:
        pid = int(open(PID_PATH).read())
        os.kill(pid, 0)
        return b"touchctl" in open("/proc/%d/cmdline" % pid, "rb").read()
    except (OSError, ValueError):
        return False


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="touch-control: %(levelname)s %(message)s")
    if _already_running():
        logging.error("daemon already running")
        return 1
    try:
        from evdev import InputDevice, list_devices
    except ImportError:
        logging.error("python-evdev is missing: open the settings app and press Install")
        return 2
    devs = [InputDevice(path) for path in list_devices()]  # only lists devices we may open
    denied = any(not os.access(p, os.R_OK) for p in glob.glob("/dev/input/event*"))
    dev = find_touchscreen(devs)
    group = deps.event_group()  # whichever group owns the device files on this distro
    if (not dev and denied and deps.group_state(group) == "stale" and shutil.which("sg")
            and not os.environ.get("TOUCHCTL_SG")):
        # Added to the group but this login predates it: run under that group right away.
        logging.info("'%s' group not active in this login yet; restarting via sg", group)
        os.execvpe("sg", ["sg", group, "-c", shlex.join([sys.executable, "-m", "touchctl", "daemon"])],
                   dict(os.environ, TOUCHCTL_SG="1"))
    if not dev:
        logging.error("no touchscreen found%s", " (permission denied on input devices: "
                      "add yourself to the group that owns /dev/input, see the settings app)" if denied else "")
        return 2
    try:
        screen = screen_size()
        xi, yi = _abs_info(dev, ABS_MT_POSITION_X), _abs_info(dev, ABS_MT_POSITION_Y)
        out = UinputOutput(screen)
    except (OSError, subprocess.CalledProcessError) as e:
        logging.error("cannot start: %s (need xdotool and write access to /dev/uinput)", e)
        return 2
    slots = multitouch_slots(dev)
    logging.info("using %s (%d touch points)", dev.name, slots)
    d = Daemon(EvdevSource(dev), out, cfgmod.load,
               SlotTracker((xi.min, xi.max), (yi.min, yi.max), screen), slots=slots,
               pointer=xpointer.pointer, zone=xpointer.on_decoration)
    for sig, fn in ((signal.SIGTERM, d.stop), (signal.SIGINT, d.stop), (signal.SIGHUP, d.reload)):
        signal.signal(sig, lambda *_a, fn=fn: fn())
    with open(PID_PATH, "w") as f:
        f.write(str(os.getpid()))
    try:
        d.run()
    except OSError as e:
        logging.error("touchscreen unavailable: %s", e)  # e.g. grabbed by another program
        return 1
    finally:
        out.close()
        try:
            os.remove(PID_PATH)
        except OSError:
            pass
    return 0
