"""Speech to text on this computer with Whisper (faster-whisper): no key, no
account, the audio never leaves the PC.

Spec: whisper:<size>  (auto, tiny, base, small, medium, large-v3-turbo...)
"auto" picks large-v3-turbo on an NVIDIA GPU and small on the CPU. The model
is downloaded once (Hugging Face cache) and kept in memory.

Language: FREEFALL_VOICE_LANG (e.g. "es"), else the system's language, else
Whisper's own detection.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time

import numpy as np

_models: dict[str, tuple[object, str]] = {}
_lock = threading.Lock()


def _add_cuda_dlls() -> None:
    """pip's nvidia-cublas/cudnn wheels put their DLLs where Windows does not look."""
    if sys.platform != "win32":
        return
    import importlib.util

    for pkg in ("nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_runtime"):
        try:
            spec = importlib.util.find_spec(pkg)
        except (ImportError, ValueError):
            spec = None
        for root in (spec.submodule_search_locations or []) if spec else []:
            for sub in ("bin", "lib"):
                path = os.path.join(root, sub)
                if os.path.isdir(path):
                    os.add_dll_directory(path)
                    os.environ["PATH"] = path + os.pathsep + os.environ.get("PATH", "")


def system_language() -> str | None:
    lang = os.environ.get("FREEFALL_VOICE_LANG", "").strip().lower()
    if lang:
        return None if lang == "auto" else lang
    try:
        if sys.platform == "win32":
            import ctypes

            buf = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85):
                return buf.value.split("-")[0].lower() or None
        import locale

        code = (locale.getlocale()[0] or "").split("_")[0].lower()
        return code if len(code) == 2 else None
    except Exception:
        return None


def load(size: str = "auto"):
    """(model, device). Loads once per size; safe from any thread."""
    with _lock:
        if size in _models:
            return _models[size]
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError("local voice needs faster-whisper: .venv\\Scripts\\pip install faster-whisper") from exc
        _add_cuda_dlls()
        attempts = []
        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                attempts.append(("cuda", "float16", "large-v3-turbo" if size == "auto" else size))
        except Exception:
            pass
        attempts.append(("cpu", "int8", "small" if size == "auto" else size))
        error = None
        for device, compute, name in attempts:
            try:
                model = WhisperModel(name, device=device, compute_type=compute)
                if device == "cuda":  # CUDA libraries load lazily: fail here, not on the first command
                    list(model.transcribe(np.zeros(16000, dtype=np.float32), language="en")[0])
                _models[size] = (model, f"{name} on {'GPU' if device == 'cuda' else 'CPU'}")
                return _models[size]
            except Exception as exc:
                error = exc
        raise RuntimeError(f"could not load Whisper: {error}")


def transcribe_pcm(pcm: bytes, rate: int, size: str = "auto", language: str | None = "system") -> str:
    model, _ = load(size)
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    if rate != 16000:
        n = int(len(audio) * 16000 / rate)
        audio = np.interp(np.linspace(0, len(audio), n, endpoint=False), np.arange(len(audio)), audio)
        audio = audio.astype(np.float32)
    lang = system_language() if language == "system" else language
    segments, _ = model.transcribe(audio, language=lang, beam_size=5, vad_filter=True,
                                   condition_on_previous_text=False)
    return " ".join(s.text.strip() for s in segments).strip()


def transcribe_wav(path: str, size: str = "auto") -> str:
    import wave

    with wave.open(path, "rb") as w:
        rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
        pcm = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("expected 16-bit WAV")
    if channels > 1:
        pcm = np.frombuffer(pcm, dtype=np.int16).reshape(-1, channels).mean(axis=1).astype(np.int16).tobytes()
    return transcribe_pcm(pcm, rate, size)


class LocalWhisper:
    def __init__(self, size: str = ""):
        self.size = size or "auto"
        self.name = f"whisper:{self.size}"
        self.last_ms = 0.0

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        t0 = time.perf_counter()
        text = await asyncio.to_thread(transcribe_pcm, pcm, rate, self.size)
        self.last_ms = (time.perf_counter() - t0) * 1000
        return text
