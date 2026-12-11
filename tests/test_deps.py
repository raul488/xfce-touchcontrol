import io
import sys
import unittest
from touchctl import deps


def have(*names):
    return lambda n: "/usr/bin/" + n if n in names else None


ALL = lambda n: "/usr/bin/" + n


class FakeProc:
    def __init__(self, lines, rc):
        self.stdout, self.rc = io.StringIO("".join(lines)), rc

    def wait(self):
        return self.rc


class DepsTest(unittest.TestCase):
    def check(self, **kw):
        kw.setdefault("which", ALL)
        kw.setdefault("import_ok", lambda n: True)
        kw.setdefault("access", lambda: (True, ""))
        return {d.id: d for d in deps.check_all(**kw)}

    def test_check_reports_missing_evdev(self):
        r = self.check(import_ok=lambda n: False)
        self.assertFalse(r["evdev"].ok)
        self.assertTrue(r["xdotool"].ok)
        self.assertTrue(r["osk"].optional)

    def test_check_reports_device_access_detail(self):
        r = self.check(access=lambda: (False, "cannot read /dev/input"))
        self.assertFalse(r["device-access"].ok)
        self.assertIn("/dev/input", r["device-access"].detail)

    def test_plan_pip_for_evdev_when_no_distro_package_manager(self):
        p = deps.install_plan("evdev", which=have("pkexec"))
        self.assertEqual(p.argv[:5], [sys.executable, "-m", "pip", "install", "--user"])
        self.assertEqual((p.argv[-1], p.needs_root), ("evdev", False))

    def test_plan_sbopkg_for_xdotool(self):
        p = deps.install_plan("xdotool", which=have("sbopkg", "pkexec"))
        self.assertEqual(p.argv, ["pkexec", "sbopkg", "-B", "-k", "-e", "stop", "-i", "xdotool"])
        self.assertTrue(p.needs_root)

    def test_plan_slackpkg_for_xfconf(self):
        p = deps.install_plan("xfconf", which=have("slackpkg", "pkexec"))
        self.assertEqual(p.argv[:2], ["pkexec", "slackpkg"])
        self.assertEqual(p.argv[-1], "xfconf")

    def test_plan_device_access(self):
        p = deps.install_plan("device-access", which=ALL, user="raul", group=lambda n: "missing",
                              probe=lambda: (["input", "plugdev"], False))
        self.assertEqual(p.argv, ["pkexec", "usermod", "-aG", "input,plugdev", "raul"])
        self.assertIn("log out", p.note.lower())

    def test_plan_none_without_package_manager_returns_manual_hint(self):
        self.assertIsNone(deps.install_plan("xdotool", which=lambda n: None))
        self.assertIsNone(deps.install_plan("xdotool", which=have("sbopkg")))  # no pkexec
        self.assertIn("xdotool", deps.manual_hint("xdotool"))
        self.assertIn("SlackBuilds", deps.manual_hint("xdotool"))

    def test_run_plan_streams_output_and_succeeds(self):
        got = []
        ok, msg = deps.run_plan(deps.Plan(["x"], False), got.append,
                                popen=lambda *a, **k: FakeProc(["a\n", "b\n"], 0))
        self.assertTrue(ok)
        self.assertEqual(got, ["a\n", "b\n"])

    def test_run_plan_cancelled_pkexec_returns_false_with_message(self):
        ok, msg = deps.run_plan(deps.Plan(["pkexec", "x"], True), lambda s: None,
                                popen=lambda *a, **k: FakeProc([], 126))
        self.assertFalse(ok)
        self.assertIn("cancel", msg.lower())

    def test_run_plan_failure_reports_exit_status(self):
        ok, msg = deps.run_plan(deps.Plan(["x"], False), lambda s: None,
                                popen=lambda *a, **k: FakeProc([], 3))
        self.assertEqual((ok, "3" in msg), (False, True))

    def test_run_plan_missing_binary_returns_false(self):
        def boom(*a, **k):
            raise FileNotFoundError()
        ok, msg = deps.run_plan(deps.Plan(["nope"], False), lambda s: None, popen=boom)
        self.assertFalse(ok)
        self.assertIn("nope", msg)

    def test_dep_not_marked_ok_after_failed_install(self):
        deps.run_plan(deps.Plan(["x"], False), lambda s: None, popen=lambda *a, **k: FakeProc([], 1))
        self.assertFalse(self.check(import_ok=lambda n: False)["evdev"].ok)


    def test_run_plan_survives_non_utf8_output(self):
        got = []
        ok, msg = deps.run_plan(deps.Plan(["sh", "-c", "printf 'ok\\377\\n'"], False), got.append)
        self.assertTrue(ok, msg)
        self.assertTrue(got and got[0].startswith("ok"))


    def test_group_state_distinguishes_ok_stale_and_missing(self):
        class G:
            def __init__(self, gid, members): self.gr_gid, self.gr_mem = gid, members
        db = {"input": G(71, ["raul"]), "other": G(5, [])}
        gg = lambda name: db[name] if name in db else (_ for _ in ()).throw(KeyError(name))
        self.assertEqual(deps.group_state("input", "raul", gg, lambda: [71, 10]), "ok")
        self.assertEqual(deps.group_state("input", "raul", gg, lambda: [10]), "stale")
        self.assertEqual(deps.group_state("other", "raul", gg, lambda: [10]), "missing")
        self.assertEqual(deps.group_state("nogroup", "raul", gg, lambda: []), "missing")


    def test_stale_group_has_no_install_plan_and_a_relogin_hint(self):
        stale = lambda n: "stale"
        self.assertIsNone(deps.install_plan("device-access", which=ALL, group=stale))
        self.assertIn("log in again", deps.manual_hint("device-access", group=stale).lower())
        self.assertIn("usermod", deps.manual_hint("device-access", group=lambda n: "missing"))


    def test_package_manager_detected_from_installed_tools(self):
        self.assertEqual(deps.package_manager(have("apt-get")), "apt")
        self.assertEqual(deps.package_manager(have("dnf")), "dnf")
        self.assertEqual(deps.package_manager(have("pacman")), "pacman")
        self.assertEqual(deps.package_manager(have("zypper")), "zypper")
        self.assertEqual(deps.package_manager(have("apk")), "apk")
        self.assertEqual(deps.package_manager(have("xbps-install")), "xbps")
        self.assertEqual(deps.package_manager(have("sbopkg")), "slackware")
        self.assertIsNone(deps.package_manager(have()))

    def test_install_plans_use_each_distros_own_tool_and_package_names(self):
        cases = {
            "apt-get": (["pkexec", "apt-get", "install", "-y", "python3-evdev"], "evdev"),
            "dnf": (["pkexec", "dnf", "install", "-y", "python3-evdev"], "evdev"),
            "pacman": (["pkexec", "pacman", "-S", "--noconfirm", "--needed", "python-evdev"], "evdev"),
            "zypper": (["pkexec", "zypper", "--non-interactive", "install", "python3-evdev"], "evdev"),
            "apk": (["pkexec", "apk", "add", "py3-evdev"], "evdev"),
            "xbps-install": (["pkexec", "xbps-install", "-y", "python3-evdev"], "evdev"),
        }
        for tool, (argv, dep) in cases.items():
            p = deps.install_plan(dep, which=have(tool, "pkexec"))
            self.assertEqual(p.argv, argv, tool)
            self.assertTrue(p.needs_root)
        p = deps.install_plan("xdotool", which=have("pacman", "pkexec"))
        self.assertEqual(p.argv[-1], "xdotool")
        p = deps.install_plan("osk", which=have("apt-get", "pkexec"))
        self.assertEqual(p.argv[-1], "onboard")

    def test_slackware_installs_florence_since_onboard_is_not_on_sbo(self):
        p = deps.install_plan("osk", which=have("sbopkg", "pkexec"))
        self.assertEqual(p.argv[-1], "florence")

    def test_any_known_keyboard_satisfies_the_osk_check(self):
        r = {d.id: d for d in deps.check_all(which=have("florence"), access=lambda: (True, ""))}
        self.assertTrue(r["osk"].ok)

    def test_distro_package_needs_pkexec(self):
        self.assertIsNone(deps.install_plan("evdev", which=have("apt-get")))

    def test_device_groups_come_from_the_actual_device_files(self):
        import stat as st

        class S:
            def __init__(self, mode, gid): self.st_mode, self.st_gid = mode, gid

        class G:
            def __init__(self, name): self.gr_name = name

        files = {"/dev/input/event0": S(st.S_IFCHR | 0o660, 71), "/dev/uinput": S(st.S_IFCHR | 0o660, 83)}
        names = {71: "input", 83: "plugdev"}
        kw = dict(stat=lambda p: files[p], glob_=lambda pat: ["/dev/input/event0"],
                  access=lambda p, m: False, getgrgid=lambda gid: G(names[gid]),
                  exists=lambda p: True)
        self.assertEqual(deps.device_needs(**kw), (["input", "plugdev"], False))
        files["/dev/uinput"] = S(st.S_IFCHR | 0o600, 0)           # root-only: needs a udev rule
        self.assertEqual(deps.device_needs(**kw), (["input"], True))
        kw["exists"] = lambda p: p != "/dev/uinput"                 # module not loaded
        self.assertEqual(deps.device_needs(**kw)[1], True)
        kw["access"] = lambda p, m: True                            # everything already accessible
        kw["exists"] = lambda p: True
        self.assertEqual(deps.device_needs(**kw), ([], False))

    def test_uinput_rule_plan_loads_module_and_writes_udev_rule(self):
        p = deps.install_plan("device-access", which=ALL, user="raul", group=lambda n: "missing",
                              probe=lambda: (["input"], True))
        self.assertEqual(p.argv[:3], ["pkexec", "sh", "-c"])
        script = p.argv[3]
        for part in ("modprobe uinput", "/etc/udev/rules.d/", 'KERNEL=="uinput"', "udevadm", "usermod -aG input raul"):
            self.assertIn(part, script)

    def test_group_membership_is_per_group_and_stale_means_relogin_only(self):
        probe = lambda: (["input", "plugdev"], False)
        states = {"input": "ok", "plugdev": "stale"}
        self.assertIsNone(deps.install_plan("device-access", which=ALL, group=states.get, probe=probe))
        states = {"input": "ok", "plugdev": "missing"}
        p = deps.install_plan("device-access", which=ALL, user="raul", group=states.get, probe=probe)
        self.assertEqual(p.argv[-2:], ["plugdev", "raul"])


if __name__ == "__main__":
    unittest.main()
