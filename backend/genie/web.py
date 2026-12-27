"""Single-worker Genie chat. Serve backend.genie.web:app alongside /mcp."""

import asyncio
import os
from contextlib import aclosing
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

import httpx2
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from mcp import Client
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from backend.commerce import identity_store
from backend.commerce.auth import digest_token
from backend.commerce.gateway import app, commerce, valid_session
from backend.commerce.preview import CheckoutLimits
from backend.commerce.search import SearchFilters
from backend.commerce.tracking_store import latest_order_id, recent_choices, order_history
from backend.genie.groups import Draft, install_groups
from backend.genie.planner import Dialogue
from backend.genie.recommendations import asks_for_list, weather_hint, discovery_mode, mode_for
from backend.genie.selection import _read
from backend.genie.shopping import Shopping
from backend.genie.quantity import cart_command, tracking_request, history_request
from backend.genie.tool_stream import TracedClient, _frame, order_events, stream_turn

__all__ = ["app"]


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    chat: UUID
    language: Literal["en", "hi", "mix"] | None = None
    fresh: bool = False
    cart_edit: bool = False
    displayed_revision: int | None = Field(default=None, strict=True, ge=0)
    stream_text: bool = False
    weather_city: str | None = Field(default=None, max_length=32)
    # Untrusted display preferences. Never passed to the planner or commerce.
    votes: dict[Annotated[str, Field(pattern=r"^R[0-9]{3}$")],
                Annotated[int, Field(strict=True, ge=-1, le=1)]] = Field(default_factory=dict, max_length=120)
    action: Literal["search", "reply", "resume"]
    text: str = Field(min_length=1, max_length=500, strict=True)
    turn: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{20,64}$")
    filters: SearchFilters = Field(default_factory=SearchFilters)
    limits: CheckoutLimits = Field(default_factory=CheckoutLimits)


class _Bearer(httpx2.Auth):
    def __init__(self, token):
        self._token = token

    def auth_flow(self, request):
        if request.url.host != "127.0.0.1":
            raise ValueError("Unexpected MCP host")
        request.headers["Authorization"] = "Bearer " + self._token
        yield request


_current: ContextVar[Client] = ContextVar("current_mcp")


class _RequestClient:
    async def call_tool(self, name, arguments):
        return await _current.get().call_tool(name, arguments)


@dataclass
class _Chat:
    shopping: Shopping
    touched: float
    limits: CheckoutLimits
    busy: bool = False
    dialogue: Dialogue | None = None
    draft: Draft | None = None


_chats: dict[tuple[bytes, str], _Chat] = {}


def _reserve(key, body):
    now = monotonic()
    for scope, state in list(_chats.items()):
        if not state.busy and now - state.touched >= 900:
            del _chats[scope]
    scope = (key, str(body.chat))
    state = _chats.get(scope)
    if state is None:
        if body.action == "reply":
            raise HTTPException(409, "Start a new search")
        if len(_chats) >= 512 or sum(k == key for k, _ in _chats) >= 8:
            raise HTTPException(429, "Chat limit reached")
        state = _Chat(
            Shopping(TracedClient(_RequestClient()), session_key=key, chat=scope[1]),
            now,
            body.limits,
        )
        _chats[scope] = state
    if state.busy:
        raise HTTPException(409, "Wait for the current reply")
    state.draft = None
    state.busy = True
    state.touched = now
    return state


def _restrictions(token):
    with identity_store.db_connection() as db:
        user = identity_store.session_user(db, token)
        if not user:
            raise HTTPException(401, "Invalid session")
        profile = identity_store.get_profile(db, user["id"])
        return (profile["diet"], tuple(profile["allergens"])), (
            profile["city"], profile["budget"], str(profile["latitude"]), str(profile["longitude"])
        )


async def _run(state, body, key, token, port):
    async with asyncio.timeout(50):
        async with Client(
            f"http://127.0.0.1:{port}/mcp", auth=_Bearer(token)
        ) as client:
            marker = _current.set(client)
            try:
                secret = os.environ.get("GROQ_API_KEY", "")
                if body.action != "search" or body.fresh or not body.language:
                    state.dialogue = None
                prefs = state.shopping.preferences
                prefs.votes = body.votes
                words = " ".join(body.text.casefold().split()).rstrip(".!?।")
                history = history_request(words)
                if history:
                    state.dialogue = None
                    lines = await run_in_threadpool(order_history, token, history == "yesterday")
                    return await state.shopping.receipts(lines, body.turn, history)
                if tracking_request(words):
                    state.dialogue = None
                    oid = await run_in_threadpool(latest_order_id, token)
                    return await state.shopping.track_latest(oid, body.turn)
                if body.action == "search" and state.shopping.group_swap_requested(body.text):
                    state.dialogue = None
                    return await state.shopping.group_swap(body.text, body.displayed_revision)
                if body.action == "search" and (command := cart_command(words)):
                    state.dialogue = None
                    return await state.shopping.cart_request(
                        command, body.displayed_revision, allow_edit=body.cart_edit
                    )
                if prefs.recent is None and (
                    mode_for(words) or discovery_mode(words) or asks_for_list(words)
                    or (state.shopping.awaiting_restaurants and body.action == "reply")
                ):
                    past = await run_in_threadpool(recent_choices, token)
                    prefs.recent = tuple(rid for rid, _ in past)
                if body.action == "resume":
                    state.limits = body.limits
                    return await state.shopping.resume_checkout(body.limits)
                if body.action == "search":
                    previous = state.limits
                    state.limits = body.limits
                    if body.text.casefold().rstrip(".!?") in {
                        "my usual", "show my usual", "mera usual", "wahi phir se"
                    }:
                        state.dialogue = None
                        choices = await run_in_threadpool(recent_choices, token)
                        filters = body.filters
                        cap = body.limits.max_total_paise
                        if cap is not None and (
                            filters.max_unit_paise is None or cap < filters.max_unit_paise
                        ):
                            filters = filters.model_copy(update={"max_unit_paise": cap})
                        return await state.shopping.usual(choices, filters)
                    restrictions, location = await run_in_threadpool(_restrictions, token)
                    if not body.language:
                        return await state.shopping.find(
                            body.text, body.filters, api_key=secret, restrictions=restrictions,
                            cache_scope=(key.hex(), location, restrictions, state.limits.model_dump()),
                        )
                    dialogue = state.dialogue or Dialogue()
                    dialogue.language = body.language
                    text, filters, state.limits = dialogue.prepare(
                        body.text, body.filters, body.limits, previous
                    )
                    state.dialogue = dialogue
                    result = await state.shopping.find(
                        text, filters, api_key=secret, dialogue=dialogue, restrictions=restrictions,
                        cache_scope=(key.hex(), location, restrictions, state.limits.model_dump()),
                    )
                    if not result.needs_search:
                        state.dialogue = None
                    return result
                return await state.shopping.follow(
                    body.text,
                    turn=body.turn,
                    displayed_revision=body.displayed_revision,
                    session_key=key,
                    chat=str(body.chat),
                    limits=state.limits,
                    api_key=secret or None,
                )
            finally:
                _current.reset(marker)


async def _authenticate(request: Request):
    values = request.headers.getlist("authorization")
    scheme, _, token = values[0].partition(" ") if len(values) == 1 else ("", "", "")
    key = digest_token(token)
    if (
        scheme.lower() != "bearer"
        or not key
        or not await run_in_threadpool(valid_session, token)
    ):
        raise HTTPException(
            401, "Invalid session", headers={"WWW-Authenticate": "Bearer"}
        )
    return key, token


def _group_client(token, port):
    return Client(f"http://127.0.0.1:{port}/mcp", auth=_Bearer(token))


install_groups(commerce, _chats, _authenticate, _group_client)


@commerce.post("/api/genie/chat")
async def chat(body: Message, request: Request):
    key, token = await _authenticate(request)
    if body.action == "resume" and (
        body.text != "checkout" or "filters" in body.model_fields_set
    ):
        raise HTTPException(422, "Expected a cart preview request")
    if (body.action == "reply") != (body.turn is not None):
        raise HTTPException(422, "Invalid reply reference")
    if body.action == "reply" and body.model_fields_set.intersection(
        {"filters", "limits"}
    ):
        raise HTTPException(422, "Start a new search to change limits")
    if (body.action == "search" and not os.environ.get("GROQ_API_KEY")
            and not history_request(body.text) and not cart_command(body.text) and not tracking_request(body.text)):
        raise HTTPException(503, "Search unavailable")
    port = request.scope["server"][1]
    state = _reserve(key, body)

    async def events():
        try:
            if body.action == "search":
                prefs = state.shopping.preferences
                prefs.weather = ""
                if body.weather_city and body.text.casefold().rstrip(".!?") in {
                    "picks for me", "what should i eat now"
                }:
                    weather = await weather_hint(body.weather_city)
                    prefs.weather = weather.get("hint", "")
                    yield _frame("weather", weather)
            async with aclosing(
                stream_turn(lambda: _run(state, body, key, token, port),
                            stream_text=body.stream_text)
            ) as events_iter:
                async for frame in events_iter:
                    yield frame
        finally:
            state.touched = monotonic()
            state.busy = False

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "X-Content-Type-Options": "nosniff",
        },
    )


_streams: set[tuple[bytes, UUID]] = set()


@commerce.get("/api/genie/orders/{order_id}/events")
async def updates(order_id: UUID, request: Request):
    key, token = await _authenticate(request)
    port = request.scope["server"][1]
    scope = (key, order_id)

    async def read():
        # Each read rechecks session and ownership. No open DB connection while idle.
        async with Client(
            f"http://127.0.0.1:{port}/mcp", auth=_Bearer(token)
        ) as client:
            return await _read(client, "track_order", {"order_id": str(order_id)})

    async def events():
        if scope in _streams or len(_streams) >= 128 or sum(k == key for k, _ in _streams) >= 3:
            yield b"event: paused\ndata: {}\n\n"
            return
        _streams.add(scope)
        try:
            async with aclosing(order_events(read, str(order_id))) as stream:
                async for frame in stream:
                    yield frame
        finally:
            _streams.discard(scope)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
