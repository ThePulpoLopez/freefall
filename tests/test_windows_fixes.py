"""Regressions found running Freefall for real on Windows."""
from __future__ import annotations

from freefall.commands import parse_line
from freefall.tasks import TaskStore


def test_a_bare_shortcut_line_is_a_key_press():
    for line, keys in (("win", ["cmd"]), ("win+r", ["cmd", "r"]), ("ctrl+shift+t", ["control", "shift", "t"]),
                       ("enter", ["return"]), ("`win`", ["cmd"])):
        cmd = parse_line(line)
        assert cmd is not None and cmd.verb == "press" and cmd.args["keys"] == keys, line
    for prose in ("Enter the name", "hola", "a", "x+"):
        assert parse_line(prose) is None, prose


def test_a_task_left_active_by_an_earlier_run_does_not_take_over():
    import asyncio

    from freefall.brain.loop import Brain

    store = TaskStore()
    store.add("show me a dry run", activate=True)  # left over from another run

    class Stub:
        tasks = store
        task = ""

    async def go():
        stub = Stub()
        stub.clock = type("C", (), {"now": staticmethod(lambda: 0.0)})()

        class Ring:
            async def wait_first(self, timeout):
                return None  # stop right after the task bookkeeping

        stub.ring = Ring()
        return await Brain._run(stub, "abre el bloc de notas")

    result = asyncio.run(go())
    assert result.status == "error"
    assert store.active().title == "abre el bloc de notas"
