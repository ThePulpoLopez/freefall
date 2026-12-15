"""Display enumeration and cursor position.

macOS: Quartz (points, origin top-left of the main display).
Windows: Win32 monitors in physical pixels (the process is per-monitor DPI
aware), origin top-left of the primary monitor; scale is 1.0 because one
coordinate unit is one screen pixel.
"""
from __future__ import annotations

from ..osplatform import IS_WINDOWS
from ..types import DisplayGeometry


def _quartz():
    import Quartz  # noqa: N813

    return Quartz


def _list_displays_windows() -> list[DisplayGeometry]:
    import ctypes
    from ctypes import wintypes

    from ..osplatform import enable_dpi_awareness

    enable_dpi_awareness()
    user32 = ctypes.windll.user32

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    found: list[DisplayGeometry] = []
    proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                wintypes.LPARAM)

    def cb(hmon, _hdc, _rect, _data):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            found.append(DisplayGeometry(
                display_id=0,  # numbered below
                x=float(r.left), y=float(r.top),
                width_pt=float(r.right - r.left), height_pt=float(r.bottom - r.top),
                scale=1.0, is_main=bool(info.dwFlags & 1),  # MONITORINFOF_PRIMARY
            ))
        return True

    user32.EnumDisplayMonitors(None, None, proc_t(cb), 0)
    found.sort(key=lambda d: (not d.is_main, d.x, d.y))
    for i, d in enumerate(found, 1):
        d.display_id = i  # stable for a run: 1 = primary, then left to right
    return found


def list_displays() -> list[DisplayGeometry]:
    if IS_WINDOWS:
        return _list_displays_windows()
    Q = _quartz()
    err, ids, count = Q.CGGetActiveDisplayList(16, None, None)
    if err:
        return []
    main = Q.CGMainDisplayID()
    out = []
    for did in list(ids)[:count]:
        b = Q.CGDisplayBounds(did)
        mode = Q.CGDisplayCopyDisplayMode(did)
        scale = 1.0
        if mode is not None and Q.CGDisplayModeGetWidth(mode):
            scale = Q.CGDisplayModeGetPixelWidth(mode) / Q.CGDisplayModeGetWidth(mode)
        out.append(
            DisplayGeometry(
                display_id=int(did),
                x=float(b.origin.x),
                y=float(b.origin.y),
                width_pt=float(b.size.width),
                height_pt=float(b.size.height),
                scale=float(scale),
                is_main=int(did) == int(main),
            )
        )
    out.sort(key=lambda d: (not d.is_main, d.x, d.y))
    return out


def cursor_position() -> tuple[float, float]:
    if IS_WINDOWS:
        import ctypes
        from ctypes import wintypes

        from ..osplatform import enable_dpi_awareness

        enable_dpi_awareness()
        p = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
        return float(p.x), float(p.y)
    Q = _quartz()
    p = Q.CGEventGetLocation(Q.CGEventCreate(None))
    return float(p.x), float(p.y)


def display_at(x: float, y: float, displays: list[DisplayGeometry] | None = None) -> DisplayGeometry | None:
    for d in displays or list_displays():
        if d.x <= x < d.x + d.width_pt and d.y <= y < d.y + d.height_pt:
            return d
    return None


def pick_display(index: int = 0) -> DisplayGeometry:
    """index 0 = display under the cursor; 1..N = sorted list (main first)."""
    displays = list_displays()
    if not displays:
        raise RuntimeError("no active display: the screen is asleep or locked, wake it and retry")
    if index > 0:
        return displays[min(index, len(displays)) - 1]
    if IS_WINDOWS:
        # Windows opens Start, search and new apps on the main monitor, whatever
        # the pointer is over: watch that one so the model sees what it opened.
        return displays[0]
    x, y = cursor_position()
    return display_at(x, y, displays) or displays[0]
