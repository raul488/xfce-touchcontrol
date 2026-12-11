"""Small X11 queries via ctypes (no subprocess, no extra package): pointer position, window frames."""
import ctypes
import ctypes.util
from typing import Optional, Tuple

_x11 = None
_dpy = None
_root = None
_ulong, _int, _uint = ctypes.c_ulong, ctypes.c_int, ctypes.c_uint
_ref = ctypes.byref


def _open() -> bool:
    global _x11, _dpy, _root
    if _dpy is not None:
        return True
    try:
        x = ctypes.CDLL(ctypes.util.find_library("X11"))
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XDefaultRootWindow.restype = _ulong
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XInternAtom.restype = _ulong
        x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, _int]
        x.XQueryPointer.argtypes = [ctypes.c_void_p, _ulong] + [ctypes.c_void_p] * 7
        x.XTranslateCoordinates.argtypes = [ctypes.c_void_p, _ulong, _ulong, _int, _int] + [ctypes.c_void_p] * 3
        x.XGetGeometry.argtypes = [ctypes.c_void_p, _ulong] + [ctypes.c_void_p] * 7
        x.XQueryTree.argtypes = [ctypes.c_void_p, _ulong] + [ctypes.c_void_p] * 4
        x.XGetWindowProperty.argtypes = ([ctypes.c_void_p, _ulong, _ulong, ctypes.c_long, ctypes.c_long,
                                          _int, _ulong] + [ctypes.c_void_p] * 5)
        x.XFree.argtypes = [ctypes.c_void_p]
        dpy = x.XOpenDisplay(None)
    except (OSError, AttributeError, TypeError):
        return False
    if not dpy:
        return False
    _x11, _dpy, _root = x, dpy, x.XDefaultRootWindow(dpy)
    return True


def pointer() -> Optional[Tuple[int, int]]:
    """Root-window pointer position, or None if X can't be queried."""
    if not _open():
        return None
    w1, w2 = _ulong(), _ulong()
    rx, ry, wx, wy = (_int() for _ in range(4))
    mask = _uint()
    ok = _x11.XQueryPointer(_dpy, _root, _ref(w1), _ref(w2), _ref(rx), _ref(ry), _ref(wx), _ref(wy), _ref(mask))
    return (rx.value, ry.value) if ok else None


def _under(win: int, x: int, y: int) -> Tuple[int, int, int]:
    """(child of win at the point in win's coordinates, x, y in that child's parent)."""
    dx, dy, child = _int(), _int(), _ulong()
    _x11.XTranslateCoordinates(_dpy, _root, win, x, y, _ref(dx), _ref(dy), _ref(child))
    return child.value, dx.value, dy.value


def _geometry(win: int) -> Tuple[int, int, int, int]:
    r, x, y = _ulong(), _int(), _int()
    w, h, b, d = _uint(), _uint(), _uint(), _uint()
    _x11.XGetGeometry(_dpy, win, _ref(r), _ref(x), _ref(y), _ref(w), _ref(h), _ref(b), _ref(d))
    return x.value, y.value, w.value, h.value


def _children(win: int):
    r, p, kids, n = _ulong(), _ulong(), ctypes.POINTER(_ulong)(), _uint()
    if not _x11.XQueryTree(_dpy, win, _ref(r), _ref(p), _ref(kids), _ref(n)) or not kids:
        return []
    out = [kids[i] for i in range(n.value)]
    _x11.XFree(kids)
    return out


def _is_client(win: int) -> bool:
    """Application windows carry WM_STATE once the window manager manages them."""
    atype, fmt, n, after = _ulong(), _int(), _ulong(), _ulong()
    data = ctypes.c_void_p()
    atom = _x11.XInternAtom(_dpy, b"WM_STATE", 1)
    if not atom:
        return False
    _x11.XGetWindowProperty(_dpy, win, atom, 0, 2, 0, 0, _ref(atype), _ref(fmt), _ref(n), _ref(after), _ref(data))
    if data:
        _x11.XFree(data)
    return n.value > 0


def on_decoration(pt) -> bool:
    """True if the point is on a managed window's titlebar or border (the window manager's frame),
    False on window content, panels, the desktop, or if X can't be asked."""
    try:
        if not _open():
            return False
        x, y = int(pt[0]), int(pt[1])
        frame, _, _ = _under(_root, x, y)
        if not frame:
            return False
        fx, fy = _int(), _int()
        _x11.XTranslateCoordinates(_dpy, frame, _root, 0, 0, _ref(fx), _ref(fy), _ref(_ulong()))
        px, py = x - fx.value, y - fy.value
        for kid in _children(frame):
            if _is_client(kid):
                cx, cy, cw, ch = _geometry(kid)
                return not (cx <= px < cx + cw and cy <= py < cy + ch)
        return False
    except (OSError, AttributeError, TypeError, ValueError):
        return False
