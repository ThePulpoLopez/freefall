"""ChatGPT through your ChatGPT Plus/Pro subscription: the official Codex CLI.

Spec: codex-cli:<model>   (for example gpt-6-luna; models your ChatGPT plan
offers in Codex)

Each turn runs `codex exec` signed in with ChatGPT: the screenshot is attached
with --image, Freefall's prompt goes in on stdin, and the final message is the
reply. Read-only sandbox, no session saved, your config.toml and rules are not
loaded, an empty working folder. Codex returns the reply in one piece (no
token streaming), so a turn is a little slower than with an API.

Usage counts against your ChatGPT plan's Codex limits. OPENAI_API_KEY is
removed from the CLI's environment so it never switches to API billing.
"""
from __future__ import annotations

import asyncio
import json
import os
from typing import AsyncIterator, Sequence

from ._cli import CREATE_NO_WINDOW, find_cli, flatten, scratch_dir, subscription_env
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

CODEX_GLOBS = (
    "%LOCALAPPDATA%/OpenAI/Codex/bin/*/codex.exe",
    "%APPDATA%/npm/codex.cmd",
    "~/.local/bin/codex",
)

PLANNER_NOTE = ("Answer directly from the screenshot and the text. Do not run commands, read files or use "
                "any tool. Reply with Freefall command lines only.")


def codex_path() -> str:
    return find_cli("codex", "FREEFALL_CODEX_CLI", CODEX_GLOBS)


class CodexCLIProvider:
    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, model: str, effort: str = "low"):
        self.model = model
        self.effort = effort
        self.name = f"codex-cli:{model or 'default'}"
        self.timing = StreamTiming()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        system, text = flatten(messages)
        self.timing = StreamTiming()
        work = scratch_dir()
        argv = [codex_path(), "exec", "--json", "--ephemeral", "--skip-git-repo-check", "-s", "read-only",
                "--ignore-user-config", "--ignore-rules", "--color", "never", "-C", work,
                "-c", f'model_reasoning_effort="{self.effort}"']
        if self.model:
            argv += ["-m", self.model]
        for i, frame in enumerate(images):
            path = os.path.join(work, f"screen-{i}.jpg")
            with open(path, "wb") as fh:
                fh.write(frame.jpeg)
            argv += ["-i", path]
        argv.append("-")
        prompt = f"{system}\n\n{PLANNER_NOTE}\n\n{text}" if system else f"{PLANNER_NOTE}\n\n{text}"
        proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            cwd=work, env=subscription_env(), creationflags=CREATE_NO_WINDOW, limit=16 << 20,
        )
        replied = False
        error = None
        try:
            proc.stdin.write(prompt.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                self.timing.mark_headers()
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                kind = ev.get("type")
                item = ev.get("item") or {}
                if kind == "item.completed" and item.get("type") == "agent_message":
                    reply = item.get("text") or ""
                    if reply:
                        replied = True
                        self.timing.mark_token()
                        yield reply if reply.endswith("\n") else reply + "\n"
                elif kind == "turn.completed":
                    usage = ev.get("usage") or {}
                    self.timing.input_tokens = usage.get("input_tokens")
                    self.timing.output_tokens = usage.get("output_tokens")
                elif kind in ("turn.failed", "error"):
                    error = (ev.get("error") or {}).get("message") or ev.get("message") or "unknown error"
            await proc.wait()
            self.timing.mark_done()
            if error and not replied:
                hint = ""
                if "not supported when using Codex with a ChatGPT account" in error:
                    hint = " Pick a model your ChatGPT plan offers in Codex (for example gpt-6-luna)."
                elif "login" in error.lower() or "auth" in error.lower():
                    hint = " Sign in once by running: codex login"
                raise ProviderError(f"Codex CLI: {error[:300]}.{hint}")
            if not replied:
                err = (await proc.stderr.read()).decode("utf-8", "replace").strip()
                raise ProviderError(f"Codex CLI ended without a reply: {err[-300:] or 'no output'}")
        finally:
            if proc.returncode is None:
                proc.kill()
            try:
                await asyncio.wait_for(proc.wait(), 2)  # reap it so its pipes close on this loop
            except Exception:
                pass


def create(model: str, config) -> CodexCLIProvider:
    return CodexCLIProvider(model)
