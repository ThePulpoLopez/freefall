"""Windows low-level hooks: real user input interrupts the agent, Esc x2 kills.

The Windows twin of `interrupt.py`. WH_KEYBOARD_LL and WH_MOUSE_LL hooks on a
thread of their own with a message loop. They only observe: every event is
passed on with CallNextHookEx, never modified or blocked. Our own injected
input carries OUR_TAG in dwExtraInfo and is ignored. No permission needed.
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

from .interrupt import ESC_KEYCODE, UserInputMonitor
from .quartz import OUR_TAG

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_QUIT = 0x0012
WM_KEYDOWN, WM_SYSKEYDOWN = 0x0100, 0x0104
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN, WM_XBUTTONDOWN = 0x0201, 0x0204, 0x0207, 0x020B
WM_MOUSEWHEEL, WM_MOUSEHWHEEL = 0x020A, 0x020E
VK_ESCAPE = 0x1B

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
kernel32.GetModuleHandleW.restype = wintypes.HMODULE

MOUSE_KINDS = {
    WM_LBUTTONDOWN: "mouse_down", WM_RBUTTONDOWN: "mouse_down", WM_MBUTTONDOWN: "mouse_down",
    WM_XBUTTONDOWN: "mouse_down", WM_MOUSEWHEEL: "scroll", WM_MOUSEHWHEEL: "scroll", WM_MOUSEMOVE: "mouse_move",
}


class WindowsInputMonitor(UserInputMonitor):
    """Same contract as UserInputMonitor (handle, idle_for, start, stop, error)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._tid: int | None = None
        self._procs: list = []  # keep the ctypes callbacks alive

    def _run(self) -> None:
        def on_key(code, wparam, lparam):
            if code == 0 and wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                k = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                try:
                    self.handle("key_down", ESC_KEYCODE if k.vkCode == VK_ESCAPE else int(k.vkCode) | 0x10000,
                                k.dwExtraInfo == OUR_TAG)
                except Exception:
                    pass
            return user32.CallNextHookEx(None, code, wparam, lparam)

        def on_mouse(code, wparam, lparam):
            kind = MOUSE_KINDS.get(wparam) if code == 0 else None
            if kind:
                m = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                try:
                    self.handle(kind, None, m.dwExtraInfo == OUR_TAG)
                except Exception:
                    pass
            return user32.CallNextHookEx(None, code, wparam, lparam)

        kproc, mproc = HOOKPROC(on_key), HOOKPROC(on_mouse)
        self._procs = [kproc, mproc]
        module = kernel32.GetModuleHandleW(None)
        khook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, kproc, module, 0)
        mhook = user32.SetWindowsHookExW(WH_MOUSE_LL, mproc, module, 0)
        if not khook or not mhook:
            self.error = f"could not install the input hooks (error {ctypes.get_last_error()})"
            for h in (khook, mhook):
                if h:
                    user32.UnhookWindowsHookEx(h)
            self._ready.set()
            return
        self._tid = kernel32.GetCurrentThreadId()
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            user32.UnhookWindowsHookEx(khook)
            user32.UnhookWindowsHookEx(mhook)

    def start(self) -> "WindowsInputMonitor":
        self._thread = threading.Thread(target=self._run, name="freefall-input-hooks", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)
        return self

    def stop(self) -> None:
        if self._tid is not None:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            self._tid = None
