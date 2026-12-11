"""Pure gesture logic: touch frames in, events out. No I/O, no clocks of its own."""
import math
import statistics
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .config import Config

Point = Tuple[float, float]

DRAW_TOL = 3  # px a single finger may move before it starts a stroke in drawing mode
KINETIC_TAU = 0.35       # s, velocity decay time constant
KINETIC_MIN_START = 100  # px/s needed at lift to start a fling
KINETIC_MAX = 6000       # px/s cap: a noisy flick must not fling a page into the distance
KINETIC_STOP = 10        # px/s: below this the fling ends (a trickle looks like stutter)
VELOCITY_WINDOW = 0.1    # s of motion before lift used to estimate velocity
VELOCITY_STALE = 0.06    # s: a finger that stopped this long before lifting does not fling
VELOCITY_MIN_SPAN = 0.015
FLING_TICK = 0.008       # s between scroll steps while coasting (~120 Hz)
TAP_MAX_S = 0.4          # multi-finger tap must be shorter than this
MIN_TOUCH_S = 0.02       # a one-finger contact shorter than this is noise, not a tap
TRACK_MAX = 40           # samples kept to find where a one-finger touch really rested


@dataclass(frozen=True)
class Frame:
    t: float
    points: Dict[int, Point]


@dataclass(frozen=True)
class Event:
    kind: str
    x: float = 0
    y: float = 0
    dx: float = 0
    dy: float = 0
    fingers: int = 0
    step: int = 0


def _centroid(pts) -> Point:
    pts = list(pts)
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _median(pts) -> Point:
    pts = list(pts)
    return (statistics.median(p[0] for p in pts), statistics.median(p[1] for p in pts))


class Recognizer:
    def __init__(self, cfg: Config, drag_zone=None):
        self.cfg = cfg
        # point -> bool: where one finger drags (window titlebars) even when it otherwise scrolls
        self.drag_zone = drag_zone
        # drawing mode: one finger always draws (mouse drag), two scroll; no dead zone, no long-press
        self.sf = 2 if cfg.draw_mode else cfg.scroll_fingers
        self.reset()

    def reset(self) -> None:
        self.active = False
        self.mode = "undecided"  # undecided|hold|scroll|drag|pinch|swipe|settling|longpress_done|dead
        self.count = 0
        self.max_fingers = 0
        self.t0 = 0.0
        self.base_pts: Dict[int, Point] = {}
        self.base_c: Point = (0, 0)
        self.last_c: Point = (0, 0)
        self.last_pos: Point = (0, 0)
        self.pinch_ref = 0.0
        self.pinch_n = 0
        self.swipe_start: Optional[Point] = None
        self.swipe_last: Point = (0, 0)
        self.track: List[Point] = []  # one-finger touch samples
        self.spos = [0.0, 0.0]        # cumulative scroll offset
        self.samples: List[Tuple[float, float, float]] = []  # (t, scroll x, scroll y)
        self.fling: Optional[List[float]] = None  # [vx, vy, last_t]
        self.count_t = 0.0        # when the current finger count was reached
        self.scrolled = False     # scroll events were emitted in this session
        self.interrupted = False  # this touch stopped a fling: it must not click

    # -- helpers ---------------------------------------------------------
    def _sign(self) -> int:
        return -1 if self.cfg.natural_scroll else 1

    def _rebase(self, pts: Dict[int, Point]) -> None:
        self.base_pts = dict(pts)
        self.base_c = self.last_c = _centroid(pts.values())
        if len(pts) == 2:
            a, b = pts.values()
            self.pinch_ref = _dist(a, b)

    def _scroll(self, t: float, c: Point) -> List[Event]:
        s = self._sign()
        dx, dy = s * (c[0] - self.last_c[0]), s * (c[1] - self.last_c[1])
        self.last_c = c
        if dx == 0 and dy == 0:
            return []
        self.spos[0] += dx
        self.spos[1] += dy
        self.samples = self.samples[-30:] + [(t, self.spos[0], self.spos[1])]
        self.scrolled = True
        return [Event("scroll", dx=dx, dy=dy)]

    # -- timers ----------------------------------------------------------
    def tick(self, t: float) -> List[Event]:
        if self.fling:
            vx, vy, last = self.fling
            dt = max(0.0, t - last)
            if dt == 0:
                return []
            decay = math.exp(-dt / KINETIC_TAU)
            k = KINETIC_TAU * (1 - decay)  # exact distance covered in dt
            ev = [Event("scroll", dx=vx * k, dy=vy * k)]
            vx, vy = vx * decay, vy * decay
            if math.hypot(vx, vy) < KINETIC_STOP:
                self.fling = None
                ev.append(Event("idle"))  # the touch is now really over
            else:
                self.fling = [vx, vy, t]
            return ev
        if (self.active and self.mode in ("undecided", "swipe") and self.count == self.max_fingers
                and not (self.cfg.draw_mode and self.count == 1)
                and t - self.count_t >= self.cfg.longpress_ms / 1000
                and (self.mode == "undecided" or self._swipe_travel() <= self.cfg.move_tolerance)):
            if self._hold_drags():
                self.mode = "hold"  # right-click on lift, or a drag if the finger moves on
                return []
            self.mode = "longpress_done"
            x, y = self._touch_pos()
            return [Event("longpress", x=x, y=y, fingers=self.count)]
        return []

    def _hold_drags(self) -> bool:
        """One finger that otherwise scrolls: holding then moving drags instead (selects text)."""
        return self.sf == 1 and not self.cfg.draw_mode and self.count == 1

    def next_tick(self, now: float) -> Optional[float]:
        """Seconds until tick() has something to do, or None. Lets the caller sleep exactly that long."""
        if self.fling:
            return FLING_TICK
        if (self.active and self.mode in ("undecided", "swipe") and self.count == self.max_fingers
                and not (self.cfg.draw_mode and self.count == 1)):
            due = self.count_t + self.cfg.longpress_ms / 1000
            return min(0.05, max(0.005, due - now))
        return None

    def _touch_pos(self) -> Point:
        """Where the touch rested: median of a one-finger touch (robust to the jitter of landing
        and lifting), else the current centroid."""
        if self.max_fingers == 1 and self.track:
            return _median(self.track)
        return self.last_pos

    def _anchor(self) -> Point:
        """Where the fingers first landed."""
        return self.track[0] if self.max_fingers == 1 and self.track else self.base_c

    def _swipe_travel(self) -> float:
        return _dist(self.swipe_start, self.swipe_last) if self.swipe_start else 0.0

    # -- main entry ------------------------------------------------------
    def feed(self, frame: Frame) -> List[Event]:
        events = self.tick(frame.t)
        pts = frame.points
        n = len(pts)
        if n == 0:
            return events + self._finish(frame.t)
        if not self.active:
            flung = self.fling is not None
            self.reset()
            self.interrupted = flung
            self.active = True
            self.t0 = self.count_t = frame.t
            self.count = n
            self.max_fingers = n
            self._rebase(pts)
            self.last_pos = _centroid(pts.values())
            self.track = [self.last_pos]
            if n >= 3:
                self._enter_swipe()
            return events
        if n != self.count:
            self.count_t = frame.t
            events += self._count_changed(pts, n)
        self.count = n
        self.max_fingers = max(self.max_fingers, n)
        c = _centroid(pts.values())
        self.last_pos = c
        if n == 1 and self.max_fingers == 1 and len(self.track) < TRACK_MAX:
            self.track.append(c)
        if self.mode == "swipe":
            if n == self.max_fingers:  # a lifting finger drags the centroid; don't count that
                self.swipe_last = c
            return events
        if self.mode == "undecided":
            events += self._decide(frame.t, pts, c, n)
        elif self.mode == "scroll":
            events += self._scroll(frame.t, c)
        elif self.mode == "drag":
            events.append(Event("move", x=c[0], y=c[1]))
        elif self.mode == "hold":
            events += self._hold_move(c, n)
        elif self.mode == "pinch":
            events += self._pinch(pts)
        return events

    def _hold_move(self, c: Point, n: int) -> List[Event]:
        if n != 1 or math.hypot(c[0] - self.base_c[0], c[1] - self.base_c[1]) <= self.cfg.move_tolerance:
            return []
        self.mode = "drag"
        x, y = self._touch_pos()  # the drag starts where the finger rested
        return [Event("move", x=x, y=y), Event("press", x=x, y=y), Event("move", x=c[0], y=c[1])]

    def _enter_swipe(self) -> None:
        self.mode = "swipe"
        self.swipe_start = self.swipe_last = self.last_c

    def _count_changed(self, pts: Dict[int, Point], n: int) -> List[Event]:
        ev: List[Event] = []
        if self.mode == "drag":
            ev.append(Event("release", x=self.last_pos[0], y=self.last_pos[1]))
            self.mode = "dead"
        self._rebase(pts)
        if self.mode == "hold":
            self.mode = "undecided"
        if n >= 3 and self.mode != "swipe":
            self._enter_swipe()
        elif self.mode in ("scroll", "pinch"):
            if n != (self.sf if self.mode == "scroll" else 2):
                self.mode = "settling"
        elif self.mode == "settling" and n == self.sf:
            self.mode = "scroll"
        return ev

    def _decide(self, t: float, pts: Dict[int, Point], c: Point, n: int) -> List[Event]:
        tol = DRAW_TOL if self.cfg.draw_mode and n == 1 else self.cfg.move_tolerance
        moved = math.hypot(c[0] - self.base_c[0], c[1] - self.base_c[1])
        if n == 1:
            if moved <= tol:
                return []
            if self.sf == 1 and not (self.drag_zone and self.drag_zone(self._anchor())):
                self.mode = "scroll"
                self.last_c = c
                ax, ay = self._anchor()
                return [Event("move", x=ax, y=ay)]  # wheel events go to the window under the pointer
            if self.max_fingers > 1:  # leftover finger of a multi-touch gesture
                self.mode = "settling"
                return []
            sx, sy = self._anchor()
            self.mode = "drag"
            return [Event("move", x=sx, y=sy), Event("press", x=sx, y=sy),
                    Event("move", x=c[0], y=c[1])]
        if n == 2:
            a, b = pts.values()
            dd = abs(_dist(a, b) - self.pinch_ref)
            if dd > tol and (self.sf == 1 or dd >= moved):
                self.mode = "pinch"
                return [Event("move", x=self.base_c[0], y=self.base_c[1])] + self._pinch(pts)
            if moved > tol:
                self.mode = "scroll" if self.sf == 2 else "settling"
                self.last_c = c
                if self.mode == "scroll":
                    return [Event("move", x=self.base_c[0], y=self.base_c[1])]
        return []

    def _pinch(self, pts: Dict[int, Point]) -> List[Event]:
        a, b = list(pts.values())[:2]
        d = _dist(a, b)
        s = 1 + self.cfg.pinch_step
        ev = []
        while self.pinch_ref > 0 and d > 0 and (d / self.pinch_ref >= s or d / self.pinch_ref <= 1 / s):
            out = d / self.pinch_ref >= s
            self.pinch_ref *= s if out else 1 / s
            ev.append(Event("pinch_out" if out else "pinch_in", fingers=2, step=self.pinch_n))
            self.pinch_n += 1
        return ev

    def _finish(self, t: float) -> List[Event]:
        if not self.active:
            return []
        ev: List[Event] = []
        x, y = self.last_pos
        if self.mode == "undecided":
            if self.interrupted:
                pass  # this touch only stopped a fling
            elif self.max_fingers == 1:
                if t - self.t0 >= MIN_TOUCH_S:  # shorter contacts are noise ("ghost" touches)
                    x, y = self._touch_pos()
                    ev.append(Event("click", x=x, y=y))
            elif t - self.t0 <= TAP_MAX_S:
                ev.append(Event("tap", x=x, y=y, fingers=self.max_fingers))
        elif self.mode == "drag":
            ev.append(Event("release", x=x, y=y))
        elif self.mode == "hold":
            x, y = self._touch_pos()
            ev.append(Event("longpress", x=x, y=y, fingers=1))
        elif self.mode == "swipe" and self.swipe_start:
            dx, dy = self.swipe_last[0] - self.swipe_start[0], self.swipe_last[1] - self.swipe_start[1]
            if max(abs(dx), abs(dy)) >= self.cfg.swipe_min_px:
                d = ("right" if dx > 0 else "left") if abs(dx) >= abs(dy) else ("down" if dy > 0 else "up")
                ev.append(Event("swipe_" + d, fingers=self.max_fingers))
            elif _dist(self.swipe_start, self.swipe_last) <= self.cfg.move_tolerance and t - self.t0 <= TAP_MAX_S:
                ev.append(Event("tap", x=x, y=y, fingers=self.max_fingers))
        elif self.mode in ("scroll", "settling") and self.scrolled and self.cfg.kinetic:
            recent = [s for s in self.samples if t - s[0] <= VELOCITY_WINDOW]
            if len(recent) >= 2 and t - recent[-1][0] <= VELOCITY_STALE:
                span = recent[-1][0] - recent[0][0]
                if span >= VELOCITY_MIN_SPAN:
                    vx = (recent[-1][1] - recent[0][1]) / span
                    vy = (recent[-1][2] - recent[0][2]) / span
                    speed = math.hypot(vx, vy)
                    if speed >= KINETIC_MIN_START:
                        scale = min(1.0, KINETIC_MAX / speed)
                        self.fling = [vx * scale, vy * scale, t]
        fling = self.fling
        self.reset()
        self.fling = fling
        if not fling:
            ev.append(Event("idle"))
        return ev
