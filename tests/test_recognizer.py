import unittest
from touchctl.config import Config
from touchctl.recognizer import Event, Frame, Recognizer

DT = 1 / 60


def line(a, b, n):
    """n points from a to b inclusive."""
    return [(a[0] + (b[0] - a[0]) * i / (n - 1), a[1] + (b[1] - a[1]) * i / (n - 1))
            for i in range(n)]


def run(rec, tracks, t0=0.0, moves=False):
    """tracks: {slot: [(x, y) | None per frame]}; a trailing empty frame lifts everyone.
    Returns (events, time of last frame). Pointer `move` events are dropped unless moves=True."""
    n = max(len(v) for v in tracks.values())
    events = []
    for i in range(n + 1):
        pts = {s: tr[i] for s, tr in tracks.items() if i < len(tr) and tr[i] is not None}
        events += rec.feed(Frame(t0 + i * DT, pts))
    if not moves:
        events = [e for e in events if e.kind not in ("move", "idle")]
    return events, t0 + n * DT


def kinds(events):
    return [e.kind for e in events]


class RecognizerTest(unittest.TestCase):
    def rec(self, **kw):
        kw.setdefault("kinetic", False)
        return Recognizer(Config(**kw))

    def test_tap_emits_click(self):
        ev, _ = run(self.rec(), {0: [(100, 100)] * 5})
        self.assertEqual(ev, [Event("click", x=100, y=100)])

    def test_two_finger_tap_emits_tap_not_click(self):
        ev, _ = run(self.rec(), {0: [(100, 100)] * 5, 1: [(300, 100)] * 5})
        self.assertEqual([(e.kind, e.fingers) for e in ev], [("tap", 2)])

    def test_one_finger_drag_scrolls_when_mode_1(self):
        ev, _ = run(self.rec(scroll_fingers=1), {0: line((100, 500), (100, 300), 21)})
        self.assertEqual(set(kinds(ev)), {"scroll"})
        self.assertTrue(150 < sum(e.dy for e in ev) <= 200)  # natural: finger up = scroll down
        self.assertEqual(sum(e.dx for e in ev), 0)

    def test_natural_scroll_off_flips_sign(self):
        ev, _ = run(self.rec(scroll_fingers=1, natural_scroll=False),
                    {0: line((100, 500), (100, 300), 21)})
        self.assertTrue(sum(e.dy for e in ev) < -150)

    def test_one_finger_drag_is_mouse_drag_when_mode_2(self):
        ev, _ = run(self.rec(scroll_fingers=2), {0: line((100, 500), (300, 500), 21)}, moves=True)
        ks = kinds(ev)
        self.assertNotIn("scroll", ks)
        self.assertEqual(ks[:2], ["move", "press"])
        self.assertEqual((ev[1].x, ev[1].y), (100, 500))      # press where finger landed
        self.assertEqual(ks[-2:], ["release", "idle"])
        self.assertEqual((ev[-2].x, ev[-2].y), (300, 500))
        self.assertEqual(ks.count("press"), 1)

    def test_two_finger_drag_scrolls_when_mode_2(self):
        ev, _ = run(self.rec(scroll_fingers=2),
                    {0: line((100, 500), (100, 300), 21), 1: line((300, 500), (300, 300), 21)})
        self.assertEqual(set(kinds(ev)), {"scroll"})
        self.assertTrue(sum(e.dy for e in ev) > 150)

    def test_pinch_out_repeats_with_steps(self):
        ev, _ = run(self.rec(), {0: line((400, 500), (200, 500), 30),
                                 1: line((600, 500), (800, 500), 30)})
        self.assertEqual(set(kinds(ev)), {"pinch_out"})
        self.assertEqual([e.step for e in ev], list(range(len(ev))))
        self.assertGreaterEqual(len(ev), 5)
        self.assertTrue(all(e.fingers == 2 for e in ev))

    def test_pinch_in_kind(self):
        ev, _ = run(self.rec(), {0: line((200, 500), (400, 500), 30),
                                 1: line((800, 500), (600, 500), 30)})
        self.assertEqual(set(kinds(ev)), {"pinch_in"})

    def test_longpress_fires_once_after_500ms_and_suppresses_click(self):
        ev, _ = run(self.rec(), {0: [(100, 100)] * 45})  # 0.75 s
        self.assertEqual(kinds(ev), ["longpress"])
        self.assertEqual((ev[0].x, ev[0].y, ev[0].fingers), (100, 100, 1))

    def test_longpress_not_before_delay(self):
        r = self.rec()
        self.assertEqual(r.feed(Frame(0.0, {0: (10, 10)})), [])
        self.assertEqual(r.tick(0.49), [])
        self.assertEqual(kinds(r.tick(0.51)), ["longpress"])
        self.assertEqual(r.tick(0.9), [])

    def test_longpress_cancelled_by_movement(self):
        ev, _ = run(self.rec(scroll_fingers=1),
                    {0: line((100, 100), (200, 100), 10) + [(200, 100)] * 40})
        self.assertNotIn("longpress", kinds(ev))

    def test_three_finger_swipes(self):
        for sx, ex, want in ((800, 400, "swipe_left"), (400, 800, "swipe_right")):
            ev, _ = run(self.rec(), {s: line((sx, 400 + s * 50), (ex, 400 + s * 50), 15)
                                     for s in range(3)})
            self.assertEqual([(e.kind, e.fingers) for e in ev], [(want, 3)])

    def test_short_three_finger_move_is_not_a_swipe(self):
        ev, _ = run(self.rec(), {s: line((500, 400 + s * 50), (530, 400 + s * 50), 10)
                                 for s in range(3)})
        self.assertEqual(ev, [])

    def test_finger_count_change_midscroll_no_jump(self):
        up = lambda x, y0, n: [(x, y0 - 2 * i) for i in range(n)]
        t0 = up(100, 600, 50)                       # finger 0 moves the whole time
        t1 = up(300, 600, 30) + [None] * 20         # finger 1 lifts at frame 30
        t2 = [None] * 36 + up(700, 100, 14)         # finger 2 lands far away at frame 36
        ev, _ = run(self.rec(scroll_fingers=2), {0: t0, 1: t1, 2: t2})
        self.assertEqual(set(kinds(ev)), {"scroll"})
        self.assertLessEqual(max(abs(e.dy) for e in ev), 2.0 + 1e-6)
        self.assertGreater(len(ev), 28)  # >22 events can only occur if scrolling resumed after the swap

    def test_kinetic_decays_to_stop(self):
        r = self.rec(scroll_fingers=1, kinetic=True)
        _, t = run(r, {0: line((100, 800), (100, 650), 16)})  # 600 px/s
        total, n_calls, last = 0.0, 0, []
        while n_calls < 1200:
            t += DT
            n_calls += 1
            ev = r.tick(t)
            if not ev:
                break
            last.append(sum(e.dy for e in ev))
            total += last[-1]
        self.assertLess(n_calls, 1200)
        self.assertGreater(total, 100)
        self.assertGreater(last[0], last[-1])  # decaying

    def test_kinetic_off_emits_nothing_after_lift(self):
        r = self.rec(scroll_fingers=1, kinetic=False)
        _, t = run(r, {0: line((100, 800), (100, 650), 16)})
        self.assertEqual(r.tick(t + DT), [])

    def test_pause_before_lift_means_no_kinetic(self):
        r = self.rec(scroll_fingers=1, kinetic=True)
        tr = line((100, 800), (100, 650), 16) + [(100, 650)] * 20  # rests 0.33 s
        _, t = run(r, {0: tr})
        self.assertEqual(r.tick(t + DT), [])


    def test_three_finger_tap_with_staggered_lift_is_a_tap_not_a_swipe(self):
        ev, _ = run(self.rec(), {0: [(400, 500)] * 6, 1: [(515, 500)] * 5, 2: [(630, 500)] * 4})
        self.assertEqual([(e.kind, e.fingers) for e in ev], [("tap", 3)])

    def test_swipe_survives_staggered_lift(self):
        ev, _ = run(self.rec(), {0: line((800, 400), (400, 400), 15),
                                 1: line((800, 450), (400, 450), 14),
                                 2: line((800, 500), (400, 500), 13)})
        self.assertEqual([(e.kind, e.fingers) for e in ev], [("swipe_left", 3)])

    def test_two_finger_flick_with_staggered_lift_still_flings(self):
        r = self.rec(scroll_fingers=2, kinetic=True)
        _, t = run(r, {0: line((100, 800), (100, 650), 16), 1: line((300, 800), (300, 650), 16)[:15]})
        self.assertTrue(r.tick(t + DT))

    def test_tap_that_stops_a_fling_does_not_click(self):
        r = self.rec(scroll_fingers=1, kinetic=True)
        _, t = run(r, {0: line((100, 800), (100, 650), 16)})
        self.assertTrue(r.tick(t + DT))  # flinging
        ev, _ = run(r, {0: [(200, 200)] * 5}, t0=t + 2 * DT)
        self.assertEqual([e for e in ev if e.kind == "click"], [])

    def test_two_and_three_finger_longpress(self):
        for n in (2, 3):
            ev, _ = run(self.rec(), {s: [(100 + 150 * s, 300)] * 45 for s in range(n)})
            self.assertEqual([(e.kind, e.fingers) for e in ev], [("longpress", n)])

    def test_three_finger_quick_tap(self):
        ev, _ = run(self.rec(), {s: [(100 + 150 * s, 300)] * 5 for s in range(3)})
        self.assertEqual([(e.kind, e.fingers) for e in ev], [("tap", 3)])


    def test_tap_position_is_the_settled_touch_not_the_lift_sample(self):
        # land, settle, then the fingertip rolls off: the click belongs where the finger rested
        track = [(100, 100)] + [(106, 103)] * 8 + [(110, 108)]
        ev, _ = run(self.rec(), {0: track})
        self.assertEqual([e.kind for e in ev], ["click"])
        self.assertAlmostEqual(ev[0].x, 106, delta=1)
        self.assertAlmostEqual(ev[0].y, 103, delta=1)

    def test_single_frame_touch_blip_is_ignored(self):
        ev, _ = run(self.rec(), {0: [(500, 300)]})
        self.assertEqual(ev, [])

    def test_scroll_and_pinch_first_move_the_pointer_to_the_fingers(self):
        ev, _ = run(self.rec(scroll_fingers=1), {0: line((100, 500), (100, 300), 21)}, moves=True)
        self.assertEqual((ev[0].kind, ev[0].x, ev[0].y), ("move", 100, 500))
        self.assertEqual(kinds(ev).count("move"), 1)
        ev, _ = run(self.rec(scroll_fingers=2), {0: line((100, 500), (100, 300), 21),
                                                 1: line((300, 500), (300, 300), 21)}, moves=True)
        self.assertEqual((ev[0].kind, ev[0].x, ev[0].y), ("move", 200, 500))
        ev, _ = run(self.rec(), {0: line((400, 500), (200, 500), 30), 1: line((600, 500), (800, 500), 30)},
                    moves=True)
        self.assertEqual((ev[0].kind, ev[0].x, ev[0].y), ("move", 500, 500))

    def fling_total(self, tick_dt):
        r = self.rec(scroll_fingers=1, kinetic=True)
        _, t = run(r, {0: line((100, 800), (100, 650), 16)})
        total = 0.0
        for _ in range(100000):
            t += tick_dt
            ev = r.tick(t)
            if not ev:
                break
            total += sum(e.dy for e in ev)
        return total

    def test_fling_distance_does_not_depend_on_tick_rate(self):
        fast, slow = self.fling_total(0.008), self.fling_total(0.05)
        self.assertGreater(fast, 100)
        self.assertAlmostEqual(slow / fast, 1.0, delta=0.03)

    def test_fling_has_no_long_slow_tail(self):
        r = self.rec(scroll_fingers=1, kinetic=True)
        _, t = run(r, {0: line((100, 800), (100, 650), 16)})
        n = 0
        while r.tick(t + 0.008 * (n + 1)) and n < 100000:
            n += 1
        self.assertLess(n * 0.008, 1.6)  # seconds of coasting from a 600 px/s flick

    def test_next_tick_schedule(self):
        r = self.rec(scroll_fingers=1, kinetic=True)
        self.assertIsNone(r.next_tick(0.0))
        r.feed(Frame(0.0, {0: (10, 10)}))                     # long-press pending
        self.assertAlmostEqual(r.next_tick(0.1), 0.05)       # far off: don't spin
        self.assertAlmostEqual(r.next_tick(0.49), 0.01, places=3)
        r2 = self.rec(scroll_fingers=1, kinetic=True)
        _, t = run(r2, {0: line((100, 800), (100, 650), 16)})
        self.assertLessEqual(r2.next_tick(t), 0.01)          # coasting: ~120 Hz


    def test_idle_marks_the_end_of_a_touch_and_waits_for_a_fling(self):
        r = self.rec(scroll_fingers=1, kinetic=False)
        ev, _ = run(r, {0: [(100, 100)] * 5}, moves=True)
        self.assertEqual(kinds(ev), ["click", "idle"])
        r = self.rec(scroll_fingers=1, kinetic=True)
        ev, t = run(r, {0: line((100, 800), (100, 650), 16)}, moves=True)
        self.assertNotIn("idle", kinds(ev))            # still coasting
        last = []
        while True:
            t += 0.008
            step = r.tick(t)
            if not step:
                break
            last = step
        self.assertEqual(last[-1].kind, "idle")        # the fling's final step ends the touch


if __name__ == "__main__":
    unittest.main()


class DrawModeTest(unittest.TestCase):
    def test_one_finger_draws_even_when_scroll_is_one_finger(self):
        r = Recognizer(Config(scroll_fingers=1, draw_mode=True))
        ev, _ = run(r, {0: line((100, 500), (140, 500), 21)}, moves=True)
        kinds = [e.kind for e in ev]
        self.assertIn("press", kinds)
        self.assertNotIn("scroll", kinds)
        self.assertEqual(kinds.count("release"), 1)

    def test_short_stroke_starts_after_a_few_px(self):
        r = Recognizer(Config(draw_mode=True))
        ev, _ = run(r, {0: line((100, 500), (108, 500), 9)}, moves=True)
        self.assertIn("press", [e.kind for e in ev])

    def test_hold_does_not_right_click(self):
        r = Recognizer(Config(draw_mode=True))
        r.feed(Frame(0.0, {0: (100, 100)}))
        self.assertEqual(r.tick(2.0), [])
        self.assertIsNone(r.next_tick(2.0))



class HoldDragTest(unittest.TestCase):
    """One-finger scroll mode: hold then drag selects; drag from a titlebar drags at once."""

    def rec(self, zone=None, **kw):
        return Recognizer(Config(scroll_fingers=1, kinetic=False, **kw), zone)

    def test_hold_then_drag_presses_where_the_finger_rested_and_releases(self):
        track = [(100, 100)] * 40 + line((100, 100), (300, 100), 20)  # 0.67 s still, then drags
        ev, _ = run(self.rec(), {0: track}, moves=True)
        k = kinds(ev)
        self.assertNotIn("scroll", k)
        self.assertNotIn("longpress", k)
        self.assertEqual(k.count("press"), 1)
        self.assertEqual(k.count("release"), 1)
        press = next(e for e in ev if e.kind == "press")
        self.assertEqual((press.x, press.y), (100, 100))

    def test_hold_then_lift_right_clicks_on_release_not_before(self):
        r = self.rec()
        r.feed(Frame(0.0, {0: (50, 60)}))
        self.assertEqual(r.tick(0.6), [])  # armed, nothing yet
        ev = r.feed(Frame(0.7, {}))
        self.assertEqual([(e.kind, e.x, e.y, e.fingers) for e in ev if e.kind != "idle"],
                         [("longpress", 50, 60, 1)])

    def test_quick_drag_still_scrolls(self):
        ev, _ = run(self.rec(), {0: line((100, 500), (100, 300), 21)})
        self.assertIn("scroll", kinds(ev))
        self.assertNotIn("press", kinds(ev))

    def test_drag_from_titlebar_moves_the_window_at_once(self):
        zone = lambda p: p[1] < 30
        ev, _ = run(self.rec(zone), {0: line((100, 10), (100, 200), 21)}, moves=True)
        k = kinds(ev)
        self.assertEqual((k.count("press"), k.count("release")), (1, 1))
        self.assertNotIn("scroll", k)

    def test_drag_outside_the_zone_scrolls(self):
        ev, _ = run(self.rec(lambda p: False), {0: line((100, 500), (100, 300), 21)})
        self.assertIn("scroll", kinds(ev))

    def test_second_finger_during_hold_cancels_the_pending_right_click(self):
        r = self.rec()
        r.feed(Frame(0.0, {0: (10, 10)}))
        r.tick(0.6)
        ev = r.feed(Frame(0.7, {0: (10, 10), 1: (200, 200)}))
        ev += r.feed(Frame(0.75, {}))
        self.assertNotIn("longpress", kinds(ev))
