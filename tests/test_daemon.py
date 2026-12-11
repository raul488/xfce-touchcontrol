import unittest
from collections import namedtuple
from touchctl.config import Config
from unittest import mock
from touchctl.daemon import (ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_SLOT,
                             ABS_MT_TRACKING_ID, EV_ABS, EV_SYN, INPUT_PROP_DIRECT,
                             SYN_DROPPED, SYN_REPORT, Daemon, SlotTracker, find_touchscreen,
                             multitouch_slots)
from touchctl.recognizer import Recognizer

AbsInfo = namedtuple("AbsInfo", "value min max fuzz flat resolution")


class FakeDev:
    def __init__(self, name, mt=True, direct=True, slots=10):
        self.name, self.mt, self.direct, self.slots = name, mt, direct, slots

    def capabilities(self):
        if not self.mt:
            return {EV_ABS: [(0, AbsInfo(0, 0, 100, 0, 0, 0))]}
        caps = [(ABS_MT_POSITION_X, AbsInfo(0, 0, 4095, 0, 0, 0)),
                (ABS_MT_POSITION_Y, AbsInfo(0, 0, 2047, 0, 0, 0))]
        if self.slots > 1:
            caps.append((ABS_MT_SLOT, AbsInfo(0, 0, self.slots - 1, 0, 0, 0)))
        return {EV_ABS: caps}

    def input_props(self):
        return [INPUT_PROP_DIRECT] if self.direct else []


def touch(slot, tid, x=None, y=None):
    ev = [(EV_ABS, ABS_MT_SLOT, slot), (EV_ABS, ABS_MT_TRACKING_ID, tid)]
    if x is not None:
        ev += [(EV_ABS, ABS_MT_POSITION_X, x), (EV_ABS, ABS_MT_POSITION_Y, y)]
    return ev


SYN = [(EV_SYN, SYN_REPORT, 0)]


class FakeSource:
    """Scripted source: each step is a batch of raw events or a callable run at poll time."""
    def __init__(self, steps):
        self.steps, self.log, self.daemon = list(steps), [], None

    def grab(self): self.log.append("grab")
    def ungrab(self): self.log.append("ungrab")
    def close(self): self.log.append("close")

    def poll(self, timeout):
        if not self.steps:
            self.daemon.stop()
            return []
        step = self.steps.pop(0)
        if callable(step):
            step()
            return []
        return step


class FakeOut:
    def __init__(self, fail_on_move=None):
        self.calls, self.fail_on_move, self.moves = [], fail_on_move, 0

    def move(self, x, y):
        self.moves += 1
        if self.moves == self.fail_on_move:
            raise RuntimeError("boom")
        self.calls.append(("move", x, y))

    def button(self, n, down): self.calls.append(("button", n, down))
    def wheel(self, n, ctrl=False): self.calls.append(("wheel", n, ctrl))
    def scroll(self, dx, dy): self.calls.append(("scroll", dx, dy))
    def key_combo(self, s): self.calls.append(("key", s))
    def release_all(self): self.calls.append(("release_all",))


def make(steps, cfg=None, out=None, slots=10):
    cfgs = [cfg or Config(kinetic=False)]
    src = FakeSource(steps)
    out = out or FakeOut()
    d = Daemon(src, out, lambda: cfgs[0], SlotTracker((0, 4095), (0, 2047), (1920, 1080)),
               slots=slots, clock=iter(i * 0.016 for i in range(10 ** 6)).__next__)
    src.daemon = d
    return d, src, out, cfgs


def drag_steps():
    """One finger lands, then moves far right in 2-finger-scroll mode => mouse drag."""
    steps = [touch(0, 1, 100, 100) + SYN]
    for i in range(1, 12):
        steps.append([(EV_ABS, ABS_MT_POSITION_X, 100 + i * 100),
                      (EV_ABS, ABS_MT_POSITION_Y, 100)] + SYN)
    return steps


class DaemonTest(unittest.TestCase):
    def test_ungrabs_and_releases_buttons_on_exception(self):
        d, src, out, _ = make(drag_steps(), out=FakeOut(fail_on_move=3))
        with self.assertRaises(RuntimeError):
            d.run()
        self.assertIn(("button", 1, True), out.calls)       # press was down when it blew up
        self.assertEqual(out.calls[-1], ("release_all",))
        self.assertEqual(src.log, ["grab", "ungrab", "close"])

    def test_ungrabs_on_stop(self):
        d, src, out, _ = make([])
        d.run()
        self.assertEqual(src.log, ["grab", "ungrab", "close"])

    def test_pause_ungrabs_and_unpause_regrabs(self):
        d, src, out, cfgs = make([])
        paused = Config(paused=True)
        src.steps = [lambda: (cfgs.__setitem__(0, paused), d.reload()),
                     touch(0, 1, 100, 100) + SYN,           # ignored while paused
                     lambda: (cfgs.__setitem__(0, Config()), d.reload())]
        d.run()
        self.assertEqual(src.log, ["grab", "ungrab", "grab", "ungrab", "close"])
        self.assertEqual([c for c in out.calls if c[0] == "button"], [])

    def test_slot_events_become_frames(self):
        t = SlotTracker((0, 4095), (0, 2047), (1920, 1080))
        self.assertIsNone(t.feed(EV_ABS, ABS_MT_SLOT, 0))
        for e in touch(0, 7, 0, 0)[1:] + touch(1, 8, 4095, 2047):
            t.feed(*e)
        f = t.feed(EV_SYN, SYN_REPORT, 0)
        self.assertEqual(f, {0: (0.0, 0.0), 1: (1919.0, 1079.0)})
        t.feed(*touch(0, -1)[0]); t.feed(*touch(0, -1)[1])   # slot 0 lifts
        self.assertEqual(t.feed(EV_SYN, SYN_REPORT, 0), {1: (1919.0, 1079.0)})

    def test_find_touchscreen_skips_touchpad(self):
        pad = FakeDev("pad", direct=False)
        screen = FakeDev("screen")
        self.assertIs(find_touchscreen([pad, FakeDev("mouse", mt=False), screen]), screen)
        self.assertIsNone(find_touchscreen([pad]))

    def test_single_touch_device_reports_one_slot(self):
        self.assertEqual(multitouch_slots(FakeDev("a", slots=1)), 1)
        self.assertEqual(multitouch_slots(FakeDev("b", slots=10)), 10)

    def test_single_slot_forces_one_finger_scroll(self):
        d, *_ = make([], cfg=Config(scroll_fingers=2), slots=1)
        d.run()
        self.assertEqual(d.recognizer.cfg.scroll_fingers, 1)


    def test_new_touch_reuses_slot_position_the_kernel_did_not_resend(self):
        # the kernel drops an axis value equal to the slot's previous one, so a new touch at the
        # same X arrives with only Y
        t = SlotTracker((0, 4095), (0, 2047), (1920, 1080))
        for e in touch(0, 1, 2000, 1000):
            t.feed(*e)
        t.feed(EV_SYN, SYN_REPORT, 0)
        for e in touch(0, -1):
            t.feed(*e)
        t.feed(EV_SYN, SYN_REPORT, 0)
        for e in touch(0, 2) + [(EV_ABS, ABS_MT_POSITION_Y, 1500)]:   # same X, new Y
            t.feed(*e)
        frame = t.feed(EV_SYN, SYN_REPORT, 0)
        self.assertEqual(list(frame), [0])
        self.assertAlmostEqual(frame[0][0], 2000 * 1919 / 4095)
        self.assertAlmostEqual(frame[0][1], 1500 * 1079 / 2047)

    def test_position_without_tracking_id_still_activates_the_slot(self):
        t = SlotTracker((0, 4095), (0, 2047), (1920, 1080))
        t.feed(EV_ABS, ABS_MT_SLOT, 3)
        t.feed(EV_ABS, ABS_MT_POSITION_X, 100)
        t.feed(EV_ABS, ABS_MT_POSITION_Y, 200)
        self.assertEqual(list(t.feed(EV_SYN, SYN_REPORT, 0)), [3])

    def test_syn_dropped_discards_the_damaged_frame_and_forgets_fingers(self):
        t = SlotTracker((0, 4095), (0, 2047), (1920, 1080))
        for e in touch(0, 1, 100, 100) + touch(1, 2, 3000, 1500):
            t.feed(*e)
        self.assertEqual(len(t.feed(EV_SYN, SYN_REPORT, 0)), 2)
        t.feed(EV_SYN, SYN_DROPPED, 0)
        t.feed(EV_ABS, ABS_MT_POSITION_X, 5)            # garbage of the damaged frame
        self.assertEqual(t.feed(EV_SYN, SYN_REPORT, 0), {})   # everyone counts as lifted
        t.slot = 1                                      # daemon resyncs the slot from the device
        t.feed(EV_ABS, ABS_MT_POSITION_X, 3010)
        t.feed(EV_ABS, ABS_MT_POSITION_Y, 1500)
        frame = t.feed(EV_SYN, SYN_REPORT, 0)
        self.assertEqual(list(frame), [1])              # slot 1 is back, slot 0 is not invented

    def test_frames_carry_the_kernel_event_timestamps(self):
        seen = []

        class Spy(Recognizer):
            def feed(self, frame):
                seen.append(frame.t)
                return super().feed(frame)

        stamp = lambda evs, ts: [(a, b, c, ts) for a, b, c in evs]
        steps = [stamp(touch(0, 1, 100, 100) + SYN, 100.00),
                 stamp([(EV_ABS, ABS_MT_POSITION_X, 120)] + SYN, 100.05)]
        d, *_ = make(steps)
        with mock.patch("touchctl.daemon.Recognizer", Spy):
            d.run()
        self.assertEqual(seen, [100.00, 100.05])


if __name__ == "__main__":
    unittest.main()
