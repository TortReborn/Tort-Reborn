import asyncio
from types import SimpleNamespace

from Helpers import exec_gate


class _Ctx:
    def __init__(self, role_ids):
        self.author = SimpleNamespace(roles=[SimpleNamespace(id=i) for i in role_ids])
        self.responses = []

    async def respond(self, content, ephemeral=False):
        self.responses.append((content, ephemeral))


def test_executive_passes_silently():
    ctx = _Ctx([123, exec_gate.EXECUTIVE_ROLE_ID])
    assert asyncio.run(exec_gate.require_executive(ctx)) is True
    assert ctx.responses == []


def test_non_executive_is_refused_privately():
    ctx = _Ctx([123])
    assert asyncio.run(exec_gate.require_executive(ctx)) is False
    assert len(ctx.responses) == 1 and ctx.responses[0][1] is True


def test_author_without_roles_is_refused():
    ctx = _Ctx([])
    ctx.author = SimpleNamespace()
    assert asyncio.run(exec_gate.require_executive(ctx)) is False
