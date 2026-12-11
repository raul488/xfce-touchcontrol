"""Where the X pointer is right now (XQueryPointer via ctypes: no subprocess, no extra package)."""
import ctypes
import ctypes.util
from typing import Optional, Tuple

_x11 = None
_dpy = None


def pointer() -> Optional[Tuple[int, int]]:
    """Root-window pointer position, or None if X can't be queried."""
    global _x11, _dpy
    try:
        if _dpy is None:
            _x11 = ctypes.CDLL(ctypes.util.find_library("X11"))
            _x11.XOpenDisplay.restype = ctypes.c_void_p
            _x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            _x11.XDefaultRootWindow.restype = ctypes.c_ulong
            _x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            _x11.XQueryPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong] + [ctypes.c_void_p] * 7
            _dpy = _x11.XOpenDisplay(None)
            if not _dpy:
                _dpy = None
                return None
        root = _x11.XDefaultRootWindow(_dpy)
        w1, w2 = ctypes.c_ulong(), ctypes.c_ulong()
        rx, ry, wx, wy = (ctypes.c_int() for _ in range(4))
        mask = ctypes.c_uint()
        ok = _x11.XQueryPointer(_dpy, root, ctypes.byref(w1), ctypes.byref(w2), ctypes.byref(rx),
                                ctypes.byref(ry), ctypes.byref(wx), ctypes.byref(wy), ctypes.byref(mask))
        return (rx.value, ry.value) if ok else None
    except (OSError, AttributeError, TypeError):
        return None
