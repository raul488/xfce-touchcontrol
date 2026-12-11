import unittest
from touchctl.actions import CLICK_SETTLE, Dispatcher, parse_combo
from touchctl.config import Config, Gesture
from touchctl.recognizer import Event


class FakeOut:
    def __init__(self):
        self.calls = []

    def move(self, x, y): self.calls.append(("move", x, y))
    def button(self, n, down): self.calls.append(("button", n, down))
    def wheel(self, n, ctrl=False): self.calls.append(("wheel", n, ctrl))
    def scroll(self, dx, dy): self.calls.append(("scroll", dx, dy))
    def key_combo(self, spec): self.calls.append(("key", spec))
    def release_all(self): self.calls.append(("release_all",))


class DispatcherTest(unittest.TestCase):
    def make(self, gestures=None, pointer=None, **cfg_kw):
        self.out, self.ran = FakeOut(), []
        cfg = Config(**cfg_kw) if gestures is None else Config(gestures=gestures, **cfg_kw)
        return Dispatcher(cfg, self.out, run=lambda argv, **kw: self.ran.append(argv),
                          sleep=lambda s: self.out.calls.append(("sleep", s)), pointer=pointer)

    def test_scroll_is_fine_grained_and_loses_no_remainder(self):
        d = self.make()
        d.handle(Event("scroll", dy=10.5))   # 3 units/px: 31.5 -> 31, carry 0.5
        d.handle(Event("scroll", dy=10.5))   # 31.5 + 0.5 -> 32
        self.assertEqual(self.out.calls, [("scroll", 0, 31), ("scroll", 0, 32)])

    def test_scroll_notch_is_120_units_and_horizontal_works(self):
        d = self.make()
        d.handle(Event("scroll", dx=-80, dy=-40))
        self.assertEqual(self.out.calls, [("scroll", -240, -120)])

    def test_sub_unit_scroll_emits_nothing_until_it_adds_up(self):
        d = self.make()
        d.handle(Event("scroll", dy=0.1))
        self.assertEqual(self.out.calls, [])

    def test_pointer_events(self):
        d = self.make()
        d.handle(Event("click", x=5, y=6))
        self.assertEqual(self.out.calls, [("move", 5, 6), ("sleep", CLICK_SETTLE),
                                          ("button", 1, True), ("button", 1, False)])

    def test_pinch_out_zooms_every_step(self):
        d = self.make()
        for s in range(3):
            d.handle(Event("pinch_out", fingers=2, step=s))
        d.handle(Event("pinch_in", fingers=2, step=3))
        self.assertEqual(self.out.calls, [("wheel", -1, True)] * 3 + [("wheel", 1, True)])

    def test_custom_key_fires_once_per_gesture(self):
        d = self.make([Gesture("pinch_out", 2, "key", "ctrl+plus")])
        for s in range(3):
            d.handle(Event("pinch_out", fingers=2, step=s))
        self.assertEqual(self.out.calls, [("key", "ctrl+plus")])

    def test_command_uses_argv_not_shell(self):
        d = self.make([Gesture("tap", 2, "command", "echo hi; rm x")])
        d.handle(Event("tap", fingers=2))
        self.assertEqual(self.ran, [["echo", "hi;", "rm", "x"]])

    def test_workspace_builtin(self):
        d = self.make()
        d.handle(Event("swipe_left", fingers=3))
        d.handle(Event("swipe_right", fingers=3))
        self.assertEqual(self.out.calls, [("key", "ctrl+alt+Right"), ("key", "ctrl+alt+Left")])

    def test_unmatched_gesture_ignored(self):
        d = self.make()
        d.handle(Event("swipe_up", fingers=4))
        d.handle(Event("swipe_left", fingers=2))
        self.assertEqual(self.out.calls + self.ran, [])

    def test_right_click_uses_event_position(self):
        d = self.make()
        d.handle(Event("longpress", x=40, y=50, fingers=1))
        self.assertEqual(self.out.calls, [("move", 40, 50), ("sleep", CLICK_SETTLE),
                                          ("button", 3, True), ("button", 3, False)])

    def test_bad_key_combo_is_logged_not_raised(self):
        d = self.make([Gesture("tap", 2, "key", "ctrl+bogus")])
        with self.assertLogs(level="WARNING"):
            d.handle(Event("tap", fingers=2))

    def test_parse_combo(self):
        self.assertEqual(parse_combo("Ctrl+Alt+Right"), ["KEY_LEFTCTRL", "KEY_LEFTALT", "KEY_RIGHT"])
        self.assertEqual(parse_combo("super+F4"), ["KEY_LEFTMETA", "KEY_F4"])
        for bad in ("", "ctrl+", "nope", "ctrl+bogus"):
            with self.assertRaises(ValueError, msg=bad):
                parse_combo(bad)


    def pointer_script(self, *positions):
        it = iter(positions)
        return lambda: next(it)

    def test_cursor_returns_home_after_a_tap(self):
        d = self.make(pointer=self.pointer_script((500, 400), (10, 20)))  # home, then "where we left it"
        d.handle(Event("click", x=10, y=20))
        d.handle(Event("idle"))
        self.assertEqual(self.out.calls[0], ("move", 10, 20))
        self.assertEqual(self.out.calls[-1], ("move", 500, 400))

    def test_cursor_is_not_yanked_back_if_the_user_moved_the_mouse(self):
        d = self.make(pointer=self.pointer_script((500, 400), (300, 300)))
        d.handle(Event("click", x=10, y=20))
        n = len(self.out.calls)
        d.handle(Event("idle"))
        self.assertEqual(len(self.out.calls), n)

    def test_cursor_home_is_saved_once_per_touch_and_restored_once(self):
        queried = []
        script = self.pointer_script((500, 400), (10, 20))

        def pointer():
            queried.append(1)
            return script()

        d = self.make(pointer=pointer)
        d.handle(Event("move", x=10, y=20))      # scroll start
        d.handle(Event("scroll", dy=40))
        d.handle(Event("click", x=10, y=20))     # a second pointer move in the same touch
        d.handle(Event("idle"))
        self.assertEqual(len(queried), 2)        # one at the start, one before restoring
        self.assertEqual([c for c in self.out.calls if c[0] == "move"].count(("move", 500, 400)), 1)

    def test_keep_cursor_off_never_queries_or_restores(self):
        d = self.make(pointer=lambda: self.fail("pointer queried"), keep_cursor=False)
        d.handle(Event("click", x=10, y=20))
        d.handle(Event("idle"))
        self.assertEqual([c for c in self.out.calls if c[0] == "move"], [("move", 10, 20)])


if __name__ == "__main__":
    unittest.main()
