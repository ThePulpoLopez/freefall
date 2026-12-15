"""Which subscription CLIs are installed and signed in (for doctor and the tray app).

Only runs each CLI's own status command; never opens their credential files.
"""
from __future__ import annotations

import json
import subprocess

from ._cli import CREATE_NO_WINDOW, subscription_env
from .base import ProviderError


def _run(argv: list[str]) -> tuple[int, str]:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
                           env=subscription_env(), creationflags=CREATE_NO_WINDOW)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def claude_status() -> tuple[str, str | None]:
    """(status line, how to fix or None)."""
    from .claude_cli import claude_path

    try:
        exe = claude_path()
    except ProviderError:
        return "not installed", ("Claude subscription: install Claude Code (irm https://claude.ai/install.ps1 | iex) "
                                 "and run `claude` once to sign in with your Claude account.")
    code, out = _run([exe, "auth", "status"])
    try:
        info = json.loads(out)
    except ValueError:
        info = {}
    if info.get("loggedIn") and info.get("authMethod") == "claude.ai":
        return f"signed in with your Claude subscription ({exe})", None
    if info.get("loggedIn"):
        return (f"signed in with {info.get('authMethod')}, not a subscription ({exe})",
                "Claude subscription: run `claude`, type /login and pick your Claude account.")
    return f"installed, not signed in ({exe})", "Claude subscription: run `claude` once and sign in."


def codex_status() -> tuple[str, str | None]:
    from .codex_cli import codex_path

    try:
        exe = codex_path()
    except ProviderError:
        return "not installed", ("ChatGPT subscription: install the Codex app or CLI (npm i -g @openai/codex) "
                                 "and run `codex login` to sign in with ChatGPT.")
    code, out = _run([exe, "login", "status"])
    if code == 0 and "chatgpt" in out.lower():
        return f"signed in with ChatGPT ({exe})", None
    if code == 0:
        return f"signed in with an API key, not ChatGPT ({exe})", "ChatGPT subscription: run `codex login`."
    return f"installed, not signed in ({exe})", "ChatGPT subscription: run `codex login` and sign in with ChatGPT."


def all_status() -> list[tuple[str, str, str | None]]:
    # Gemini: Gemini CLI stopped serving personal Google accounts in June 2026 and its successor has no
    # headless image input, so Gemini goes through an API key (AI Studio has a free tier).
    return [("claude-cli", *claude_status()), ("codex-cli", *codex_status())]
