"""Which OS we run on, and one-time process setup for it.

Kept tiny and dependency-free so every module can ask "Windows or Mac?"
without importing pyobjc or ctypes Win32 bindings.
"""
from __future__ import annotations

import sys

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

OS_NAME = "Windows" if IS_WINDOWS else "macOS" if IS_MAC else "Linux"
MACHINE = "PC" if IS_WINDOWS else "Mac" if IS_MAC else "computer"

_dpi_done = False


def enable_dpi_awareness() -> None:
    """Windows: make this process per-monitor DPI aware (v2).

    Then every Win32 coordinate (cursor, monitor rects, SendInput, mss) is in
    physical pixels, so a screenshot pixel maps to exactly one screen pixel on
    every monitor whatever its scaling. Must run before any window or
    GetSystemMetrics call; later calls are harmless no-ops."""
    global _dpi_done
    if _dpi_done or not IS_WINDOWS:
        return
    _dpi_done = True
    import ctypes

    try:  # Windows 10 1703+
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        return
    except Exception:
        pass
    try:  # Windows 8.1+
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass
