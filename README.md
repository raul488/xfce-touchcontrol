<p align="center"><img src="assets/icon.svg" alt="Touch Control icon" width="96"></p>

# Touch Control

Makes touchscreens on Xfce (X11) usable: pinch to zoom, one- or two-finger scrolling with momentum,
reliable long-press right-click, multi-finger swipes, custom gestures, and a tablet mode with bigger
touch targets. The settings window follows your system theme and font.

![Touch Control settings](assets/screenshot.png)

## Features

- **Scrolling** with one or two fingers, natural direction, smooth momentum
- **Drawing mode**: one finger draws (press and drag) instead of scrolling; two fingers scroll
- **Pinch to zoom** in apps, **long-press** to right-click (or hold, then drag, to select text); dragging a window titlebar moves the window even in one-finger scroll mode
- **Swipes** with 3+ fingers (default: switch workspace)
- **Custom gestures**: map a swipe, pinch, tap or long-press to a key combo or a command
- **Tablet mode**: larger buttons, scrollbars, menus and panel; on-screen keyboard if installed
- **Keeps your mouse cursor in place** while you touch
- Checks for missing dependencies and installs them with one click (apt, dnf, pacman, zypper, apk, xbps, Slackware)

## Install

```
./setup.sh
```

It adds the launcher and autostart entries, then checks dependencies and shows each command before
asking to run it. You may need to log out and back in once so your user can read the touchscreen.
Then open **Touch Control** from the menu and press Start.

Requires Xfce on X11, Python 3.8+, GTK 3 with PyGObject, `python-evdev`, `xdotool` and `xfconf`.
Check any time with `python3 -m touchctl doctor`.

## Use from the terminal

```
python3 -m touchctl gui | daemon | tablet on|off | doctor [--fix]
```

Settings live in `~/.config/touch-control/config.json`. Run the tests with
`python3 -I -m unittest discover -s tests -t .`.
