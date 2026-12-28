"""
Times the bot's replies to slash commands, buttons and menus.

Every reply is added to the running command's telemetry as `discord_ack` or
`discord_send`. A slow or failed one also emits a `discord_slow` line showing
where the time went. The route template is logged, never the URL: the URL
contains the interaction's token.
"""

import contextvars
import functools
import time

import aiohttp
import discord
from discord.webhook.async_ import AsyncWebhookAdapter

from Helpers import telemetry

ACK_PATH = "/interactions/{webhook_id}/{webhook_token}/callback"
# Discord drops an interaction that is not acknowledged within 3 seconds.
SLOW_ACK_MS = 1000
SLOW_SEND_MS = 3000

_call: contextvars.ContextVar = contextvars.ContextVar("discord_call", default=None)
_installed = False


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


def _timed(send):
    @functools.wraps(send)
    async def request(self, route, *args, **kwargs):
        call = {"started": time.perf_counter(), "tries": 0}
        ack = route.path == ACK_PATH
        age_ms = telemetry.queue_ms_from(discord.utils.snowflake_time(int(route.webhook_id))) if ack else None
        token = _call.set(call)
        error = None
        try:
            return await send(self, route, *args, **kwargs)
        except BaseException as e:
            error = e
            raise
        finally:
            _call.reset(token)
            _report(route, ack, age_ms, call, error)
    return request


def _report(route, ack, age_ms, call, error) -> None:
    try:
        seconds = time.perf_counter() - call["started"]
        telemetry.record("discord_ack" if ack else "discord_send", seconds)
        if error is None and _ms(seconds) < (SLOW_ACK_MS if ack else SLOW_SEND_MS):
            return
        payload = {
            "type": "discord_slow",
            "route": f"{route.method} {route.path}",
            "ms": _ms(seconds),
            "tries": call["tries"],
        }
        if age_ms is not None:
            payload["age_ms"] = age_ms  # how old the interaction was before we replied
        for phase in ("wait", "dns", "connect"):
            if phase in call:
                payload[f"{phase}_ms"] = _ms(call[phase])
        if "status" in call:
            payload["status"] = call["status"]
        if error is not None:
            payload["error"] = type(error).__name__
        telemetry.emit(payload)
    except Exception:
        pass


def _trace_config() -> aiohttp.TraceConfig:
    config = aiohttp.TraceConfig()

    async def request_start(session, ctx, params):
        call = _call.get()
        if call is not None:
            call["tries"] += 1
            call.setdefault("wait", time.perf_counter() - call["started"])

    async def request_end(session, ctx, params):
        call = _call.get()
        if call is not None:
            call["status"] = params.response.status

    def phase(name):
        async def start(session, ctx, params):
            setattr(ctx, name, time.perf_counter())

        async def end(session, ctx, params):
            call = _call.get()
            if call is not None and hasattr(ctx, name):
                call[name] = call.get(name, 0.0) + time.perf_counter() - getattr(ctx, name)

        return start, end

    config.on_request_start.append(request_start)
    config.on_request_end.append(request_end)
    dns_start, dns_end = phase("dns")
    config.on_dns_resolvehost_start.append(dns_start)
    config.on_dns_resolvehost_end.append(dns_end)
    connect_start, connect_end = phase("connect")  # includes dns
    config.on_connection_create_start.append(connect_start)
    config.on_connection_create_end.append(connect_end)
    config.freeze()
    return config


def install(client) -> None:
    """Start timing. Call after login, once the client has its HTTP session."""
    global _installed
    if _installed or not telemetry.enabled():
        return
    AsyncWebhookAdapter.request = _timed(AsyncWebhookAdapter.request)
    _installed = True
    # py-cord offers no way to pass trace hooks in. Without them the totals still work.
    session = getattr(client.http, "_HTTPClient__session", None)
    if isinstance(session, aiohttp.ClientSession):
        session.trace_configs.append(_trace_config())
