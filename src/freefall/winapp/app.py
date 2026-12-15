"""Freefall for Windows: a tray icon and a small task window.

- Type a task and press Run, or hold Ctrl+Space and speak.
- Dry run by default: Freefall plans every click and key and posts nothing.
  Live mode (tray menu) asks first; Esc twice stops a live run at any time.
- Settings: pick a model and paste its key; keys go to Windows Credential
  Manager and only to the task process the app starts.
- Freefall's own windows are hidden from screen capture, so the model never
  sees them.
"""
from __future__ import annotations

import ctypes
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .. import __version__
from ..osplatform import enable_dpi_awareness
from ..winstore import app_dir, get_secret, load_settings, save_settings, set_secret
from .runner import CREATE_NO_WINDOW, DEFAULT_MODELS, TaskRun, build_command, child_python, provider_spec

PROVIDERS = ["demo", "claude-sub", "chatgpt-sub", "openrouter", "openai", "anthropic", "gemini",
             "local"]
PROVIDER_LABELS = {
    "demo": "Demo (scripted, no key)",
    "claude-sub": "Claude subscription (Pro/Max, via Claude Code)",
    "chatgpt-sub": "ChatGPT subscription (Plus/Pro, via Codex)",
    "openrouter": "OpenRouter API key (one key, many models)", "openai": "OpenAI API key",
    "anthropic": "Anthropic API key", "gemini": "Google Gemini API key (free tier available)",
    "local": "Local (Ollama)",
}
SUBSCRIPTIONS = {"claude-sub": "claude-cli", "chatgpt-sub": "codex-cli"}
MODEL_HINTS = {"claude-sub": "haiku (fastest), sonnet or opus", "chatgpt-sub": "a model your plan offers in Codex",
               "gemini": "free tier: Google may use the screenshots to improve its products"}
KEY_FOR = {"openrouter": "OPENROUTER_API_KEY", "openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
           "gemini": "GEMINI_API_KEY"}
WDA_EXCLUDEFROMCAPTURE = 0x11
ACCENT = "#ff5a36"


def hide_from_capture(win: tk.Misc) -> None:
    """Keep this window out of screenshots (Windows 10 2004+). Best effort.
    FREEFALL_SHOW_IN_CAPTURE=1 leaves it visible (for docs and screenshots)."""
    if os.environ.get("FREEFALL_SHOW_IN_CAPTURE") == "1":
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


def tray_image(live: bool):
    from PIL import Image, ImageDraw

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, size - 2, size - 2), radius=16, fill=ACCENT if live else "#2b2f36")
    # a falling drop: Freefall's mark
    d.ellipse((20, 26, 44, 50), fill="white")
    d.polygon([(32, 10), (22, 32), (42, 32)], fill="white")
    return img


class SettingsDialog(tk.Toplevel):
    def __init__(self, app: "FreefallApp"):
        super().__init__(app.root)
        self.app = app
        self.title("Freefall settings")
        self.resizable(False, False)
        self.attributes("-topmost", True)
        s = app.settings
        pad = {"padx": 10, "pady": 4}
        frm = ttk.Frame(self, padding=12)
        frm.grid()

        ttk.Label(frm, text="Model provider").grid(row=0, column=0, sticky="w", **pad)
        self.provider = tk.StringVar(value=PROVIDER_LABELS.get(s.get("provider", "demo"), PROVIDER_LABELS["demo"]))
        box = ttk.Combobox(frm, textvariable=self.provider, values=[PROVIDER_LABELS[p] for p in PROVIDERS],
                           state="readonly", width=38)
        box.grid(row=0, column=1, **pad)
        box.bind("<<ComboboxSelected>>", lambda e: self._refresh())

        ttk.Label(frm, text="Model").grid(row=1, column=0, sticky="w", **pad)
        self.model = tk.StringVar(value=s.get("model", ""))
        ttk.Entry(frm, textvariable=self.model, width=40).grid(row=1, column=1, **pad)
        self.model_hint = ttk.Label(frm, foreground="#666")
        self.model_hint.grid(row=2, column=1, sticky="w", padx=10)

        ttk.Label(frm, text="API key").grid(row=3, column=0, sticky="w", **pad)
        self.key = tk.StringVar()
        self.key_entry = ttk.Entry(frm, textvariable=self.key, show="•", width=40)
        self.key_entry.grid(row=3, column=1, **pad)
        self.key_hint = ttk.Label(frm, foreground="#666", wraplength=420, justify="left")
        self.key_hint.grid(row=4, column=1, sticky="w", padx=10)
        self.signin = ttk.Button(frm, text="Sign in...", command=self._sign_in)
        self.signin.grid(row=3, column=2, padx=(0, 10))
        self.signin.grid_remove()

        ttk.Label(frm, text="OpenAI key (optional)").grid(row=5, column=0, sticky="w", **pad)
        self.okey = tk.StringVar()
        ttk.Entry(frm, textvariable=self.okey, show="•", width=40).grid(row=5, column=1, **pad)
        saved = "saved" if get_secret("OPENAI_API_KEY") else "not saved"
        ttk.Label(frm, foreground="#666", text=f"Only for the smarter safety checker ({saved}).").grid(
            row=6, column=1, sticky="w", padx=10)

        ttk.Label(frm, text="Screen").grid(row=7, column=0, sticky="w", **pad)
        self.display = tk.IntVar(value=int(s.get("display", 0) or 0))
        ttk.Spinbox(frm, from_=0, to=8, textvariable=self.display, width=5).grid(row=7, column=1, sticky="w", **pad)
        ttk.Label(frm, foreground="#666", text="0 or 1 = main screen (where Start and new apps open), 2+ = others.").grid(
            row=8, column=1, sticky="w", padx=10)

        ttk.Label(frm, text="Push to talk").grid(row=9, column=0, sticky="w", **pad)
        self.hotkey = tk.StringVar(value=s.get("hotkey", "ctrl+space"))
        ttk.Entry(frm, textvariable=self.hotkey, width=20).grid(row=9, column=1, sticky="w", **pad)
        ttk.Label(frm, foreground="#666", text="Hold it, speak, release. Speech is turned into text on this PC "
                                               "(Whisper): no key, the audio never leaves it.").grid(
            row=10, column=1, sticky="w", padx=10)

        # Microphone: pick one by name, test it (record, hear it back, see what Whisper understood).
        ttk.Label(frm, text="Microphone").grid(row=11, column=0, sticky="w", **pad)
        self.mic = tk.StringVar()
        self.mic_box = ttk.Combobox(frm, textvariable=self.mic, state="readonly", width=52)
        self.mic_box.grid(row=11, column=1, sticky="w", **pad)
        self.test_btn = ttk.Button(frm, text="Test", command=self._test_mic)
        self.test_btn.grid(row=11, column=2, padx=(0, 10))
        self.level = ttk.Progressbar(frm, maximum=1.0, length=280)
        self.level.grid(row=12, column=1, sticky="w", padx=10)
        self.mic_hint = ttk.Label(frm, foreground="#666", wraplength=420, justify="left",
                                  text="Test records 4 seconds, plays them back, and shows what was understood.")
        self.mic_hint.grid(row=13, column=1, sticky="w", padx=10)
        self._fill_mics(s.get("mic", ""))

        btns = ttk.Frame(frm)
        btns.grid(row=14, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(btns, text="Save", command=self._save).pack(side="right", padx=4)
        self._refresh()
        self.after(50, lambda: hide_from_capture(self))

    def _fill_mics(self, saved: str) -> None:
        try:
            from . import mic

            names = mic.list_mics()
            default = mic.default_mic()
        except Exception as exc:
            names, default = [], ""
            self.mic_hint.config(text=f"No microphones: {exc}")
        self._default_label = f"Windows default ({default or 'none'})"
        self.mic_box.config(values=[self._default_label] + names)
        self.mic.set(saved if saved in names else self._default_label)
        if saved and saved not in names:
            self.mic_hint.config(text=f"{saved!r} is not connected now: using the Windows default.")

    def _chosen_mic(self) -> str:
        return "" if self.mic.get() == self._default_label else self.mic.get()

    def _test_mic(self) -> None:
        from . import mic

        name = self._chosen_mic()
        self.test_btn.state(["disabled"])
        self.mic_hint.config(text="Recording 4 seconds: say something...")
        state = {"rec": None, "done": False}

        def work():
            try:
                with mic.Recorder(name) as rec:
                    state["rec"] = rec
                    time.sleep(4.0)
                audio = rec.audio()
                peak = float(abs(audio).max()) if len(audio) else 0.0
                self.app.later(lambda: self.winfo_exists() and self.mic_hint.config(
                    text="Playing it back..." if peak > 0.01 else "Playing it back... (very quiet: is this the right microphone?)"))
                mic.play(audio, rec.rate)
                from ..audio import local_whisper

                heard = local_whisper.transcribe_pcm(rec.pcm16k(), mic.RATE) if peak > 0.01 else ""
                msg = f"Understood: “{heard}”" if heard else "Nothing was understood. Try another microphone or speak closer."
            except Exception as exc:
                msg = f"Microphone error: {exc}"
            state["done"] = True

            def show():
                if self.winfo_exists():
                    self.mic_hint.config(text=msg)
                    self.test_btn.state(["!disabled"])
                    self.level["value"] = 0

            self.app.later(show)

        def meter():
            if not self.winfo_exists() or state["done"]:
                return
            rec = state["rec"]
            self.level["value"] = rec.level if rec is not None else 0
            self.after(50, meter)

        threading.Thread(target=work, daemon=True).start()
        meter()

    def _provider(self) -> str:
        label = self.provider.get()
        return next((p for p, lab in PROVIDER_LABELS.items() if lab == label), "demo")

    def _refresh(self) -> None:
        p = self._provider()
        default = DEFAULT_MODELS.get(p, "")
        hint = ("Default: " + default) if default and p != "demo" else ("Required, e.g. qwen3-vl" if p == "local" else "")
        if p in MODEL_HINTS:
            hint += f" ({MODEL_HINTS[p]})"
        self.model_hint.config(text=hint)
        account = KEY_FOR.get(p)
        self.signin.grid_remove()
        if p in SUBSCRIPTIONS:
            self.key_entry.state(["disabled"])
            self.key_hint.config(text="No API key: uses your subscription. Checking sign-in...")
            self._check_subscription(p)
            return
        if account:
            self.key_entry.state(["!disabled"])
            have = get_secret(account) is not None
            self.key_hint.config(text=f"{account}: {'saved in Windows Credential Manager' if have else 'not saved yet'}."
                                      " Leave empty to keep it.")
        else:
            self.key_entry.state(["disabled"])
            self.key_hint.config(text="No key needed.")

    def _check_subscription(self, p: str) -> None:
        def work():
            from ..providers import subscriptions

            vendor = SUBSCRIPTIONS[p]
            status, fix = dict((v, (s, f)) for v, s, f in subscriptions.all_status()).get(
                vendor, ("not available in this build", None))

            def show():
                if not self.winfo_exists() or self._provider() != p:
                    return
                self.key_hint.config(text=f"No API key: uses your subscription. {status}."
                                          + (f"\n{fix}" if fix else ""))
                if fix and "not installed" not in status:
                    self.signin.grid()

            self.app.later(show)

        threading.Thread(target=work, daemon=True).start()

    def _sign_in(self) -> None:
        """Open a console with the vendor's own sign-in; the CLI keeps the login."""
        from ..providers.claude_cli import claude_path
        from ..providers.codex_cli import codex_path

        p = self._provider()
        try:
            if p == "claude-sub":
                argv = [claude_path(), "/login"]
            else:
                argv = [codex_path(), "login"]
        except Exception as exc:
            messagebox.showerror("Freefall", str(exc), parent=self)
            return
        subprocess.Popen(argv, creationflags=0x00000010)  # CREATE_NEW_CONSOLE
        self.key_hint.config(text="Finish signing in in the new window, then reopen Settings.")

    def _save(self) -> None:
        p = self._provider()
        s = dict(self.app.settings)
        s.update(provider=p, model=self.model.get().strip(), display=int(self.display.get() or 0),
                 hotkey=self.hotkey.get().strip() or "ctrl+space", mic=self._chosen_mic())
        try:
            provider_spec(s)
            from .ptt import parse_hotkey

            parse_hotkey(s["hotkey"])
            if self.key.get().strip() and KEY_FOR.get(p):
                set_secret(KEY_FOR[p], self.key.get().strip())
            if self.okey.get().strip():
                set_secret("OPENAI_API_KEY", self.okey.get().strip())
        except (ValueError, OSError) as exc:
            messagebox.showerror("Freefall", str(exc), parent=self)
            return
        if p in SUBSCRIPTIONS and not s.get("subscription_ok"):
            messagebox.showinfo(
                "Freefall: subscription",
                "This uses your own subscription through the vendor's official app, signed in with your account. "
                "It is for your personal use: do not share this setup with others.\n\nEvery turn sends a "
                "screenshot, so it uses your plan's limits (shared with the vendor's chat and coding apps). "
                "Freefall never reads or copies your login.", parent=self)
            s["subscription_ok"] = True
        self.app.apply_settings(s)
        self.destroy()


class FreefallApp:
    def __init__(self):
        enable_dpi_awareness()
        self.settings = load_settings()
        self.settings["live"] = False  # every launch starts in dry run
        self.run: TaskRun | None = None
        self.ui: queue.Queue = queue.Queue()
        self.ptt = None
        self.icon = None

        self.root = tk.Tk()
        self.root.title("Freefall")
        try:
            dpi = ctypes.windll.user32.GetDpiForSystem()
            self.root.tk.call("tk", "scaling", dpi / 72)
        except Exception:
            pass
        self.root.geometry("560x420")
        self.root.minsize(420, 300)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self._build()
        self.root.after(100, self._pump)
        self.root.after(200, lambda: hide_from_capture(self.root))

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        top = ttk.Frame(self.root, padding=(12, 10, 12, 4))
        top.pack(fill="x")
        self.mode = tk.Label(top, font=("Segoe UI", 9, "bold"), padx=8, pady=2)
        self.mode.pack(side="left")
        self.mode.bind("<Button-1>", lambda e: self.set_live(not self.settings.get("live")))
        self.model_label = ttk.Label(top, foreground="#555")
        self.model_label.pack(side="left", padx=8)
        ttk.Button(top, text="Settings", command=self.open_settings).pack(side="right")
        self.live_btn = ttk.Button(top, command=lambda: self.set_live(not self.settings.get("live")))
        self.live_btn.pack(side="right", padx=(0, 6))

        row = ttk.Frame(self.root, padding=(12, 4))
        row.pack(fill="x")
        self.task = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.task, font=("Segoe UI", 11))
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda e: self.start_task())
        self.run_btn = ttk.Button(row, text="Run", command=self.start_task)
        self.run_btn.pack(side="left", padx=(6, 0))
        self.stop_btn = ttk.Button(row, text="Stop", command=self.stop_task, state="disabled")
        self.stop_btn.pack(side="left", padx=(6, 0))

        body = ttk.Frame(self.root, padding=(12, 4, 12, 4))
        body.pack(fill="both", expand=True)
        self.log = tk.Text(body, wrap="word", font=("Consolas", 9), state="disabled", bg="#16181c", fg="#d7dae0",
                           insertbackground="white", relief="flat")
        sb = ttk.Scrollbar(body, command=self.log.yview)
        self.log.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_config("dim", foreground="#7d8590")
        self.log.tag_config("warn", foreground="#ffb454")
        self.log.tag_config("me", foreground="#ffffff")

        self.status = ttk.Label(self.root, padding=(12, 2, 12, 8), foreground="#666")
        self.status.pack(fill="x")
        self._refresh_header()
        entry.focus_set()

    def _refresh_header(self) -> None:
        live = self.settings.get("live")
        self.mode.config(text="LIVE" if live else "DRY RUN", bg=ACCENT if live else "#e8eaed",
                         fg="white" if live else "#333", cursor="hand2")
        self.live_btn.config(text="Back to dry run" if live else "Turn on live (act for real)")
        try:
            spec = provider_spec(self.settings)
        except ValueError as exc:
            spec = f"({exc})"
        self.model_label.config(text=spec)
        hk = self.settings.get("hotkey", "ctrl+space")
        self.status.config(text=f"Hold {hk} to talk · Esc twice stops · this window is hidden from the model")
        if self.icon is not None:
            self.icon.icon = tray_image(bool(live))
            self.icon.title = f"Freefall ({'LIVE' if live else 'dry run'})"
            self.icon.update_menu()

    def write(self, text: str, tag: str | None = None) -> None:
        self.log.config(state="normal")
        self.log.insert("end", text + "\n", tag or ())
        self.log.see("end")
        self.log.config(state="disabled")

    def _pump(self) -> None:
        """Run callbacks queued by other threads on the Tk thread."""
        try:
            while True:
                fn = self.ui.get_nowait()
                fn()
        except queue.Empty:
            pass
        self.root.after(50, self._pump)

    def later(self, fn) -> None:
        self.ui.put(fn)

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self) -> None:
        self.root.withdraw()

    # ------------------------------------------------------------ settings
    def open_settings(self) -> None:
        self.show()
        SettingsDialog(self)

    def apply_settings(self, s: dict) -> None:
        hotkey_changed = (s.get("hotkey") != self.settings.get("hotkey")
                          or s.get("mic", "") != self.settings.get("mic", ""))
        self.settings = s
        save_settings({k: v for k, v in s.items() if k != "live"})
        self._refresh_header()
        if hotkey_changed:
            self._start_ptt()

    def set_live(self, live: bool) -> None:
        if live and not self.settings.get("live"):
            try:
                spec = provider_spec(self.settings)
            except ValueError as exc:
                messagebox.showerror("Freefall", str(exc))
                return
            if spec == "fake:demo":
                messagebox.showinfo("Freefall", "The Demo model does not look at the screen, so it only does dry "
                                                "runs. Pick a real model in Settings first.")
                return
            if not messagebox.askyesno(
                "Freefall: live mode",
                "Live mode moves your mouse and types on this PC.\n\nEsc twice stops it at any time, and so does "
                "the Stop button. Risky steps still ask you first.\n\nTurn on live mode?", icon="warning"):
                return
        self.settings["live"] = live
        self._refresh_header()

    # --------------------------------------------------------------- tasks
    def start_task(self, voice_file: str | None = None, spoken: str | None = None) -> None:
        if self.run is not None and self.run.running:
            self.write("A task is already running. Stop it first.", "warn")
            return
        text = spoken or self.task.get().strip()
        if not text and not voice_file:
            return
        try:
            argv, env = build_command(self.settings, text, bool(self.settings.get("live")), voice_file)
        except (ValueError, OSError) as exc:
            self.write(f"Cannot start: {exc}", "warn")
            return
        self.write(f"\n> {'(voice)' if voice_file else ('🎤 ' + text if spoken else text)}", "me")
        self.run_btn.state(["disabled"])
        self.stop_btn.state(["!disabled"])
        if self.settings.get("live"):
            self.hide()  # get out of the way of the screen the agent drives
        self.run = TaskRun(argv, env, on_output=lambda line: self.later(lambda: self._output(line)),
                           on_confirm=self._confirm_blocking,
                           on_exit=lambda code: self.later(lambda: self._exited(code, voice_file)))

    def _output(self, line: str) -> None:
        tag = "warn" if any(w in line for w in ("DENIED", "warning", "KILL", "error", "refusing")) else None
        if line.startswith("    #") or line.startswith("---") or line[:1].isdigit() and "." in line[:5]:
            tag = "dim"
        self.write(line, tag)

    def _exited(self, code: int, voice_file: str | None) -> None:
        self.write(f"(task ended, exit code {code})", "dim")
        if code == 0 and not self.settings.get("live"):
            self.write("That was a DRY RUN: nothing was clicked or typed. To let Freefall act for real, press "
                       "\"Turn on live\" at the top (Esc twice stops it at any time).", "warn")
        self.run_btn.state(["!disabled"])
        self.stop_btn.state(["disabled"])
        if voice_file:
            try:
                os.unlink(voice_file)
            except OSError:
                pass
        if self.settings.get("live"):
            self.show()

    def _confirm_blocking(self, question: str) -> bool:
        """Called on the reader thread; asks on the Tk thread and waits."""
        done = threading.Event()
        box = {"ok": False}

        def ask():
            box["ok"] = messagebox.askyesno("Freefall: confirm step", f"{question}\n\nRun this step?",
                                            icon="warning", parent=self.root)
            done.set()

        self.later(ask)
        done.wait(65)
        return box["ok"]

    def stop_task(self) -> None:
        if self.run is not None and self.run.running:
            self.write("Stopping...", "warn")
            self.run.stop()

    def run_doctor(self) -> None:
        self.show()
        self.write("\n> freefall doctor", "me")

        def work():
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            r = subprocess.run([child_python(), "-m", "freefall.cli", "doctor"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env=env, creationflags=CREATE_NO_WINDOW,
                               cwd=str(app_dir()))
            self.later(lambda: self.write((r.stdout + r.stderr).rstrip()))

        app_dir().mkdir(parents=True, exist_ok=True)
        threading.Thread(target=work, daemon=True).start()

    # --------------------------------------------------------- push to talk
    def _start_ptt(self) -> None:
        from .ptt import PushToTalk

        if self.ptt:
            self.ptt.stop()
        hotkey = self.settings.get("hotkey", "ctrl+space")
        try:
            mic_name = self.settings.get("mic", "") or "Windows default microphone"
            self.ptt = PushToTalk(hotkey, on_start=lambda: self.later(lambda: self.write(f"listening ({mic_name})...", "dim")),
                                  on_audio=lambda path: self.later(lambda: self._heard(path)),
                                  mic=self.settings.get("mic", "")).start()
        except ValueError as exc:
            self.write(f"Push to talk off: {exc}", "warn")
            return
        if self.ptt.error:
            self.write(f"Push to talk off: {self.ptt.error}", "warn")

    def _heard(self, path: str | None) -> None:
        if path is None:
            if self.ptt and self.ptt.error:
                self.write(self.ptt.error, "warn")
            return
        stt = (self.settings.get("stt") or "").strip()
        if stt and not stt.startswith(("whisper", "local")):
            self.start_task(voice_file=path)  # a cloud speech-to-text chosen in settings.json
            return
        # Default: Whisper on this PC. No key, the audio never leaves the computer.
        self.write("transcribing...", "dim")

        def work():
            from ..audio import local_whisper

            try:
                text = local_whisper.transcribe_wav(path, (stt.split(":", 1) + ["auto"])[1] or "auto")
                error = None
            except Exception as exc:
                text, error = "", str(exc)
            finally:
                try:
                    os.unlink(path)
                except OSError:
                    pass

            def done():
                if error:
                    self.write(f"Voice: {error}", "warn")
                elif not text:
                    self.write("Didn't catch that. Hold the hotkey while you speak.", "dim")
                else:
                    self.start_task(spoken=text)

            self.later(done)

        threading.Thread(target=work, daemon=True).start()

    def _preload_voice(self) -> None:
        """Load Whisper in the background so the first spoken command is quick."""
        stt = (self.settings.get("stt") or "").strip()
        if stt and not stt.startswith(("whisper", "local")):
            return

        def work():
            from ..audio import local_whisper

            try:
                _, where = local_whisper.load((stt.split(":", 1) + ["auto"])[1] or "auto")
                msg, tag = f"Voice ready: Whisper {where}, on this PC. Hold {self.settings.get('hotkey', 'ctrl+space')} and speak.", "dim"
            except Exception as exc:
                msg, tag = f"Voice off: {exc}", "warn"
            self.later(lambda: self.write(msg, tag))

        threading.Thread(target=work, daemon=True).start()

    # ----------------------------------------------------------------- tray
    def _tray(self) -> None:
        import pystray

        def item(text, fn, **kw):
            return pystray.MenuItem(text, lambda icon, it: self.later(fn), **kw)

        menu = pystray.Menu(
            item("Show Freefall", self.show, default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Dry run", lambda i, it: self.later(lambda: self.set_live(False)),
                             checked=lambda it: not self.settings.get("live"), radio=True),
            pystray.MenuItem("Live", lambda i, it: self.later(lambda: self.set_live(True)),
                             checked=lambda it: bool(self.settings.get("live")), radio=True),
            pystray.Menu.SEPARATOR,
            item("Stop task", self.stop_task),
            item("Settings...", self.open_settings),
            item("Check setup (doctor)", self.run_doctor),
            item("Open logs folder", lambda: os.startfile(str(app_dir()))),
            pystray.Menu.SEPARATOR,
            item("Quit", self.quit),
        )
        self.icon = pystray.Icon("freefall", tray_image(False), "Freefall (dry run)", menu)
        threading.Thread(target=self.icon.run, name="freefall-tray", daemon=True).start()

    def quit(self) -> None:
        if self.run is not None and self.run.running:
            self.run.stop()
        if self.ptt:
            self.ptt.stop()
        if self.icon is not None:
            self.icon.stop()
        self.root.destroy()

    def main(self) -> None:
        self._tray()
        self._start_ptt()
        self._preload_voice()
        self.write(f"Freefall {__version__} for Windows. Dry run: nothing is clicked or typed.", "dim")
        if self.settings.get("provider", "demo") == "demo":
            self.write("Using the Demo model. Open Settings to pick a real model and paste its key.", "dim")
        self.root.mainloop()


def _single_instance() -> bool:
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW(None, False, "Local\\FreefallTrayApp")
    return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def main() -> int:
    if sys.platform != "win32":
        print("The Freefall tray app is for Windows. On macOS use Freefall.app.")
        return 2
    if not _single_instance():
        ctypes.windll.user32.MessageBoxW(None, "Freefall is already running (see the tray icon).", "Freefall", 0x40)
        return 0
    FreefallApp().main()
    return 0
