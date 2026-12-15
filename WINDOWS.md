# Freefall on Windows

This fork runs Freefall on Windows 10 (2004 or later) and Windows 11: the same Python brain, safety gate and command grammar as on macOS, with Windows input, capture and accessibility underneath, plus a tray app in place of the macOS menu-bar app.

## Install

You need Python 3.11 or later (`winget install Python.Python.3.12`) and Git.

```powershell
git clone https://github.com/ThePulpoLopez/freefall
cd freefall
git checkout windows
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

The script creates `.venv`, installs the pinned dependencies and adds **Freefall** to the Start menu. Add `-Startup` to start it with Windows, or `-NoShortcut` to skip the shortcut.

## The tray app

Start **Freefall** from the Start menu (or `.venv\Scripts\freefall-tray.exe`). A tray icon appears and a small window opens.

- **Type a task and press Run**, or **hold Ctrl+Space and speak** (voice needs an OpenAI key for speech to text).
- **Dry run by default.** Freefall plans every click and key on your real screen and posts nothing. Switch to **Live** from the tray menu; it asks first.
- **Esc twice stops everything**, in any app. The Stop button and the tray's *Stop task* do the same. Held keys and buttons are released.
- **Risky steps ask you first** in a dialog (key combos that close apps or delete for good, pasting, multi-line typing, and anything the risk checker scores high).
- **Settings**: pick a provider (OpenRouter, OpenAI, Anthropic, Gemini, local Ollama, or the Demo model), a model, and paste its key. Keys are saved in **Windows Credential Manager** (as `ai.freefall.app/<ENV_VAR>`) and handed only to the task process the app starts.
- Freefall's own windows are **hidden from screen capture**, so the model never sees them.
- Run logs go to `%APPDATA%\Freefall\runs` (tray menu: *Open logs folder*).

## Command line

Everything in the main README works the same; use PowerShell syntax for environment variables:

```powershell
.venv\Scripts\freefall doctor
.venv\Scripts\freefall run --provider fake:demo --text "show me a dry run"
$env:OPENROUTER_API_KEY = "sk-or-..."
.venv\Scripts\freefall run --text "open Notepad and write hello" --provider openrouter:google/gemini-3.1-flash-lite
.venv\Scripts\freefall run --live --text "..."     # asks you to type 'live' first
.venv\Scripts\freefall mcp                          # MCP server (claude mcp add freefall -- D:\path\.venv\Scripts\freefall.exe mcp)
```

## What is different from macOS

| | macOS | Windows (this fork) |
|---|---|---|
| Input | Quartz CGEvent | `SendInput`, tagged so Freefall can tell its input from yours |
| Stop key / your input pauses the agent | CGEvent tap (Input Monitoring) | Low-level keyboard and mouse hooks, no permission |
| Screen capture | ScreenCaptureKit | `mss` (GDI), per-monitor DPI aware, physical pixels on every monitor |
| Accessibility | AXUIElement | UI Automation (`comtypes`), roles mapped to the AX names |
| Keys | Keychain | Windows Credential Manager |
| App | Freefall.app (Swift) | Tray app (Python: `pystray` + Tk) |
| Shortcuts the model writes | cmd, option | ctrl, alt, win (`cmd` is the Windows key) |

Keyboard layouts are respected: characters are resolved on the layout of the window in focus (for example `@` is AltGr+2 on a Spanish keyboard), and text is typed as Unicode.

Extra safety rules on Windows: Win+L, Win+R, Win+X, Alt+F4, Shift+Delete and Ctrl+Shift+Esc always ask first, and typing destructive cmd or PowerShell text (`format c:`, `rd /s /q`, `Remove-Item -Recurse -Force`, `iwr ... | iex`, `vssadmin delete`, ...) is refused.

## Known limits

- Windows does not let a normal process send input to an app **running as administrator** (UIPI). Run Freefall as administrator too if you need that, or leave those apps alone.
- Nothing can be injected on the **secure desktop** (UAC prompts, Ctrl+Alt+Del, the lock screen).
- The macOS app's extras that depend on it (the animated companion, per-app element tables, `open` and background mode over the app socket) are not in the tray app yet. The brain and `freefall serve` support them for a client that speaks the protocol.
- `--exclude-app` (hide an app from capture) is macOS only; Freefall's own windows are always hidden on Windows.

## Tests

```powershell
.venv\Scripts\python -m pytest -p no:cacheprovider
$env:FREEFALL_LIVE_TESTS = "1"; .venv\Scripts\python -m pytest tests\test_win32_live.py   # real input into a test window
```

Tests that need unix sockets or POSIX permissions (the macOS app transport) are skipped on Windows with a reason.
