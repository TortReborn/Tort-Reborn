import asyncio
from types import SimpleNamespace

import pytest

from Helpers import exec_gate


class _Ctx:
    def __init__(self):
        self.author = SimpleNamespace(id=42)
        self.responses = []

    async def respond(self, content, ephemeral=False):
        self.responses.append((content, ephemeral))


@pytest.mark.parametrize("rank", ["Hammerhead", "Sailfish", "Dolphin", "Narwhal", "Hydra"])
def test_exec_ranks_pass_silently(monkeypatch, rank):
    monkeypatch.setattr(exec_gate, "_linked_rank", lambda _id: rank)
    ctx = _Ctx()
    assert asyncio.run(exec_gate.require_executive(ctx)) is True
    assert ctx.responses == []


@pytest.mark.parametrize("rank", ["Swordfish", "Starfish", "Navigator", "", None])
def test_other_ranks_are_refused_privately(monkeypatch, rank):
    monkeypatch.setattr(exec_gate, "_linked_rank", lambda _id: rank)
    ctx = _Ctx()
    assert asyncio.run(exec_gate.require_executive(ctx)) is False
    assert len(ctx.responses) == 1 and ctx.responses[0][1] is True
