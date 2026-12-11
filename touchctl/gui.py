"""Settings window: stock GTK3 widgets only, so the system theme and font apply untouched."""
import os
import shlex
import signal
import subprocess
import sys
import threading
from typing import Optional

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

from . import config as cfgmod  # noqa: E402
from . import deps, tablet  # noqa: E402
from .actions import parse_combo  # noqa: E402
from .config import Gesture  # noqa: E402
from .daemon import PID_PATH  # noqa: E402

LOG_PATH = os.path.expanduser("~/.cache/touch-control/daemon.log")
KIND_LABELS = {"swipe_left": "Swipe left", "swipe_right": "Swipe right", "swipe_up": "Swipe up",
               "swipe_down": "Swipe down", "pinch_in": "Pinch in", "pinch_out": "Pinch out",
               "tap": "Tap (2+ fingers)", "longpress": "Long-press"}
BUILTIN_LABELS = {"workspace_next": "Next workspace", "workspace_prev": "Previous workspace",
                  "zoom_in": "Zoom in", "zoom_out": "Zoom out", "right_click": "Right-click",
                  "osk_toggle": "Show/hide on-screen keyboard"}
TYPE_LABELS = {"builtin": "Built-in action", "key": "Key combination", "command": "Run command"}


def validate_gesture(g: Gesture) -> Optional[str]:
    """Error text for the editor dialog, or None if the gesture is usable."""
    err = cfgmod.gesture_error(g)
    if err:
        return err
    if g.action_type == "key":
        try:
            parse_combo(g.action)
        except ValueError as e:
            return str(e)
    elif g.action_type == "command":
        try:
            shlex.split(g.action)
        except ValueError:
            return "Unbalanced quote in command"
    return None


_orig_dark = None


def apply_theme(theme: str) -> None:
    """System = leave the desktop's choice alone; Light/Dark force the dark-variant flag."""
    global _orig_dark
    s = Gtk.Settings.get_default()
    if _orig_dark is None:
        _orig_dark = s.get_property("gtk-application-prefer-dark-theme")
    s.set_property("gtk-application-prefer-dark-theme",
                   {"light": False, "dark": True}.get(theme, _orig_dark))


def daemon_pid() -> Optional[int]:
    try:
        pid = int(open(PID_PATH).read())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def signal_daemon() -> None:
    pid = daemon_pid()
    if pid:
        os.kill(pid, signal.SIGHUP)


def last_log_line() -> str:
    try:
        lines = open(LOG_PATH).read().strip().splitlines()
        return lines[-1] if lines else ""
    except OSError:
        return ""


def start_daemon() -> None:
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    with open(LOG_PATH, "w") as log:
        subprocess.Popen([sys.executable, "-m", "touchctl", "daemon"], stdout=log, stderr=log,
                         stdin=subprocess.DEVNULL, start_new_session=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def row(label: str, widget: Gtk.Widget, sub: str = "") -> Gtk.ListBoxRow:
    box = Gtk.Box(spacing=12, margin=10)
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    lab = Gtk.Label(label=label, xalign=0)
    text.pack_start(lab, False, False, 0)
    if sub:
        s = Gtk.Label(label=sub, xalign=0, wrap=True)
        s.get_style_context().add_class("dim-label")
        text.pack_start(s, False, False, 0)
    box.pack_start(text, True, True, 0)
    widget.set_valign(Gtk.Align.CENTER)
    box.pack_end(widget, False, False, 0)
    r = Gtk.ListBoxRow(activatable=False, selectable=False)
    r.add(box)
    return r


def listbox(*rows) -> Gtk.ListBox:
    lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    lb.get_style_context().add_class("frame")
    for r in rows:
        lb.add(r)
    return lb


def page(*children) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=18)
    for c in children:
        box.pack_start(c, False, False, 0)
    return box


class DepsPanel(Gtk.Box):
    """Lists missing dependencies; each has an Install button that shows the command first."""

    def __init__(self, parent: Gtk.Window, optional: bool):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.parent_win, self.optional = parent, optional
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.log = Gtk.TextView(editable=False, monospace=True)
        self.expander = Gtk.Expander(label="Details", no_show_all=True)  # shown once an install runs
        sw = Gtk.ScrolledWindow(min_content_height=120)
        sw.add(self.log)
        self.expander.add(sw)
        self.status = Gtk.Label(xalign=0, wrap=True)
        for w in (self.rows, self.status, self.expander):
            self.pack_start(w, False, False, 0)
        self.refresh()

    def refresh(self) -> None:
        for c in self.rows.get_children():
            self.rows.remove(c)
        missing = [d for d in deps.check_all() if not d.ok and d.optional == self.optional]
        for d in missing:
            line = Gtk.Box(spacing=12)
            text = d.label + (": " + d.detail if d.detail else "")
            line.pack_start(Gtk.Label(label=text, xalign=0, wrap=True), True, True, 0)
            plan = deps.install_plan(d.id)
            if plan:
                b = Gtk.Button(label="Install")
                b.connect("clicked", self.on_install, d, plan)
                line.pack_end(b, False, False, 0)
            else:
                line.pack_end(Gtk.Label(label=deps.manual_hint(d.id), wrap=True, xalign=1), False, False, 0)
            self.rows.pack_start(line, False, False, 0)
        self.show_all()
        self.set_visible(bool(missing) or bool(self.status.get_text()))

    def on_install(self, button, dep, plan) -> None:
        dlg = Gtk.MessageDialog(transient_for=self.parent_win, modal=True,
                                message_type=Gtk.MessageType.QUESTION,
                                buttons=Gtk.ButtonsType.OK_CANCEL,
                                text="Install %s?" % dep.label)
        dlg.format_secondary_text("This will run:\n\n%s\n\n%s" % (plan.command_line(), plan.note))
        ok = dlg.run() == Gtk.ResponseType.OK
        dlg.destroy()
        if not ok:
            return
        button.set_sensitive(False)
        self.log.get_buffer().set_text("")
        self.expander.show()
        self.expander.set_expanded(True)
        self.status.set_text("Installing %s…" % dep.label)

        def append(s):
            GLib.idle_add(lambda: self.log.get_buffer().insert_at_cursor(s) or False)

        def work():
            good, msg = deps.run_plan(plan, append)
            GLib.idle_add(self.finished, dep, good, plan.note if good else msg)

        threading.Thread(target=work, daemon=True).start()

    def finished(self, dep, good, msg) -> bool:
        self.status.set_text(("%s: done. %s" if good else "%s failed: %s") % (dep.label, msg))
        self.parent_win.refresh_deps()
        return False


class GestureDialog(Gtk.Dialog):
    def __init__(self, parent, g: Optional[Gesture]):
        super().__init__(title="Gesture", transient_for=parent, modal=True)
        self.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Save", Gtk.ResponseType.OK)
        self.kind = Gtk.ComboBoxText()
        for k, v in KIND_LABELS.items():
            self.kind.append(k, v)
        self.fingers = Gtk.SpinButton.new_with_range(1, 5, 1)
        self.atype = Gtk.ComboBoxText()
        for k, v in TYPE_LABELS.items():
            self.atype.append(k, v)
        self.builtin = Gtk.ComboBoxText()
        for k, v in BUILTIN_LABELS.items():
            self.builtin.append(k, v)
        self.entry = Gtk.Entry(hexpand=True, activates_default=True)
        self.stack = Gtk.Stack()
        self.stack.add_named(self.builtin, "builtin")
        self.stack.add_named(self.entry, "text")
        self.error = Gtk.Label(xalign=0, wrap=True)
        self.error.get_style_context().add_class("error")
        grid = Gtk.Grid(row_spacing=8, column_spacing=12, margin=18)
        for i, (name, w) in enumerate((("Gesture", self.kind), ("Fingers", self.fingers),
                                       ("Action", self.atype), ("", self.stack))):
            grid.attach(Gtk.Label(label=name, xalign=1), 0, i, 1, 1)
            grid.attach(w, 1, i, 1, 1)
        grid.attach(self.error, 0, 4, 2, 1)
        self.get_content_area().add(grid)
        self.atype.connect("changed", self.on_type)
        g = g or Gesture("tap", 2, "command", "")
        self.kind.set_active_id(g.kind)
        self.fingers.set_value(g.fingers)
        self.atype.set_active_id(g.action_type)
        (self.builtin.set_active_id if g.action_type == "builtin" else self.entry.set_text)(g.action)
        self.set_default_response(Gtk.ResponseType.OK)
        self.show_all()

    def on_type(self, _w) -> None:
        self.stack.set_visible_child_name("builtin" if self.atype.get_active_id() == "builtin" else "text")

    def gesture(self) -> Gesture:
        t = self.atype.get_active_id()
        action = self.builtin.get_active_id() if t == "builtin" else self.entry.get_text().strip()
        return Gesture(self.kind.get_active_id(), int(self.fingers.get_value()), t, action or "")

    def ask(self) -> Optional[Gesture]:
        while self.run() == Gtk.ResponseType.OK:
            g = self.gesture()
            err = validate_gesture(g)
            if not err:
                return g
            self.error.set_text(err)
        return None


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Touch Control", default_width=680, default_height=560)
        self.cfg = cfgmod.load()
        apply_theme(self.cfg.theme)
        self.loading = True
        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        bar = Gtk.HeaderBar(show_close_button=True)
        bar.set_custom_title(Gtk.StackSwitcher(stack=stack))
        self.set_titlebar(bar)
        stack.add_titled(self.gestures_page(), "gestures", "Gestures")
        stack.add_titled(self.custom_page(), "custom", "Custom")
        stack.add_titled(self.tablet_page(), "tablet", "Tablet")
        stack.add_titled(self.appearance_page(), "appearance", "Appearance")
        self.banner = DepsPanel(self, optional=False)
        self.banner.set_margin_start(18)
        self.banner.set_margin_end(18)
        self.banner.set_margin_top(12)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.pack_start(self.banner, False, False, 0)
        root.pack_start(stack, True, True, 0)
        self.add(root)
        self.loading = False
        self.update_status()
        GLib.timeout_add_seconds(2, self.update_status)
        self.show_all()
        self.banner.refresh()

    # -- shared -----------------------------------------------------------
    def save(self, *_a) -> None:
        if self.loading:
            return
        cfgmod.save(self.cfg)
        signal_daemon()

    def refresh_deps(self) -> None:
        self.banner.refresh()
        self.osk_deps.refresh()
        self.update_status()

    def update_status(self) -> bool:
        running = daemon_pid() is not None
        self.status.set_text("Running" if running else "Not running" +
                             ((": " + last_log_line()) if last_log_line() else ""))
        self.start_btn.set_label("Restart" if running else "Start")
        return True

    def on_start(self, _b) -> None:
        pid = daemon_pid()
        if pid:
            os.kill(pid, signal.SIGTERM)
            GLib.timeout_add(600, lambda: start_daemon() or False)
        else:
            start_daemon()
        GLib.timeout_add(1200, self.update_status)

    # -- pages ------------------------------------------------------------
    def gestures_page(self) -> Gtk.Widget:
        c = self.cfg
        self.scroll = Gtk.ComboBoxText()
        self.scroll.append("1", "One finger")
        self.scroll.append("2", "Two fingers")
        self.scroll.set_active_id(str(c.scroll_fingers))
        self.scroll.connect("changed", lambda w: (setattr(c, "scroll_fingers", int(w.get_active_id())), self.save()))

        def switch(attr):
            s = Gtk.Switch(active=getattr(c, attr))
            s.connect("notify::active", lambda w, _p: (setattr(c, attr, w.get_active()), self.save()))
            return s

        delay = Gtk.SpinButton.new_with_range(200, 2000, 50)
        delay.set_value(c.longpress_ms)
        delay.connect("value-changed", lambda w: (setattr(c, "longpress_ms", int(w.get_value())), self.save()))
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.start_btn = Gtk.Button(label="Start")
        self.start_btn.connect("clicked", self.on_start)
        st = Gtk.Box(spacing=12)
        st.pack_start(self.status, True, True, 0)
        st.pack_end(self.start_btn, False, False, 0)
        return page(listbox(
            row("Scroll with", self.scroll,
                "With two fingers, one finger selects and drags like a mouse."),
            row("Drawing mode", switch("draw_mode"),
                "One finger draws (press and drag at once); two fingers scroll. Turns off long-press."),
            row("Natural scrolling", switch("natural_scroll"), "Content follows your finger."),
            row("Momentum", switch("kinetic"), "Keep scrolling briefly after you lift."),
            row("Long-press delay (ms)", delay, "Hold this long, then lift to right-click or drag to select."),
            row("Keep cursor in place", switch("keep_cursor"),
                "The mouse cursor jumps back to where it was after a touch."),
            row("Pause gestures", switch("paused"), "Hands touch back to the system unchanged."),
        ), listbox(row("Gesture service", st)))

    def custom_page(self) -> Gtk.Widget:
        self.store = Gtk.ListStore(str, int, str, str)
        tv = Gtk.TreeView(model=self.store)
        for i, t in enumerate(("Gesture", "Fingers", "Action type", "Action")):
            tv.append_column(Gtk.TreeViewColumn(t, Gtk.CellRendererText(), text=i))
        tv.connect("row-activated", lambda *_a: self.edit_gesture(tv))
        self.fill_store()
        sw = Gtk.ScrolledWindow(vexpand=True, min_content_height=240, shadow_type=Gtk.ShadowType.IN)
        sw.add(tv)
        bar = Gtk.Box(spacing=6)
        for label, fn in (("Add", lambda _b: self.edit_gesture(tv, new=True)),
                          ("Edit", lambda _b: self.edit_gesture(tv)),
                          ("Remove", lambda _b: self.remove_gesture(tv)),
                          ("Reset to defaults", lambda _b: self.reset_gestures())):
            b = Gtk.Button(label=label)
            b.connect("clicked", fn)
            bar.pack_start(b, False, False, 0)
        return page(Gtk.Label(label="Map a gesture to a built-in action, a key combination or a command.",
                              xalign=0, wrap=True), sw, bar)

    def fill_store(self) -> None:
        self.store.clear()
        for g in self.cfg.gestures:
            self.store.append([KIND_LABELS[g.kind], g.fingers, TYPE_LABELS[g.action_type],
                               BUILTIN_LABELS.get(g.action, g.action) if g.action_type == "builtin" else g.action])

    def edit_gesture(self, tv, new: bool = False) -> None:
        model, it = tv.get_selection().get_selected()
        idx = None if new or it is None else model.get_path(it).get_indices()[0]
        g = GestureDialog(self, None if idx is None else self.cfg.gestures[idx])
        result = g.ask()
        g.destroy()
        if result:
            if idx is None:
                self.cfg.gestures.append(result)
            else:
                self.cfg.gestures[idx] = result
            self.fill_store()
            self.save()

    def remove_gesture(self, tv) -> None:
        model, it = tv.get_selection().get_selected()
        if it is not None:
            del self.cfg.gestures[model.get_path(it).get_indices()[0]]
            self.fill_store()
            self.save()

    def reset_gestures(self) -> None:
        self.cfg.gestures = cfgmod.Config().gestures
        self.fill_store()
        self.save()

    def tablet_page(self) -> Gtk.Widget:
        self.tablet_switch = Gtk.Switch(active=self.cfg.tablet_mode)
        self.tablet_note = Gtk.Label(xalign=0, wrap=True)
        self.tablet_switch.connect("notify::active", self.on_tablet)
        kb = Gtk.Button(label="Show / hide")
        kb.connect("clicked", lambda _b: self.tablet_note.set_text(tablet.toggle_osk() or ""))
        self.osk_deps = DepsPanel(self, optional=True)
        return page(listbox(
            row("Tablet mode", self.tablet_switch,
                "Larger buttons, scrollbars, menus and panel; starts the on-screen keyboard if installed."),
            row("On-screen keyboard", kb)), self.tablet_note, self.osk_deps)

    def on_tablet(self, sw, _p) -> None:
        if self.loading:
            return
        notes = tablet.enable() if sw.get_active() else tablet.disable()
        self.tablet_note.set_text("\n".join(notes))
        self.cfg.tablet_mode = sw.get_active()
        self.save()
        self.osk_deps.refresh()

    def appearance_page(self) -> Gtk.Widget:
        combo = Gtk.ComboBoxText()
        for k, v in (("system", "System"), ("light", "Light"), ("dark", "Dark")):
            combo.append(k, v)
        combo.set_active_id(self.cfg.theme)

        def changed(w):
            self.cfg.theme = w.get_active_id()
            apply_theme(self.cfg.theme)
            self.save()

        combo.connect("changed", changed)
        return page(listbox(row("Theme", combo, "System follows your desktop theme and font. "
                                "Light and Dark apply to themes that provide both.")))


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="org.xfce.TouchControl")

    def do_activate(self):
        win = self.props.active_window or Window(self)
        win.present()


def main() -> int:
    return App().run([])
