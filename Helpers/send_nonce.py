"""
Helpers/send_nonce.py
Stops one channel message from being posted twice.

py-cord blindly retries a POST that comes back 5xx, and Discord sometimes 504s
after the message was already created. With an enforced nonce, Discord returns
the existing message on the retry instead of posting a second one. py-cord only
sends a nonce when the caller passes one, so install() gives every channel
message and DM its own. Webhook and interaction sends have no nonce to set.
"""

import functools
import secrets

from discord.http import HTTPClient


def _with_nonce(send):
    @functools.wraps(send)
    def wrapper(*args, **kwargs):
        if kwargs.get("nonce") is None:
            kwargs["nonce"] = secrets.token_hex(12)  # Discord allows 25 characters
            kwargs["enforce_nonce"] = True
        return send(*args, **kwargs)
    wrapper.adds_nonce = True
    return wrapper


def install():
    for name in ("send_message", "send_files"):
        send = getattr(HTTPClient, name)
        if not getattr(send, "adds_nonce", False):
            setattr(HTTPClient, name, _with_nonce(send))
