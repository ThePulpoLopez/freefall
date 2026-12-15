"""Subscription providers drive the vendors' own CLIs (fakes here).

Checks: the screenshot reaches the CLI, no tools are enabled, the CLI never
sees a paid API key (so it cannot switch to API billing), text streams back,
and errors are reported in plain words.
"""
from __future__ import annotations

import asyncio
import io
import sys
import textwrap

import pytest
from PIL import Image

from freefall.providers import get_provider
from freefall.providers._http import aclose_all
from freefall.types import Frame, Message

FAKE_CLAUDE = r'''
import json, os, sys
argv = sys.argv[1:]
line = json.loads(sys.stdin.readline())
content = line["message"]["content"]
problems = []
if os.environ.get("ANTHROPIC_API_KEY"): problems.append("api key leaked")
if argv[argv.index("--tools") + 1] != "": problems.append("tools on")
if content[0]["type"] != "image" or not content[0]["source"]["data"]: problems.append("no image")
system = open(argv[argv.index("--system-prompt-file") + 1], encoding="utf-8").read()
if "PLANNER" not in system: problems.append("no system prompt")
if os.environ.get("FAKE_MODE") == "limit":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "usage limit reached"}))
    sys.exit(0)
print(json.dumps({"type": "system", "subtype": "init"}))
for part in (["click 1 2\n", 'done "ok"\n'] if not problems else ["say \"" + ",".join(problems) + "\"\n"]):
    print(json.dumps({"type": "stream_event", "event": {"type": "content_block_delta",
                      "delta": {"type": "text_delta", "text": part}}}), flush=True)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "x", "usage": {"output_tokens": 5}}))
'''

FAKE_CODEX = r'''
import json, os, sys
argv = sys.argv[1:]
prompt = sys.stdin.read()
problems = []
if os.environ.get("OPENAI_API_KEY"): problems.append("api key leaked")
if argv[argv.index("-s") + 1] != "read-only": problems.append("not read-only")
images = [argv[i + 1] for i, a in enumerate(argv) if a == "-i"]
if not images or not open(images[0], "rb").read().startswith(b"\xff\xd8"): problems.append("no image")
if "PLANNER" not in prompt or "Task: x" not in prompt: problems.append("no prompt")
if os.environ.get("FAKE_MODE") == "model":
    print(json.dumps({"type": "turn.failed", "error": {"message": "The 'x' model is not supported when using Codex with a ChatGPT account."}}))
    sys.exit(1)
text = "click 3 4" if not problems else "say \"" + ",".join(problems) + "\""
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 3}}))
'''


def fake_cli(tmp_path, name, source):
    script = tmp_path / f"{name}.py"
    script.write_text(textwrap.dedent(source), encoding="utf-8")
    if sys.platform == "win32":
        exe = tmp_path / f"{name}.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        exe = tmp_path / name
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        exe.chmod(0o755)
    return str(exe)


def frame():
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(buf, "JPEG")
    return Frame(jpeg=buf.getvalue(), width=40, height=20, t=0.0)


MESSAGES = [Message("system", "PLANNER rules"), Message("user", "Task: x")]


async def collect(spec):
    p = get_provider(spec)
    out = ""
    try:
        async for chunk in p.stream(MESSAGES, images=[frame()]):
            out += chunk
    finally:
        await asyncio.sleep(0.3)  # let a warm spare start, then shut it down
        await aclose_all()
    return out


def test_claude_cli_streams_with_image_no_tools_no_key(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_CLAUDE_CLI", fake_cli(tmp_path, "claude", FAKE_CLAUDE))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-pass")
    assert asyncio.run(collect("claude-cli:haiku")) == 'click 1 2\ndone "ok"\n'


def test_claude_cli_reports_subscription_limits(tmp_path, monkeypatch):
    from freefall.providers.base import ProviderError

    monkeypatch.setenv("FREEFALL_CLAUDE_CLI", fake_cli(tmp_path, "claude", FAKE_CLAUDE))
    monkeypatch.setenv("FAKE_MODE", "limit")
    with pytest.raises(ProviderError, match="usage limit"):
        asyncio.run(collect("claude-cli:haiku"))


def test_codex_cli_attaches_the_screenshot_read_only_no_key(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_CODEX_CLI", fake_cli(tmp_path, "codex", FAKE_CODEX))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-pass")
    assert asyncio.run(collect("codex-cli:gpt-6-luna")) == "click 3 4\n"


def test_codex_cli_explains_a_model_the_plan_lacks(tmp_path, monkeypatch):
    from freefall.providers.base import ProviderError

    monkeypatch.setenv("FREEFALL_CODEX_CLI", fake_cli(tmp_path, "codex", FAKE_CODEX))
    monkeypatch.setenv("FAKE_MODE", "model")
    with pytest.raises(ProviderError, match="Pick a model your ChatGPT plan offers"):
        asyncio.run(collect("codex-cli:x"))


def test_local_whisper_is_a_keyless_stt(monkeypatch):
    from freefall.audio import local_whisper
    from freefall.audio.stt import make_stt
    from freefall.config import Config

    stt = make_stt("whisper:small", Config())
    assert stt.name == "whisper:small"
    monkeypatch.setenv("FREEFALL_VOICE_LANG", "es")
    assert local_whisper.system_language() == "es"
    monkeypatch.setenv("FREEFALL_VOICE_LANG", "auto")
    assert local_whisper.system_language() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows tray app")
def test_tray_app_imports():
    import freefall.winapp.app as app

    assert "claude-sub" in app.PROVIDERS


def test_subscriptions_need_no_key():
    from freefall.cli import _key_vendor

    for spec in ("claude-cli:haiku", "codex-cli:gpt-6-luna", "chatgpt:gpt-6-luna", "claude-sub:sonnet"):
        assert _key_vendor(spec) is None, spec
