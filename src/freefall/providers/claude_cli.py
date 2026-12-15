"""Claude through your Claude Pro/Max subscription: the official Claude Code CLI.

Spec: claude-cli:<model>   (haiku | sonnet | opus | a full model name)

Each turn runs `claude -p` with stream-json input: one user message with the
screenshot as a base64 image block and Freefall's context as text. No tools,
no MCP servers, no slash commands, no session saved, an empty working folder.
Text streams back as the model writes it, so commands start executing early.

To hide the CLI's start-up time, the next turn's process is started as soon
as a turn ends and waits for its prompt (a "warm spare").

Usage counts against your subscription's limits (shared with claude.ai and
Claude Code). ANTHROPIC_API_KEY is removed from the CLI's environment so it
never silently switches to API billing.
"""
from __future__ import annotations

import asyncio
import atexit
import hashlib
import json
import os
from typing import AsyncIterator, Sequence

from ._cli import CREATE_NO_WINDOW, find_cli, flatten, scratch_dir, subscription_env
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

CLAUDE_GLOBS = (
    "~/.local/bin/claude.exe", "~/.local/bin/claude", "~/.claude/local/claude",
    "%LOCALAPPDATA%/Claude-Data/*/claude-code/*/*/claude.exe",
    "%APPDATA%/npm/claude.cmd",
)

_live: set = set()
_warming: set = set()  # pending warm-spare tasks


@atexit.register
def _kill_spares() -> None:
    for proc in list(_live):
        try:
            proc.kill()
        except Exception:
            pass


async def stop_spares() -> None:
    """Kill and reap the warm processes of this event loop (called on shutdown)."""
    for task in list(_warming):
        task.cancel()
    await asyncio.gather(*_warming, return_exceptions=True)
    _warming.clear()
    for proc in list(_live):
        await _reap(proc)


async def _reap(proc) -> None:
    """Kill, wait and close the pipes on this loop (no transport left for the GC)."""
    _live.discard(proc)
    if proc.stdin is not None and not proc.stdin.is_closing():
        proc.stdin.close()
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(proc.wait(), 2)
    except Exception:
        pass


def claude_path() -> str:
    return find_cli("claude", "FREEFALL_CLAUDE_CLI", CLAUDE_GLOBS)


class ClaudeCLIProvider:
    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, model: str):
        self.model = model or "haiku"
        self.name = f"claude-cli:{self.model}"
        self.timing = StreamTiming()
        self._spare: tuple[str, asyncio.subprocess.Process, str] | None = None  # (system hash, proc, prompt file)

    def _argv(self, exe: str, system_file: str) -> list[str]:
        return [
            exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--include-partial-messages", "--no-session-persistence", "--model", self.model,
            "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
            "--system-prompt-file", system_file,
        ]

    async def _spawn(self, system: str) -> tuple[str, asyncio.subprocess.Process, str]:
        exe = claude_path()
        work = scratch_dir()
        system_file = os.path.join(work, "system.txt")
        with open(system_file, "w", encoding="utf-8") as fh:
            fh.write(system or "You are a helpful assistant.")
        proc = await asyncio.create_subprocess_exec(
            *self._argv(exe, system_file), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, cwd=work, env=subscription_env(), creationflags=CREATE_NO_WINDOW,
            limit=16 << 20,
        )
        _live.add(proc)
        return hashlib.sha256(system.encode()).hexdigest(), proc, system_file

    async def _take(self, system: str):
        key = hashlib.sha256(system.encode()).hexdigest()
        spare, self._spare = self._spare, None
        if spare is not None:
            if spare[0] == key and spare[1].returncode is None:
                return spare
            await self._discard(spare[1])
        return await self._spawn(system)

    async def _discard(self, proc) -> None:
        await _reap(proc)

    def _prewarm(self, system: str) -> None:
        async def warm():
            try:
                self._spare = await self._spawn(system)
            except Exception:
                self._spare = None

        task = asyncio.ensure_future(warm())
        _warming.add(task)
        task.add_done_callback(_warming.discard)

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
        _key, proc, _ = await self._take(system)
        content = [{"type": "image", "source": {"type": "base64", "media_type": f.mime, "data": f.b64()}}
                   for f in images]
        content.append({"type": "text", "text": text})
        line = json.dumps({"type": "user", "message": {"role": "user", "content": content},
                           "parent_tool_use_id": None}) + "\n"
        finished = False
        try:
            proc.stdin.write(line.encode("utf-8"))
            await proc.stdin.drain()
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
                if kind == "stream_event":
                    e = ev.get("event", {})
                    if e.get("type") == "content_block_delta" and e.get("delta", {}).get("type") == "text_delta":
                        delta = e["delta"].get("text") or ""
                        if delta:
                            self.timing.mark_token()
                            yield delta
                    elif e.get("type") == "message_start":
                        self.timing.input_tokens = e.get("message", {}).get("usage", {}).get("input_tokens")
                elif kind == "result":
                    finished = True
                    usage = ev.get("usage") or {}
                    self.timing.output_tokens = usage.get("output_tokens")
                    self.timing.mark_done()
                    if ev.get("is_error") or ev.get("subtype") != "success":
                        finished = False  # no warm spare after an error (e.g. a usage limit)
                        raise ProviderError(f"Claude CLI: {str(ev.get('result') or ev.get('subtype'))[:300]}")
                    break
            if not finished:
                err = (await proc.stderr.read()).decode("utf-8", "replace").strip()
                hint = " Sign in once by running: claude" if "login" in err.lower() or "auth" in err.lower() else ""
                raise ProviderError(f"Claude CLI ended without a reply: {err[-300:] or 'no output'}.{hint}")
        finally:
            await self._discard(proc)
            if finished:
                self._prewarm(system)


def create(model: str, config) -> ClaudeCLIProvider:
    return ClaudeCLIProvider(model)
