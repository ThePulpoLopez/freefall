"""Live input injection on Windows with SendInput. Only used with --live.

The Windows twin of `quartz.py`. Every input we send carries OUR_TAG in
dwExtraInfo, so the low-level hooks in `win_interrupt.py` can tell agent
input from the user's.

Coordinates are global physical pixels: the process is per-monitor DPI aware
(see osplatform.enable_dpi_awareness), so a display's rect, the cursor and the
screenshot all share one pixel space.

Key names are the shared grammar from `keys.py` (mac-style names, with the
Windows aliases ctrl/alt/win already mapping to control/option/cmd):
  cmd -> Windows key, option -> Alt, control -> Ctrl.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from .events import OSEvent
from .quartz import OUR_TAG, DryRunBackend  # noqa: F401  (DryRunBackend re-exported)

user32 = ctypes.WinDLL("user32", use_last_error=True)

ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

WHEEL_DELTA = 120

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79

MAPVK_VK_TO_VSC = 0


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.VkKeyScanExW.argtypes = (wintypes.WCHAR, wintypes.HKL)
user32.VkKeyScanExW.restype = ctypes.c_short
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetKeyboardLayout.argtypes = (wintypes.DWORD,)
user32.GetKeyboardLayout.restype = wintypes.HKL

# Shared key names (keys.py) -> Windows virtual-key codes.
VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN = 0x10, 0x11, 0x12, 0x5B, 0x5C
VK_RSHIFT, VK_RCONTROL, VK_RMENU = 0xA1, 0xA3, 0xA5
VK_RETURN, VK_TAB = 0x0D, 0x09

NAMED_VK: dict[str, int] = {
    "return": VK_RETURN, "tab": VK_TAB, "space": 0x20, "delete": 0x08, "escape": 0x1B,
    "forwarddelete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "help": 0x2D, "capslock": 0x14,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD,
    "cmd": VK_LWIN, "shift": VK_SHIFT, "option": VK_MENU, "control": VK_CONTROL,
    "rightcmd": VK_RWIN, "rightshift": VK_RSHIFT, "rightoption": VK_RMENU, "rightcontrol": VK_RCONTROL,
}
# The Mac-only fn key has no Windows virtual key: it is accepted and ignored.
NO_VK = {"fn"}

EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, VK_LWIN, VK_RWIN, VK_RCONTROL, VK_RMENU,
            0xAD, 0xAE, 0xAF}

# VkKeyScan shift-state bits -> the modifier key that provides them.
SHIFT_STATE_VKS = ((1, VK_SHIFT), (2, VK_CONTROL), (4, VK_MENU))
MODIFIER_VKS = {VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN, VK_RSHIFT, VK_RCONTROL, VK_RMENU}


def _foreground_layout() -> int:
    hwnd = user32.GetForegroundWindow()
    tid = user32.GetWindowThreadProcessId(hwnd, None) if hwnd else 0
    return user32.GetKeyboardLayout(tid) or 0


def virtual_screen() -> tuple[int, int, int, int]:
    """(x, y, width, height) of the whole virtual desktop, physical pixels."""
    g = user32.GetSystemMetrics
    return g(SM_XVIRTUALSCREEN), g(SM_YVIRTUALSCREEN), g(SM_CXVIRTUALSCREEN), g(SM_CYVIRTUALSCREEN)


def normalize(x: float, y: float, vs: tuple[int, int, int, int]) -> tuple[int, int]:
    """Global pixel -> SendInput absolute coordinate (0..65535 over the virtual desktop)."""
    vx, vy, vw, vh = vs
    nx = round((x - vx) * 65535 / max(1, vw - 1))
    ny = round((y - vy) * 65535 / max(1, vh - 1))
    return min(65535, max(0, nx)), min(65535, max(0, ny))


def key_input(vk: int, up: bool) -> INPUT:
    scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC) & 0xFF
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(vk, scan, flags, 0, OUR_TAG)
    return inp


def unicode_inputs(text: str) -> list[INPUT]:
    out: list[INPUT] = []
    units = text.encode("utf-16-le")
    for i in range(0, len(units), 2):
        unit = int.from_bytes(units[i : i + 2], "little")
        if unit == 0x0D:  # \r\n -> one Return
            continue
        if unit in (0x0A, 0x09):  # many apps ignore VK_PACKET newlines/tabs: send the real key
            vk = VK_RETURN if unit == 0x0A else VK_TAB
            out += [key_input(vk, False), key_input(vk, True)]
            continue
        for up in (False, True):
            inp = INPUT(type=INPUT_KEYBOARD)
            inp.ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0), 0, OUR_TAG)
            out.append(inp)
    return out


BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


class Win32Backend:
    name = "sendinput"

    def __init__(self) -> None:
        from ..osplatform import enable_dpi_awareness

        enable_dpi_awareness()
        self.buttons_down: set[str] = set()
        # key name -> (vk, extra modifier vks we pressed for its layout layer)
        self.down: dict[str, tuple[int, tuple[int, ...]]] = {}
        self.held_mods: set[int] = set()

    # ---------------------------------------------------------------- send
    def _send(self, inputs: list[INPUT]) -> None:
        if not inputs:
            return
        arr = (INPUT * len(inputs))(*inputs)
        sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
        if sent != len(inputs):
            # 0 = blocked by UIPI (target runs elevated) or the desktop is locked.
            err = ctypes.get_last_error()
            raise OSError(err, "SendInput was blocked (is the target app running as administrator, "
                               "or is the screen locked?)")

    def _cursor(self) -> tuple[float, float]:
        p = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        return float(p.x), float(p.y)

    def _mouse(self, flags: int, x: float | None = None, y: float | None = None, data: int = 0) -> INPUT:
        inp = INPUT(type=INPUT_MOUSE)
        dx = dy = 0
        if x is not None and y is not None:
            dx, dy = normalize(x, y, virtual_screen())
            flags |= MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        inp.mi = MOUSEINPUT(dx, dy, ctypes.c_ulong(data & 0xFFFFFFFF).value, flags, 0, OUR_TAG)
        return inp

    def _move(self, x: float, y: float) -> None:
        self._send([self._mouse(0, x, y)])
        # Absolute SendInput rounds through 0..65535; pin the exact pixel.
        user32.SetCursorPos(int(round(x)), int(round(y)))

    # ---------------------------------------------------------------- keys
    def character_stroke(self, key: str) -> tuple[int, int]:
        """(virtual key, VkKeyScan shift state) that type `key` on the active layout.

        Never substitutes US positions when the layout cannot produce it."""
        res = user32.VkKeyScanExW(key, _foreground_layout())
        if res == -1 or res & 0xFF == 0xFF:
            raise ValueError("unavailable key in active layout")
        return res & 0xFF, (res >> 8) & 0xFF

    def _key(self, e: OSEvent, down: bool) -> None:
        name = e.key or ""
        if name in NO_VK:
            return
        if down:
            extra: tuple[int, ...] = ()
            if name in NAMED_VK:
                vk = NAMED_VK[name]
            elif len(name) == 1:
                vk, state = self.character_stroke(name)
                # Layer modifiers the layout needs ("+" is Shift+= on US), unless held already.
                held = self.held_mods
                extra = tuple(m for bit, m in SHIFT_STATE_VKS if state & bit and m not in held
                              and not (m == VK_SHIFT and VK_RSHIFT in held)
                              and not (m == VK_CONTROL and VK_RCONTROL in held)
                              and not (m == VK_MENU and VK_RMENU in held))
            else:
                raise ValueError(f"no Windows key for {name!r}")
            self._send([key_input(m, False) for m in extra] + [key_input(vk, False)])
            self.down[name] = (vk, extra)
            if vk in MODIFIER_VKS:
                self.held_mods.add(vk)
            return
        # A key goes up with the code and layer modifiers it went down with.
        vk, extra = self.down.pop(name, (None, ()))
        if vk is None:
            vk = NAMED_VK.get(name) if name in NAMED_VK else (self.character_stroke(name)[0] if len(name) == 1 else None)
            if vk is None:
                return
        self._send([key_input(vk, True)] + [key_input(m, True) for m in reversed(extra)])
        self.held_mods.discard(vk)

    # ---------------------------------------------------------------- post
    def post(self, e: OSEvent) -> None:
        if e.kind == "sleep":
            time.sleep(e.ms / 1000.0)
            return
        if e.kind in {"mouse_move", "mouse_drag"}:
            if e.x is not None and e.y is not None:
                self._move(e.x, e.y)
            return
        if e.kind in {"mouse_down", "mouse_up"}:
            if e.x is not None and e.y is not None:
                cx, cy = self._cursor()
                if (round(cx), round(cy)) != (round(e.x), round(e.y)):
                    self._move(e.x, e.y)
            down_f, up_f = BUTTON_FLAGS[e.button]
            self._send([self._mouse(down_f if e.kind == "mouse_down" else up_f)])
            if e.kind == "mouse_down":
                self.buttons_down.add(e.button)
            else:
                self.buttons_down.discard(e.button)
            return
        if e.kind in {"key_down", "key_up"}:
            self._key(e, e.kind == "key_down")
            return
        if e.kind == "unicode":
            self._send(unicode_inputs(e.text or ""))
            time.sleep(0.004)
            return
        if e.kind == "scroll":
            if e.x is not None and e.y is not None:
                self._move(e.x, e.y)
            inputs = []
            # Same sign convention as CGEvent line units: dy < 0 scrolls down,
            # which is a negative WHEEL_DELTA on Windows too. Horizontal: CGEvent
            # dx < 0 scrolls right, HWHEEL > 0 scrolls right.
            if e.dy:
                inputs.append(self._mouse(MOUSEEVENTF_WHEEL, data=e.dy * WHEEL_DELTA))
            if e.dx:
                inputs.append(self._mouse(MOUSEEVENTF_HWHEEL, data=-e.dx * WHEEL_DELTA))
            self._send(inputs)
            return
        raise ValueError(f"unknown event kind {e.kind}")
