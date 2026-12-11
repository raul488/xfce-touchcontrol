"""Tablet mode: bigger GTK widgets (marked block in gtk.css), bigger panel, optional OSK."""
import json
import os
import re
import shutil
import subprocess
from typing import Callable, List, Optional

GTK_CSS = os.path.expanduser("~/.config/gtk-3.0/gtk.css")
BACKUP = os.path.expanduser("~/.config/touch-control/tablet-backup.json")
CSS_BEGIN = "/* touch-control:begin */"
CSS_END = "/* touch-control:end */"
OSKS = ("onboard", "florence", "xvkbd", "matchbox-keyboard")  # first installed one is used
PANEL_SIZE = 56  # px
PANEL_PROPS = [("xfce4-panel", "/panels/panel-1/size")]  # shortcut: panel-1 only, enumerate panels if users have several

_CSS = """\
scrollbar slider { min-width: 24px; min-height: 24px; }
button { min-height: 40px; min-width: 40px; padding: 6px 12px; }
menuitem { min-height: 40px; padding: 6px 12px; }
row { min-height: 40px; }
check, radio { min-width: 24px; min-height: 24px; }
"""
_BLOCK = "%s\n%s%s\n" % (CSS_BEGIN, _CSS, CSS_END)
_BLOCK_RE = re.compile(re.escape(CSS_BEGIN) + r".*?" + re.escape(CSS_END) + r"\n?", re.DOTALL)


def remove_css(text: str) -> str:
    return _BLOCK_RE.sub("", text)


def apply_css(text: str) -> str:
    base = remove_css(text)
    sep = "" if not base or base.endswith("\n") else "\n"
    return base + sep + _BLOCK


def run_xfconf(args: List[str]) -> Optional[str]:
    """xfconf-query with args; stdout (stripped) or None on any failure."""
    try:
        r = subprocess.run(["xfconf-query"] + args, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _q(channel: str, prop: str) -> List[str]:
    return ["-c", channel, "-p", prop]


def _read(path: str):
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return None


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def _osk(which) -> Optional[str]:
    return next((n for n in OSKS if which(n)), None)


_NO_OSK = "No on-screen keyboard found: install one of %s." % ", ".join(OSKS)


def ensure_osk(which=shutil.which, run=subprocess.run, popen=subprocess.Popen) -> Optional[str]:
    """Start an on-screen keyboard if none is running. Returns a message if it can't."""
    osk = _osk(which)
    if not osk:
        return _NO_OSK
    if run(["pgrep", "-x", osk], capture_output=True).returncode != 0:
        popen([osk], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, start_new_session=True)
    return None


def toggle_osk(which=shutil.which, run=subprocess.run, popen=subprocess.Popen) -> Optional[str]:
    """Show/hide the keyboard; returns a message when it can't."""
    osk = _osk(which)
    if not osk:
        return _NO_OSK
    if run(["pgrep", "-x", osk], capture_output=True).returncode != 0:
        return ensure_osk(which, run, popen)
    if osk == "onboard" and which("dbus-send"):
        run(["dbus-send", "--type=method_call", "--dest=org.onboard.Onboard",
             "/org/onboard/Onboard/Keyboard", "org.onboard.Onboard.Keyboard.ToggleVisible"])
    else:
        run(["pkill", "-x", osk])  # the others have no show/hide: closing and reopening is the toggle
    return None


def enable(xfconf: Callable = run_xfconf, css_path: str = GTK_CSS, backup_path: str = BACKUP,
           osk: Callable = ensure_osk) -> List[str]:
    """Turn tablet mode on. Returns human-readable notes/warnings."""
    notes: List[str] = []
    saved = {}
    try:
        saved = json.loads(_read(backup_path) or "{}")
    except ValueError:
        pass
    changed = False
    for channel, prop in PANEL_PROPS:
        current = xfconf(_q(channel, prop))
        if current is None:
            notes.append("Could not read the panel size (%s); panel left unchanged." % prop)
            continue
        key = "%s %s" % (channel, prop)
        if key not in saved:  # never overwrite the original values on a second enable
            saved[key] = current
            changed = True
        xfconf(_q(channel, prop) + ["-s", str(max(int(current or 0), PANEL_SIZE))])
    if changed or not os.path.exists(backup_path):
        _write(backup_path, json.dumps(saved))
    _write(css_path, apply_css(_read(css_path) or ""))
    notes.append("Restart running apps to see the larger controls.")
    msg = osk()
    if msg:
        notes.append(msg)
    return notes


def disable(xfconf: Callable = run_xfconf, css_path: str = GTK_CSS,
            backup_path: str = BACKUP) -> List[str]:
    """Turn tablet mode off, restoring what enable() saved. No-op if it was never on."""
    notes: List[str] = []
    raw = _read(backup_path)
    if raw is not None:
        try:
            saved = json.loads(raw)
        except ValueError:
            saved = {}
        for key, value in saved.items():
            channel, prop = key.split(" ", 1)
            if xfconf(_q(channel, prop) + ["-s", value]) is None:
                notes.append("Could not restore %s to %s." % (prop, value))
        os.remove(backup_path)
    css = _read(css_path)
    if css is not None and CSS_BEGIN in css:
        _write(css_path, remove_css(css))
    return notes
