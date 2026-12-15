"""Push to talk for the tray app: hold Ctrl+Space, speak, release.

RegisterHotKey catches the press (and keeps the space out of the focused
app); the release is read with GetAsyncKeyState. The recording goes to a
16 kHz mono WAV with a short silence tail so voice-activity detection closes
the utterance, and the tray runs it with `freefall run --voice-file`.
"""
from __future__ import annotations

import ctypes
import tempfile
import threading
import time
import wave
from ctypes import wintypes
from typing import Callable

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32")

WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
VK_NAMES = {"space": 0x20, "f8": 0x77, "f9": 0x78, "f10": 0x79}
MOD_NAMES = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "win": MOD_WIN}
RATE = 16000


def parse_hotkey(text: str) -> tuple[int, int]:
    mods, vk = 0, None
    for part in text.lower().replace(" ", "").split("+"):
        if part in MOD_NAMES:
            mods |= MOD_NAMES[part]
        elif part in VK_NAMES:
            vk = VK_NAMES[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        else:
            raise ValueError(f"unknown key {part!r} in hotkey {text!r}")
    if vk is None:
        raise ValueError(f"hotkey {text!r} has no main key")
    return mods, vk


class PushToTalk:
    def __init__(self, hotkey: str, on_start: Callable[[], None], on_audio: Callable[[str | None], None]):
        self.mods, self.vk = parse_hotkey(hotkey)
        self.hotkey = hotkey
        self.on_start, self.on_audio = on_start, on_audio
        self.error: str | None = None
        self._tid: int | None = None
        self._ready = threading.Event()

    def start(self) -> "PushToTalk":
        threading.Thread(target=self._loop, name="freefall-ptt", daemon=True).start()
        self._ready.wait(2)
        return self

    def stop(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)

    def _loop(self) -> None:
        if not user32.RegisterHotKey(None, 1, self.mods | MOD_NOREPEAT, self.vk):
            self.error = f"{self.hotkey} is taken by another app"
            self._ready.set()
            return
        self._tid = kernel32.GetCurrentThreadId()
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    self._record()
        finally:
            user32.UnregisterHotKey(None, 1)

    def _record(self) -> None:
        try:
            import sounddevice as sd
        except Exception:
            self.error = "voice needs sounddevice: .venv\\Scripts\\pip install sounddevice"
            self.on_audio(None)
            return
        self.on_start()
        chunks: list[bytes] = []
        started = time.time()
        try:
            with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                   callback=lambda data, *_: chunks.append(bytes(data))):
                while user32.GetAsyncKeyState(self.vk) & 0x8000 and time.time() - started < 60:
                    time.sleep(0.02)
        except Exception as exc:
            self.error = f"microphone: {exc}"
            self.on_audio(None)
            return
        if time.time() - started < 0.3:
            self.on_audio(None)  # a tap, not speech
            return
        pcm = b"".join(chunks) + b"\x00\x00" * (RATE * 8 // 10)  # 0.8 s silence closes the utterance
        fd, path = tempfile.mkstemp(prefix="freefall-ptt-", suffix=".wav")
        with open(fd, "wb") as fh, wave.open(fh, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm)
        self.on_audio(path)
