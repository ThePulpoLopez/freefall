"""Microphones for the tray app: list them, record from the chosen one, play back.

Devices are listed through WASAPI (full names, one entry per device) and
remembered by name, because device numbers change between reboots. Audio is
recorded at the device's own rate and channel count, then turned into 16 kHz
mono, which is what speech to text wants.
"""
from __future__ import annotations

import numpy as np

RATE = 16000
DEFAULT = ""  # the Windows default input


def _sd():
    import sounddevice as sd

    return sd


def _wasapi() -> int | None:
    for i, api in enumerate(_sd().query_hostapis()):
        if "WASAPI" in api["name"]:
            return i
    return None


def list_mics() -> list[str]:
    sd, api = _sd(), _wasapi()
    names = []
    for d in sd.query_devices():
        if d["max_input_channels"] > 0 and (api is None or d["hostapi"] == api) and d["name"] not in names:
            names.append(d["name"])
    return names


def default_mic() -> str:
    sd, api = _sd(), _wasapi()
    try:
        idx = sd.query_hostapis(api)["default_input_device"] if api is not None else sd.default.device[0]
        return sd.query_devices(idx)["name"] if idx is not None and idx >= 0 else ""
    except Exception:
        return ""


def device_for(name: str) -> int | None:
    """Device index for a saved name (None = the Windows default)."""
    if not name:
        return None
    sd, api = _sd(), _wasapi()
    devices = list(enumerate(sd.query_devices()))
    for i, d in devices:
        if d["max_input_channels"] > 0 and d["name"] == name and (api is None or d["hostapi"] == api):
            return i
    for i, d in devices:  # older drivers: the MME name is cut to 31 characters
        if d["max_input_channels"] > 0 and name.startswith(d["name"]):
            return i
    raise ValueError(f"microphone {name!r} is not connected")


class Recorder:
    """Records from one microphone until stopped; `level` is the live loudness 0..1."""

    def __init__(self, name: str = DEFAULT):
        sd = _sd()
        self.device = device_for(name)
        info = sd.query_devices(self.device if self.device is not None else sd.default.device[0], "input")
        self.rate = int(info["default_samplerate"])
        self.channels = max(1, min(2, int(info["max_input_channels"])))
        self.chunks: list[np.ndarray] = []
        self.level = 0.0
        self.stream = sd.InputStream(device=self.device, samplerate=self.rate, channels=self.channels,
                                     dtype="float32", callback=self._cb)

    def _cb(self, data, frames, t, status) -> None:
        mono = data.mean(axis=1) if data.ndim > 1 else data
        self.chunks.append(mono.copy())
        peak = float(np.abs(mono).max()) if len(mono) else 0.0
        self.level = max(peak, self.level * 0.85)

    def __enter__(self) -> "Recorder":
        self.stream.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stream.stop()
        self.stream.close()

    def audio(self) -> np.ndarray:
        """What was recorded, at the device's own rate, mono float32."""
        return np.concatenate(self.chunks) if self.chunks else np.zeros(0, dtype=np.float32)

    def pcm16k(self) -> bytes:
        """16 kHz mono 16-bit PCM for speech to text."""
        audio = self.audio()
        if self.rate != RATE and len(audio):
            n = int(len(audio) * RATE / self.rate)
            audio = np.interp(np.linspace(0, len(audio), n, endpoint=False), np.arange(len(audio)), audio)
        return (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes()


def play(audio: np.ndarray, rate: int) -> None:
    """Play back on the default output and wait until it ends."""
    sd = _sd()
    sd.play(audio, rate)
    sd.wait()
