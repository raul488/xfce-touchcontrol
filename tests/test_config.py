import json, os, tempfile, unittest
from touchctl import config
from touchctl.config import Config, Gesture


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sub", "config.json")

    def tearDown(self):
        self.dir.cleanup()

    def write(self, text):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w") as f:
            f.write(text)

    def test_defaults_when_missing(self):
        c = config.load(self.path)
        self.assertEqual(c.scroll_fingers, 2)
        self.assertEqual(c.longpress_ms, 500)
        self.assertEqual(c.theme, "system")
        self.assertTrue(c.keep_cursor)
        kinds = {(g.kind, g.fingers, g.action) for g in c.gestures}
        self.assertIn(("swipe_left", 3, "workspace_next"), kinds)
        self.assertIn(("swipe_right", 3, "workspace_prev"), kinds)
        self.assertIn(("longpress", 1, "right_click"), kinds)

    def test_roundtrip_save_load(self):
        c = Config(scroll_fingers=1, theme="dark", paused=True)
        config.save(c, self.path)
        self.assertEqual(config.load(self.path), c)

    def test_corrupt_json_gives_defaults(self):
        self.write("{not json")
        self.assertEqual(config.load(self.path), Config())
        self.write("")
        self.assertEqual(config.load(self.path), Config())

    def test_invalid_values_fall_back_per_field(self):
        self.write(json.dumps({"scroll_fingers": 7, "longpress_ms": -5,
                               "theme": "pink", "kinetic": False}))
        c = config.load(self.path)
        self.assertEqual((c.scroll_fingers, c.longpress_ms, c.theme), (2, 500, "system"))
        self.assertFalse(c.kinetic)

    def test_invalid_gesture_dropped(self):
        good = {"kind": "tap", "fingers": 2, "action_type": "command", "action": "xterm"}
        self.write(json.dumps({"gestures": [
            good,
            {"kind": "tap", "fingers": 3, "action_type": "command", "action": "  "},
            {"kind": "wiggle", "fingers": 2, "action_type": "key", "action": "a"},
            {"kind": "tap", "fingers": 2, "action_type": "builtin", "action": "nope"},
        ]}))
        self.assertEqual(config.load(self.path).gestures, [Gesture(**good)])

    def test_user_gestures_replace_defaults(self):
        self.write(json.dumps({"gestures": []}))
        self.assertEqual(config.load(self.path).gestures, [])


    def test_unhashable_gesture_fields_do_not_crash(self):
        self.write(json.dumps({"gestures": [
            {"kind": ["tap"], "fingers": 2, "action_type": "key", "action": "a"},
            {"kind": "tap", "fingers": 2, "action_type": {}, "action": "a"}]}))
        self.assertEqual(config.load(self.path).gestures, [])

    def test_gestures_that_can_never_fire_are_rejected(self):
        def g(kind, n):
            return Gesture(kind, n, "key", "a")
        for bad in (g("swipe_left", 2), g("swipe_up", 1), g("pinch_in", 3), g("tap", 1), g("longpress", 6)):
            self.assertIsNotNone(config.gesture_error(bad), bad)
        for good in (g("swipe_left", 4), g("pinch_out", 2), g("tap", 3), g("longpress", 2), g("longpress", 1)):
            self.assertIsNone(config.gesture_error(good), good)


if __name__ == "__main__":
    unittest.main()
