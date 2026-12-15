"""Shared helpers for subscription providers that drive an official CLI.

These providers run the vendor's own, unmodified command-line tool, signed in
with the person's own subscription (Claude Pro/Max via Claude Code, ChatGPT
Plus/Pro via Codex, a Google account via Gemini CLI). Freefall never reads,
copies or forwards the CLI's login tokens: it only starts the tool, writes the
prompt and screenshot to it, and reads the reply. For personal use only; a
shared or hosted Freefall must use API keys.
"""
from __future__ import annotations

import glob
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .base import ProviderError

# Variables that would make a CLI bill an API key instead of the subscription,
# or make it think it runs inside another agent session.
_STRIP_PREFIXES = ("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDECODE", "OPENAI_API_KEY", "CODEX_API_KEY",
                   "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI")


def subscription_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(_STRIP_PREFIXES)}
    env.setdefault("NO_COLOR", "1")
    return env


def _newest(pattern: str) -> str | None:
    hits = [p for p in glob.glob(os.path.expandvars(os.path.expanduser(pattern))) if os.path.isfile(p)]
    return max(hits, key=os.path.getmtime) if hits else None


def find_cli(name: str, env_var: str, extra_globs: tuple[str, ...] = ()) -> str:
    """The CLI's path: $env_var, then PATH, then where the vendor installers put it."""
    explicit = os.environ.get(env_var)
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        raise ProviderError(f"{env_var} points to {explicit}, which does not exist")
    found = shutil.which(name)
    if found:
        return found
    for pattern in extra_globs:
        hit = _newest(pattern)
        if hit:
            return hit
    raise ProviderError(f"{name} CLI not found. Install it and sign in once (see WINDOWS.md), "
                        f"or set {env_var} to its path.")


def scratch_dir() -> str:
    """An empty working directory, so no project files, rules or settings load."""
    base = Path(tempfile.gettempdir()) / "freefall-cli"
    base.mkdir(parents=True, exist_ok=True)
    return tempfile.mkdtemp(dir=base)


def flatten(messages) -> tuple[str, str]:
    """(system prompt, user text) from Freefall's message list."""
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    rest = [m for m in messages if m.role != "system"]
    if len(rest) == 1:
        return system, rest[0].content
    parts = [f"[{m.role}]\n{m.content}" for m in rest]
    return system, "\n\n".join(parts)


CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
