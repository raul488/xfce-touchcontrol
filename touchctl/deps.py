"""Dependency checks and one-click installs, for the common Linux distributions."""
import getpass
import glob
import grp
import importlib.util
import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from . import tablet


@dataclass
class Dep:
    id: str
    label: str
    optional: bool
    ok: bool
    detail: str = ""


@dataclass
class Plan:
    argv: List[str]
    needs_root: bool
    note: str = ""

    def command_line(self) -> str:
        return " ".join(shlex.quote(a) for a in self.argv)


# id -> (label, optional, program to look for; None = Python module checked separately)
_PROGRAMS = {
    "xdotool": ("xdotool (screen size)", False, "xdotool"),
    "xfconf": ("xfconf-query (Xfce settings)", False, "xfconf-query"),
    "osk": ("On-screen keyboard", True, tablet.OSKS),
}

# package manager -> install command prefix (run through pkexec)
_INSTALL = {
    "apt": ["apt-get", "install", "-y"],
    "dnf": ["dnf", "install", "-y"],
    "pacman": ["pacman", "-S", "--noconfirm", "--needed"],
    "zypper": ["zypper", "--non-interactive", "install"],
    "apk": ["apk", "add"],
    "xbps": ["xbps-install", "-y"],
}
# detection order: the tool that identifies each manager
_MANAGERS = [("apt-get", "apt"), ("dnf", "dnf"), ("pacman", "pacman"), ("zypper", "zypper"),
             ("apk", "apk"), ("xbps-install", "xbps")]

# dependency id -> package manager -> package names
_PKGS = {
    "evdev": {"apt": "python3-evdev", "dnf": "python3-evdev", "pacman": "python-evdev",
              "zypper": "python3-evdev", "apk": "py3-evdev", "xbps": "python3-evdev"},
    "xdotool": {m: "xdotool" for m in _INSTALL},
    "xfconf": {m: "xfconf" for m in _INSTALL},
    "osk": {m: "onboard" for m in _INSTALL},
    "gtk": {"apt": "python3-gi gir1.2-gtk-3.0", "dnf": "python3-gobject gtk3",
            "pacman": "python-gobject gtk3", "zypper": "python3-gobject typelib-1_0-Gtk-3_0",
            "apk": "py3-gobject3 gtk+3.0", "xbps": "python3-gobject gtk+3"},
}
# Slackware has no single tool: (slackpkg package | SlackBuilds.org package)
_SLACK = {"xdotool": ("sbo", "xdotool"), "xfconf": ("slackpkg", "xfconf"),
          "osk": ("sbo", "florence"), "gtk": ("slackpkg", "pygobject3")}

RELOGIN = ("Afterwards log out of your desktop session and log in again (on a text-console login "
           "start also exit that login): groups only apply to a fresh login.")


def package_manager(which: Callable = shutil.which) -> Optional[str]:
    """apt/dnf/pacman/zypper/apk/xbps/slackware, from the tools that are installed."""
    for binary, name in _MANAGERS:
        if which(binary):
            return name
    return "slackware" if (which("slackpkg") or which("sbopkg")) else None


def group_state(name: str, user: Optional[str] = None, getgrnam: Callable = grp.getgrnam,
                getgroups: Callable = os.getgroups) -> str:
    """'ok': this login has the group. 'stale': the system lists us in it but this login
    predates that (needs a fresh login). 'missing': we are not in it."""
    try:
        g = getgrnam(name)
    except KeyError:
        return "missing"
    if g.gr_gid in getgroups():
        return "ok"
    return "stale" if (user or getpass.getuser()) in g.gr_mem else "missing"


def device_needs(stat: Callable = os.stat, glob_: Callable = glob.glob, access: Callable = os.access,
                 getgrgid: Callable = grp.getgrgid,
                 exists: Callable = os.path.exists) -> Tuple[List[str], bool]:
    """What it takes to use the touchscreen here, read from the real device files:
    (groups that grant access, whether /dev/uinput needs a udev rule / module). Empty = all fine."""
    groups: List[str] = []

    def add(path: str, bit: int) -> bool:
        st = stat(path)
        if st.st_gid and st.st_mode & bit:
            name = getgrgid(st.st_gid).gr_name
            if name not in groups:
                groups.append(name)
            return True
        return False

    events = glob_("/dev/input/event*")
    blocked = [p for p in events if not access(p, os.R_OK)]
    if blocked and not any([add(p, 0o040) for p in blocked]):
        groups.append("input")  # the near-universal default
    rule = False
    if not exists("/dev/uinput"):
        rule = True
    elif not access("/dev/uinput", os.W_OK):
        rule = not add("/dev/uinput", 0o020)
    return groups, rule


def event_group(**kw) -> str:
    """Group that owns the touchscreen's event device (usually 'input')."""
    return (device_needs(**kw)[0] or ["input"])[0]


def _device_access() -> Tuple[bool, str]:
    groups, rule = device_needs()
    if not groups and not rule:
        return True, ""
    problems = []
    states = {g: group_state(g) for g in groups}
    if any(v == "missing" for v in states.values()):
        problems.append("cannot read the touchscreen or write /dev/uinput: not in the %s group(s)"
                        % ", ".join("'%s'" % g for g, v in states.items() if v == "missing"))
    elif groups:
        problems.append("you were added to the %s group(s), but this login session predates it: "
                        "log out and log in again (on a text-console login, exit that login too)"
                        % ", ".join("'%s'" % g for g in groups))
    if rule:
        problems.append("/dev/uinput is not usable: the uinput module and a udev rule are needed")
    return False, "; ".join(problems)


def _import_ok(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def check_all(which: Callable = shutil.which, import_ok: Callable = _import_ok,
              access: Callable = _device_access) -> List[Dep]:
    out = [Dep("evdev", "python-evdev", False, import_ok("evdev")),
           Dep("gtk", "GTK 3 Python bindings (PyGObject)", False, import_ok("gi"))]
    for dep_id, (label, optional, binary) in _PROGRAMS.items():
        names = [binary] if isinstance(binary, str) else binary
        out.append(Dep(dep_id, label, optional, any(which(n) for n in names)))
    ok, detail = access()
    out.append(Dep("device-access", "Touchscreen and uinput access", False, ok, detail))
    return out


_UDEV_RULE = 'KERNEL=="uinput", SUBSYSTEM=="misc", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"'


def _access_plan(user: str, group: Callable, probe: Callable) -> Optional[Plan]:
    groups, rule = probe()
    need = groups + (["input"] if rule and "input" not in groups else [])
    missing = [g for g in need if group(g) == "missing"]
    if not missing and not rule:
        return None  # nothing to change, or only a fresh login is missing
    usermod = "usermod -aG %s %s" % (shlex.quote(",".join(missing)), shlex.quote(user)) if missing else ""
    if not rule:
        return Plan(["pkexec", "usermod", "-aG", ",".join(missing), user], True, RELOGIN)
    script = "; ".join(filter(None, [
        "set -e", "modprobe uinput || true", "echo uinput > /etc/modules-load.d/uinput.conf",
        "printf '%%s\\n' %s > /etc/udev/rules.d/70-touch-control.rules" % shlex.quote(_UDEV_RULE),
        "udevadm control --reload-rules", "udevadm trigger --name-match=uinput", usermod]))
    return Plan(["pkexec", "sh", "-c", script], True,
                "Loads the uinput module and lets the 'input' group use it. " + RELOGIN)


def install_plan(dep_id: str, which: Callable = shutil.which, user: Optional[str] = None,
                 group: Callable = group_state, probe: Callable = device_needs) -> Optional[Plan]:
    """Command that would install/fix a dependency, or None if we don't know how here."""
    pm = package_manager(which)
    if dep_id == "evdev" and pm in (None, "slackware"):  # no distro package: build it for the user
        return Plan([sys.executable, "-m", "pip", "install", "--user", "evdev"], False,
                    "needs a C compiler and the kernel headers")
    if not which("pkexec"):
        return None
    if dep_id == "device-access":
        return _access_plan(user or getpass.getuser(), group, probe)
    if pm == "slackware":
        kind, pkg = _SLACK.get(dep_id, (None, None))
        if kind == "slackpkg" and which("slackpkg"):
            return Plan(["pkexec", "slackpkg", "-batch=on", "-default_answer=y", "install", pkg], True)
        if kind == "sbo" and which("sbopkg"):
            note = "onboard is not on SlackBuilds.org; florence is a similar touch keyboard." \
                if dep_id == "osk" else ""
            return Plan(["pkexec", "sbopkg", "-B", "-k", "-e", "stop", "-i", pkg], True, note)
        return None
    names = _PKGS.get(dep_id, {}).get(pm)
    return Plan(["pkexec"] + _INSTALL[pm] + names.split(), True) if names else None


def manual_hint(dep_id: str, group: Callable = group_state, probe: Callable = device_needs) -> str:
    if dep_id == "device-access":
        groups, rule = probe()
        need = groups or ["input"]
        if all(group(g) != "missing" for g in need) and not rule:
            return "Nothing to install: log in again (see above). The Start button works meanwhile."
        hint = "Run as root: usermod -aG %s YOUR_USER, then log out and in again." % ",".join(need)
        if rule:
            hint += " /dev/uinput also needs the uinput module and a udev rule (GROUP=\"input\", MODE=\"0660\")."
        return hint
    if dep_id == "evdev":
        return "Install your distribution's python-evdev package (python3-evdev / python-evdev), " \
               "or run: python3 -m pip install --user evdev"
    pkgs = _PKGS.get(dep_id)
    if not pkgs:
        return "Install %s with your package manager." % dep_id
    names = set(pkgs.values())
    parts = ["'%s'" % names.pop()] if len(names) == 1 else ["%s: %s" % (m, n) for m, n in pkgs.items()]
    slack = _SLACK.get(dep_id)
    if slack:
        parts.append("Slackware: '%s' from %s" % (slack[1], "SlackBuilds.org" if slack[0] == "sbo" else "slackpkg"))
    return "Install with your package manager: %s." % "; ".join(parts)


def run_plan(plan: Plan, on_output: Callable[[str], None],
             popen: Callable = subprocess.Popen) -> Tuple[bool, str]:
    """Run an install command, streaming output. Never raises; returns (ok, message)."""
    try:
        proc = popen(plan.argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                     errors="replace")  # build output is not always valid UTF-8
        with proc.stdout:
            for line in proc.stdout:
                on_output(line)
        rc = proc.wait()
    except FileNotFoundError:
        return False, "command not found: %s" % plan.argv[0]
    except OSError as e:
        return False, "could not run %s: %s" % (plan.argv[0], e)
    if rc == 0:
        return True, "done"
    if plan.argv[0] == "pkexec" and rc in (126, 127):
        return False, "Authorization was cancelled or failed."
    return False, "command failed with exit status %d" % rc
