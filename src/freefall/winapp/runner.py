"""Run one `freefall run` task as a child process for the tray app.

The child is the same CLI you run in a terminal, so the brain, the safety gate
and the kill switch (Esc twice) behave exactly as there. The tray app:
- passes the selected model's key from Windows Credential Manager as the
  child's environment only (never a file, never the command line);
- turns the gate's "[confirm] ... Run it? [y/N]" prompts into a dialog and
  writes the answer to the child's stdin;
- stops the child with FREEFALL_STOP_FILE (held keys are released), and only
  kills it if it does not end within a few seconds.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

from ..cli import APP_KEYS_ENV, APP_PROVIDERS, DEFAULT_PING_MODELS, KEY_ENV_FOR
from ..winstore import app_dir, get_secret

CONFIRM_MARK = "[confirm] "
CONFIRM_END = "[y/N] "
CREATE_NO_WINDOW = 0x08000000

DEFAULT_MODELS = {
    "openrouter": DEFAULT_PING_MODELS["openrouter"].split(":", 1)[1],
    "openai": DEFAULT_PING_MODELS["openai"].split(":", 1)[1],
    "anthropic": DEFAULT_PING_MODELS["anthropic"].split(":", 1)[1],
    "gemini": DEFAULT_PING_MODELS["gemini"].split(":", 1)[1],
    "local": "",
    "demo": "demo",
    # Subscriptions (no API key): models the plans offer through the vendors' CLIs
    "claude-sub": "haiku",
    "chatgpt-sub": "gpt-6-luna",
}


def provider_spec(settings: dict) -> str:
    name = (settings.get("provider") or "demo").lower()
    vendor = APP_PROVIDERS.get(name, name)
    model = (settings.get("model") or "").strip() or DEFAULT_MODELS.get(name, "")
    if vendor == "fake":
        return "fake:demo"
    if not model:
        raise ValueError(f"pick a model name for {name} in Settings")
    return f"{vendor}:{model}"


def child_python() -> str:
    """python.exe next to us (the tray runs under pythonw.exe, which has no stdout)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return str(exe)


def build_command(settings: dict, task: str | None, live: bool, voice_file: str | None = None) -> tuple[list, dict]:
    spec = provider_spec(settings)
    env = dict(os.environ)
    supplied = []
    accounts = {KEY_ENV_FOR.get(APP_PROVIDERS.get((settings.get("provider") or "").lower(), "")), "OPENAI_API_KEY",
                "GEMINI_API_KEY"}
    for account in sorted(a for a in accounts if a):
        value = get_secret(account)
        if value:
            env[account] = value
            supplied.append(account)
    env[APP_KEYS_ENV] = ",".join(supplied)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    decider = settings.get("decider") or ("openai:gpt-6-luna" if "OPENAI_API_KEY" in supplied else "local")
    argv = [child_python(), "-m", "freefall.cli", "run", "--provider", spec, "--decider", decider]
    if settings.get("display"):
        argv += ["--display", str(int(settings["display"]))]
    stt = settings.get("stt") or ("" if "OPENAI_API_KEY" in supplied else
                                  "gemini:gemini-3.5-flash-lite" if "GEMINI_API_KEY" in supplied else "")
    if stt:
        argv += ["--stt", stt]  # a free Gemini API key works for speech to text
    if voice_file:
        argv += ["--voice-file", voice_file]
    else:
        argv += ["--text", task or ""]
    if live:
        argv += ["--live", "--yes-live"]  # the tray asked the person first
    return argv, env


class TaskRun:
    """One running task. Callbacks run on the reader thread."""

    def __init__(self, argv: list, env: dict, on_output: Callable[[str], None],
                 on_confirm: Callable[[str], bool], on_exit: Callable[[int], None]):
        fd, stop = tempfile.mkstemp(prefix="freefall-stop-", suffix=".flag")
        os.close(fd)
        os.unlink(stop)  # the child stops when this file appears
        self.stop_file = stop
        env = {**env, "FREEFALL_STOP_FILE": stop}
        self.on_output, self.on_confirm, self.on_exit = on_output, on_confirm, on_exit
        workdir = app_dir()  # run logs land in %APPDATA%\Freefall\runs
        workdir.mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen(
            argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW, cwd=str(workdir),
        )
        threading.Thread(target=self._read, name="freefall-task-output", daemon=True).start()

    @property
    def running(self) -> bool:
        return self.proc.poll() is None

    def _answer(self, yes: bool) -> None:
        try:
            self.proc.stdin.write(b"y\n" if yes else b"n\n")
            self.proc.stdin.flush()
        except OSError:
            pass

    def _read(self) -> None:
        buf = ""
        out = self.proc.stdout
        while True:
            chunk = out.read1(4096) if hasattr(out, "read1") else out.read(1)
            if not chunk:
                break
            buf += chunk.decode("utf-8", "replace")
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                if line.strip():
                    self.on_output(line.rstrip("\r"))
            if buf.rstrip().endswith(CONFIRM_END.strip()) and CONFIRM_MARK in buf:
                question = buf.split(CONFIRM_MARK, 1)[1].rsplit("Run it?", 1)[0].strip()
                buf = ""
                self.on_output(f"[confirm] {question}")
                self._answer(bool(self.on_confirm(question)))
        if buf.strip():
            self.on_output(buf.strip())
        code = self.proc.wait()
        try:
            os.unlink(self.stop_file)
        except OSError:
            pass
        self.on_exit(code)

    def stop(self, grace_s: float = 5.0) -> None:
        if not self.running:
            return
        Path(self.stop_file).touch()

        def reap() -> None:
            deadline = time.time() + grace_s
            while time.time() < deadline:
                if not self.running:
                    return
                time.sleep(0.1)
            self.proc.kill()

        threading.Thread(target=reap, daemon=True).start()
