"""Resolve explicit selections from a server-held shortlist for one chat turn."""

from dataclasses import dataclass, field

from pydantic import PrivateAttr

from backend.commerce.search import SearchFilters

CHOICES = (
    {"1", "one", "first", "the first one", "option 1", "add the first one"},
    {"2", "two", "second", "the second one", "option 2", "add the second one"},
    {"3", "three", "third", "the third one", "option 3", "add the third one"},
)


@dataclass(frozen=True)
class Shortlist:
    session_key: bytes = field(repr=False)
    chat: str
    turn: str
    revision: int
    restaurant: str
    filters: SearchFilters = field(repr=False)
    dishes: tuple[tuple[str, int], ...]
    units: int = 1


async def _read(client, tool, args):
    result = await client.call_tool(tool, args)
    if result.model_dump(by_alias=True).get("isError") or not isinstance(
        result.structured_content, dict
    ):
        raise ValueError("Unexpected MCP response")
    return result.structured_content


class MenuFilters(SearchFilters):
    """Local name preferences are never sent as extra MCP arguments."""
    _skip_paneer: bool = PrivateAttr(default=False)


async def _menu(client, restaurant, filters):
    args = filters.model_dump(exclude_none=True, exclude_unset=True)
    page = await _read(
        client, "get_menu", {**args, "restaurant_id": restaurant, "limit": 100}
    )
    rows = [row for row in page["items"] if row["restaurant_id"] == restaurant]
    if isinstance(filters, MenuFilters) and filters._skip_paneer:
        rows = [row for row in rows if "paneer" not in row["name"].casefold()
                and "पनीर" not in row["name"]]
    return rows


async def shortlist(
    client, restaurant, filters, *, session_key, chat, turn, dish_id=None
):
    """The controller must supply trusted identifiers and render dish names as text."""
    if not session_key or not chat or not turn:
        raise ValueError("Missing chat context")
    cart = await _read(client, "view_cart", {})
    revision = cart["revision"]
    if type(revision) is not int or revision < 0:
        raise ValueError("Invalid revision")
    saved = filters.model_copy(deep=True)
    rows = await _menu(client, restaurant, saved)
    if dish_id is not None:
        rows = [row for row in rows if row["id"] == dish_id]
    rows = rows[:3]
    if not rows:
        return None, []
    dishes = tuple((row["id"], row["price_paise"]) for row in rows)
    return Shortlist(session_key, chat, turn, revision, restaurant, saved, dishes), rows


async def select_dish(client, shown: Shortlist, text: str, *, session_key, chat, turn):
    """Only accept a selection for the current server-side turn. Never order here."""
    if (session_key, chat, turn) != (shown.session_key, shown.chat, shown.turn):
        return "refresh"
    answer = " ".join(text.casefold().split())
    index = next((i for i, forms in enumerate(CHOICES) if answer in forms), None)
    if index is None or index >= len(shown.dishes):
        return "Which listed dish would you like to add?"
    cart = await _read(client, "view_cart", {})
    if cart.get("revision") != shown.revision:
        return "refresh"
    dish, price = shown.dishes[index]
    rows = await _menu(client, shown.restaurant, shown.filters)
    if not any(row["id"] == dish and row["price_paise"] == price for row in rows):
        return "refresh"
    result = await _read(
        client,
        "add_to_cart",
        {
            "action": "add",
            "dish_id": dish,
            "quantity": shown.units,
            "expected_revision": shown.revision,
        },
    )
    if result.get("ok") is not True:
        return "refresh" if result.get("reason") == "stale_revision" else "rejected"
    return "added"
