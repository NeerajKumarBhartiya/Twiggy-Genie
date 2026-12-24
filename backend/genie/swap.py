"""Offer milder replacements from the same restaurant without changing the cart."""

import re
from dataclasses import dataclass, field

from backend.commerce.search import SearchFilters
from backend.genie.selection import CHOICES, _menu, _read


@dataclass(frozen=True)
class SwapOffer:
    session_key: bytes = field(repr=False)
    chat: str
    turn: str
    revision: int
    restaurant: str
    request: str
    filters: SearchFilters = field(repr=False)
    source: tuple[str, str, int, int]
    options: tuple[tuple[str, str, int, int], ...]


def _details(row):
    return row["id"], row["name"], row["price_paise"], row["spice_level"]


async def offer_swap(client, restaurant, filters, text, *, session_key, chat, turn):
    """Use trusted chat context. Return no offer if the source is ambiguous."""
    if not session_key or not chat or not turn:
        raise ValueError("Missing chat context")
    request = " ".join(text.casefold().split())
    match = re.fullmatch(
        r"(?:swap|replace) (?:the )?([\w -]{1,150}) (?:for|with) something (?:less spicy|milder)[.?!]?",
        request,
    )
    if not match:
        return None, []
    cart = await _read(client, "view_cart", {})
    revision = cart["revision"]
    ids = cart["quantities"]
    if type(revision) is not int or revision < 0 or not ids:
        return None, []
    saved = filters.model_copy(deep=True, update={"dish": None, "min_spice": 0})
    rows = await _menu(client, restaurant, saved)
    current = [r for r in rows if r["id"] in ids]
    if {r["id"] for r in current} != set(ids):
        return None, []
    target = re.compile(r"\b" + re.escape(match[1]) + r"\b")
    sources = [r for r in current if target.search(r["name"].casefold())]
    if len(sources) != 1:
        return None, []
    source = sources[0]
    options = [
        r
        for r in rows
        if r["id"] not in ids
        and r["spice_level"] < source["spice_level"]
        and r["price_paise"] <= source["price_paise"]
    ][:3]
    if not options:
        return None, []
    return SwapOffer(
        session_key,
        chat,
        turn,
        revision,
        restaurant,
        request,
        saved,
        _details(source),
        tuple(map(_details, options)),
    ), options


async def choose_swap(client, shown: SwapOffer, text: str, *, session_key, chat, turn):
    if (session_key, chat, turn) != (shown.session_key, shown.chat, shown.turn):
        return "refresh"
    answer = " ".join(text.casefold().split())
    index = next(
        (
            i
            for i, forms in enumerate(CHOICES)
            if answer in forms and not answer.startswith("add ")
        ),
        None,
    )
    if index is None or index >= len(shown.options):
        return "Which replacement would you like?"
    fresh, _ = await offer_swap(
        client,
        shown.restaurant,
        shown.filters,
        shown.request,
        session_key=session_key,
        chat=chat,
        turn=turn,
    )
    if fresh != shown:
        return "refresh"
    result = await _read(
        client,
        "add_to_cart",
        {
            "action": "swap",
            "dish_id": shown.source[0],
            "replacement_id": shown.options[index][0],
            "expected_revision": shown.revision,
        },
    )
    if result.get("ok") is True:
        return "swapped"
    return "refresh" if result.get("reason") == "stale_revision" else "rejected"
