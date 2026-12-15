"""Pick the live input backend and the user-input monitor for this OS."""
from __future__ import annotations

from ..osplatform import IS_WINDOWS


def live_backend():
    if IS_WINDOWS:
        from .win32 import Win32Backend

        return Win32Backend()
    from .quartz import QuartzBackend

    return QuartzBackend()


def input_monitor(*args, **kwargs):
    if IS_WINDOWS:
        from .win_interrupt import WindowsInputMonitor

        return WindowsInputMonitor(*args, **kwargs)
    from .interrupt import UserInputMonitor

    return UserInputMonitor(*args, **kwargs)
