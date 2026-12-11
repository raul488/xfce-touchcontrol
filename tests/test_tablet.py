import os
import tempfile
import unittest
from touchctl import tablet

USER_CSS = "window { background: red; }\n"
PANEL = ("xfce4-panel", "/panels/panel-1/size")


class FakeXfconf:
    def __init__(self, props):
        self.props, self.calls = dict(props), []

    def __call__(self, args):
        self.calls.append(args)
        key = (args[1], args[3])
        if key not in self.props:
            return None
        if "-s" in args:
            self.props[key] = args[args.index("-s") + 1]
            return ""
        return self.props[key]


class TabletTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.css = os.path.join(self.dir.name, "gtk-3.0", "gtk.css")
        self.backup = os.path.join(self.dir.name, "backup.json")

    def tearDown(self):
        self.dir.cleanup()

    def read_css(self):
        with open(self.css) as f:
            return f.read()

    def write_css(self, text):
        os.makedirs(os.path.dirname(self.css), exist_ok=True)
        with open(self.css, "w") as f:
            f.write(text)

    def enable(self, x):
        return tablet.enable(xfconf=x, css_path=self.css, backup_path=self.backup, osk=lambda: None)

    def disable(self, x):
        return tablet.disable(xfconf=x, css_path=self.css, backup_path=self.backup)

    def test_apply_css_idempotent(self):
        once = tablet.apply_css(USER_CSS)
        self.assertEqual(tablet.apply_css(once), once)
        self.assertEqual(once.count(tablet.CSS_BEGIN), 1)

    def test_remove_css_keeps_user_rules(self):
        self.assertEqual(tablet.remove_css(tablet.apply_css(USER_CSS)), USER_CSS)
        self.assertEqual(tablet.remove_css(tablet.apply_css("")), "")

    def test_disable_when_never_enabled_is_noop(self):
        self.write_css(USER_CSS)
        x = FakeXfconf({PANEL: "39"})
        self.disable(x)
        self.assertEqual(self.read_css(), USER_CSS)
        self.assertEqual(x.props[PANEL], "39")
        self.assertEqual(x.calls, [])

    def test_enable_twice_keeps_original_backup(self):
        x = FakeXfconf({PANEL: "39"})
        self.enable(x)
        self.assertEqual(x.props[PANEL], str(tablet.PANEL_SIZE))
        self.enable(x)
        self.disable(x)
        self.assertEqual(x.props[PANEL], "39")  # not the tablet value

    def test_enable_disable_roundtrip_restores_css_and_panel(self):
        self.write_css(USER_CSS)
        x = FakeXfconf({PANEL: "39"})
        self.enable(x)
        self.assertIn(tablet.CSS_BEGIN, self.read_css())
        self.assertIn(USER_CSS, self.read_css())
        self.disable(x)
        self.assertEqual(self.read_css(), USER_CSS)
        self.assertEqual(x.props[PANEL], "39")
        self.assertFalse(os.path.exists(self.backup))

    def test_disable_removes_css_file_we_created(self):
        x = FakeXfconf({PANEL: "39"})
        self.enable(x)
        self.disable(x)
        self.assertEqual(self.read_css(), "")

    def test_missing_xfconf_property_warns_not_raises(self):
        warnings = self.enable(FakeXfconf({}))
        self.assertTrue(any("panel" in w.lower() for w in warnings))
        self.assertIn(tablet.CSS_BEGIN, self.read_css())  # CSS part still applied

    def test_toggle_osk_without_any_keyboard_explains(self):
        msg = tablet.toggle_osk(which=lambda n: None)
        self.assertIn("onboard", msg)


if __name__ == "__main__":
    unittest.main()
