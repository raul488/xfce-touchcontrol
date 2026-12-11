import unittest
from touchctl.config import Gesture
from touchctl.gui import validate_gesture


class ValidateTest(unittest.TestCase):
    def test_validate_rejects_empty_command(self):
        self.assertIsNotNone(validate_gesture(Gesture("tap", 2, "command", "   ")))

    def test_validate_rejects_unbalanced_quotes(self):
        self.assertIn("quote", validate_gesture(Gesture("tap", 2, "command", "echo 'hi")).lower())

    def test_validate_rejects_unknown_key_name(self):
        self.assertIn("bogus", validate_gesture(Gesture("tap", 2, "key", "ctrl+bogus")))

    def test_validate_accepts_builtin_key_combo_and_command(self):
        self.assertIsNone(validate_gesture(Gesture("swipe_up", 4, "builtin", "osk_toggle")))
        self.assertIsNone(validate_gesture(Gesture("tap", 3, "key", "ctrl+alt+Right")))
        self.assertIsNone(validate_gesture(Gesture("tap", 2, "command", "xfce4-terminal --hold")))

    def test_validate_rejects_bad_fingers_and_builtin(self):
        self.assertIsNotNone(validate_gesture(Gesture("tap", 9, "key", "a")))
        self.assertIsNotNone(validate_gesture(Gesture("tap", 2, "builtin", "nope")))


if __name__ == "__main__":
    unittest.main()
