"""Windows live input, end to end, against a window this test owns.

Opens a small Tk window, injects real SendInput events through Win32Backend
(click, typing with layout layers, a shortcut, scroll) and checks the window
received them. Also checks the hooks tell our tagged input from the user's.
Skipped unless on Windows with FREEFALL_LIVE_TESTS=1, since it moves the
real pointer for a moment.
"""
from __future__ import annotations

import os
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("FREEFALL_LIVE_TESTS") != "1",
    reason="Windows live input test (set FREEFALL_LIVE_TESTS=1)",
)


def test_sendinput_reaches_a_real_window():
    import tkinter as tk

    from freefall.act.events import OSEvent
    from freefall.act.keys import KEY_CODES
    from freefall.act.win32 import Win32Backend
    from freefall.act.win_interrupt import WindowsInputMonitor
    from freefall.safety.killswitch import KillSwitch

    backend = Win32Backend()  # DPI aware before Tk creates its window
    seen: list[str] = []
    root = tk.Tk()
    root.title("freefall-live-test")
    root.geometry("420x220+200+200")
    root.attributes("-topmost", True)
    entry = tk.Entry(root, width=40)
    entry.pack(pady=20)
    text = tk.Text(root, height=4)
    text.pack()
    root.bind_all("<Button-1>", lambda e: seen.append("click"))
    root.bind_all("<MouseWheel>", lambda e: seen.append(f"wheel{e.delta}"))
    root.bind_all("<Control-a>", lambda e: seen.append("ctrl+a"))

    def pump(sec=0.3):
        end = time.time() + sec
        while time.time() < end:
            root.update()
            time.sleep(0.01)

    pump(0.5)
    root.focus_force()
    pump()
    x = entry.winfo_rootx() + entry.winfo_width() // 2
    y = entry.winfo_rooty() + entry.winfo_height() // 2

    monitor = WindowsInputMonitor(KillSwitch())
    untagged: list[str] = []
    real_handle = monitor.handle

    def spy(kind, keycode, tagged, now=None):
        if not tagged and kind != "mouse_move":  # the person may nudge the mouse meanwhile
            untagged.append(kind)
        return real_handle(kind, keycode, tagged, now)

    monitor.handle = spy
    monitor.start()
    assert monitor.error is None
    try:
        for ev in (OSEvent("mouse_move", x, y), OSEvent("mouse_down", x, y), OSEvent("mouse_up", x, y)):
            backend.post(ev)
        pump()
        assert "click" in seen
        backend.post(OSEvent("unicode", text="Hola ñ @ 😀"))
        pump()
        # layout layers: "@" needs AltGr on es-ES, "+" needs Shift on en-US
        for ch in "@+":
            backend.post(OSEvent("key_down", key=ch, keycode=0))
            backend.post(OSEvent("key_up", key=ch, keycode=0))
        pump()
        assert entry.get() == "Hola ñ @ 😀@+", entry.get()
        backend.post(OSEvent("key_down", key="control", keycode=KEY_CODES["control"]))
        backend.post(OSEvent("key_down", key="a", keycode=KEY_CODES["a"]))
        backend.post(OSEvent("key_up", key="a", keycode=KEY_CODES["a"]))
        backend.post(OSEvent("key_up", key="control", keycode=KEY_CODES["control"]))
        pump()
        assert "ctrl+a" in seen
        tx = text.winfo_rootx() + 20
        ty = text.winfo_rooty() + 20
        backend.post(OSEvent("scroll", tx, ty, dy=-2))
        pump()
        assert any(s.startswith("wheel-") for s in seen), seen
        # Everything above was tagged: the hooks counted none of it as user input.
        assert untagged == []
    finally:
        monitor.stop()
        root.destroy()
