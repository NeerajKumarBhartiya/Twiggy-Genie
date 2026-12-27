"""Single-worker group drafts. Only the host can transfer picks to commerce."""
import asyncio
import secrets
from dataclasses import dataclass, field
from time import monotonic
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.commerce.preview import CheckoutLimits
from backend.genie.selection import _menu, _read


class Host(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chat: UUID
    turn: str = Field(min_length=20, max_length=64)
    action: Literal["create", "close", "import"]
    code: str = Field(default="", max_length=64)
    version: int = Field(default=0, strict=True, ge=0)


class Pick(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{32}$")
    index: int | None = Field(default=None, ge=0, le=2)
    version: int = Field(default=0, ge=0)


@dataclass
class Draft:
    turn: str
    items: list
    code: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    expires: float = field(default_factory=lambda: monotonic() + 600)
    counts: list = field(init=False)
    version: int = 0

    def __post_init__(self):
        self.counts = [0] * len(self.items)

    def update(self, pick):
        if pick.index is not None:
            if (pick.index >= len(self.items) or pick.version != self.version
                    or sum(self.counts) >= 12):
                raise HTTPException(409, "Refresh the draft")
            self.counts[pick.index] += 1
            self.version += 1
        return dict(items=self.items, counts=self.counts.copy(), version=self.version)


async def transfer(shop, client, draft, limits):
    """Consume once. A failed line stops the batch. Never retry or place an order."""
    shown = shop._shown
    cart = await _read(client, "view_cart", {})
    if cart["revision"] != shown.revision:
        raise HTTPException(409, "Cart changed")
    eligible = await _menu(client, shown.restaurant, shown.filters)
    prices = {item["id"]: item["price_paise"] for item in eligible}
    picks = [(dish, price, n) for (dish, price), n in zip(shown.dishes, draft.counts, strict=True) if n]
    if not picks or any(prices.get(dish) != price for dish, price, n in picks):
        raise HTTPException(409, "Menu changed")
    shop._cart_limits = shop._bounded(limits)
    shop._cart_limits = shop._bounded(CheckoutLimits(max_eta_minutes=shown.filters.max_eta_minutes))
    shop._reset()
    revision = shown.revision
    added = 0
    for dish, _, count in picks:
        result = await _read(client, "add_to_cart", dict(
            action="add", dish_id=dish, quantity=count, expected_revision=revision
        ))
        if not result.get("ok"):
            break
        revision += 1
        added += count
        # Keep only the trusted menu and its revision, never the invitation.
        shop._group_menu = (revision, (shown.restaurant, shown.filters))
    return {"added": added, "requested": sum(draft.counts)}


def install_groups(app, chats, authenticate, connect):
    # The chat registry already bounds memory. Lookups and increments never await.
    @app.post("/api/genie/group/pick")
    async def pick(body: Pick):
        for state in chats.values():
            draft = state.draft
            if draft and draft.code == body.code and not state.busy and draft.expires > monotonic():
                return draft.update(body)
        raise HTTPException(404, "Group unavailable")

    @app.post("/api/genie/group/host")
    async def host(body: Host, request: Request):
        key, token = await authenticate(request)
        state = chats.get((key, str(body.chat)))
        if not state or state.busy or monotonic() - state.touched >= 900:
            raise HTTPException(409, "Open a fresh menu")
        shop = state.shopping
        if not shop._shown or body.turn != shop._shown.turn or not shop.share_items:
            raise HTTPException(409, "Menu changed")
        if body.action == "create":
            state.draft = Draft(body.turn, shop.share_items)
            return {"code": state.draft.code}
        draft = state.draft
        if not draft or body.code != draft.code or draft.turn != body.turn:
            raise HTTPException(409, "Group unavailable")
        if body.action == "close":
            state.draft = None
            return {"closed": True}
        if draft.expires <= monotonic() or draft.version != body.version or not draft.version:
            raise HTTPException(409, "Review the latest picks")
        state.draft = None
        state.busy = True
        try:
            async with asyncio.timeout(45), connect(token, request.scope["server"][1]) as client:
                return await transfer(shop, client, draft, state.limits)
        finally:
            state.busy = False
