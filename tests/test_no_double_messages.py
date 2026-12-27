"""One join, one welcome; one channel.send, one message."""

import asyncio
import types

import pytest

from Helpers import send_nonce, welcome
from Tasks import update_member_data as umd

UUID = "00000000-0000-0000-0000-000000000001"


def test_overlapping_registrations_welcome_once(monkeypatch):
    registered, welcomes = [], []

    class FakeDB:
        def __init__(self):
            self.cursor = self.connection = self
        def connect(self): pass
        def close(self): pass
        def commit(self): pass
        def execute(self, *a): pass
        def fetchone(self):
            return None if registered else (7, None)

    async def slow(*a, **kw):
        await asyncio.sleep(0.02)

    async def post(channel, member, ign):
        welcomes.append(ign)

    member = types.SimpleNamespace(id=7, name="fish", roles=[], add_roles=slow, remove_roles=slow, edit=slow)
    guild = types.SimpleNamespace(roles=[], get_member=lambda _id: member)
    client = types.SimpleNamespace(get_guild=lambda _id: guild, get_channel=lambda _id: object())
    monkeypatch.setattr(umd, "DB", FakeDB)
    monkeypatch.setattr(umd, "determine_starting_rank", lambda m: "Starfish")
    monkeypatch.setattr(umd, "record_registration", lambda *a, **kw: registered.append(kw["uuid"]))
    monkeypatch.setattr(umd, "send_welcome_post", post)
    monkeypatch.setattr(umd, "send_welcome_dm", slow)

    async def run():
        cog = umd.UpdateMemberData.__new__(umd.UpdateMemberData)
        cog.client, cog._registering = client, asyncio.Lock()
        await asyncio.gather(*(cog._auto_register_joined_member(UUID, "Fishy") for _ in range(3)))
    asyncio.run(run())
    assert registered == [UUID] and welcomes == ["Fishy"]


@pytest.mark.parametrize("name", ["send_message", "send_files"])
def test_every_send_gets_its_own_nonce(monkeypatch, name):
    calls = []
    for attr in ("send_message", "send_files"):
        monkeypatch.setattr(send_nonce.HTTPClient, attr, lambda self, channel_id, **kw: calls.append(kw))
    send_nonce.install()
    send_nonce.install()  # a second install must not wrap again
    send = getattr(send_nonce.HTTPClient, name)
    send(None, 1, nonce=None, enforce_nonce=None)
    send(None, 1)
    send(None, 1, nonce="mine", enforce_nonce=True)
    first, second, own = calls
    assert first["enforce_nonce"] and second["enforce_nonce"]
    assert first["nonce"] != second["nonce"] and len(first["nonce"]) <= 25
    assert own["nonce"] == "mine"


def test_welcome_nonce_is_fixed_per_member_and_fits(monkeypatch):
    sent = []

    class Target:
        id = 1466970173977268256
        name, mention = "fish", "<@1466970173977268256>"
        display_avatar = types.SimpleNamespace(url="https://cdn.discordapp.com/a.png")
        async def send(self, *a, **kw):
            sent.append(kw)

    monkeypatch.setattr(welcome, "load_published", lambda key: None)
    target = Target()
    for _ in range(2):
        asyncio.run(welcome.send_welcome_post(target, target, "Fishy"))
        asyncio.run(welcome.send_welcome_dm(target, "Fishy"))
    nonces = [kw["nonce"] for kw in sent]
    assert nonces[:2] == nonces[2:] and nonces[0] != nonces[1]
    assert all(len(n) <= 25 and kw["enforce_nonce"] for n, kw in zip(nonces, sent))
