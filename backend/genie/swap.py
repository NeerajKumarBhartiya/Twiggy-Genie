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


_NEGATIVE = re.compile(
    r"\b(?:no|not|never|don['\u2019]?t|do\s+not|won['\u2019]?t|wouldn['\u2019]?t|"
    r"shouldn['\u2019]?t|cannot|can['\u2019]?t|stop|cancel|keep|mat|nahi+n?|nhi|nai|na)\b"
    r"|नहीं|मत"
)
_PRICE = re.compile(
    r" (under|below|less than|at most|up to|within) (?:₹|rs\.?|inr)\s*"
    r"([0-9]{1,7})(?:\.([0-9]{1,2}))?[.!?]?$"
)
_CONSTRAINT = re.compile(
    r"[0-9₹$€£]|\b(?:budget|price|cost|rs|inr|rupees?|under|below|within|"
    r"less than|at most|up to|cheaper|hundred|thousand|sau|rupaye|total|"
    r"avoid|without|allerg\w*|exclude|checkout|order|confirm)\b"
)


def _limits(text):
    """Keep the amount in integer paise. Unparsed constraints need clarification."""
    request = " ".join(text.casefold().split())
    if _NEGATIVE.search(request):
        return "", None, True
    match = _PRICE.search(request)
    cap = None
    if match:
        amount = int(match[2]) * 100 + int((match[3] or "").ljust(2, "0"))
        cap = amount - int(match[1] in {"under", "below", "less than"})
        request = request[: match.start()]
    return request, cap, bool(_CONSTRAINT.search(request))


def _target(request):
    """An empty target requires exactly one cart item. None means unsupported."""
    phrase = request.removesuffix(" please").rstrip(".!?")
    phrase = phrase.removeprefix("please ").removesuffix(" please")
    if phrase in {
        "make it less spicy",
        "make it milder",
        "something less spicy",
        "something milder",
        "show me something less spicy",
        "kuch kam spicy dikhao",
        "thoda kam spicy dikhao",
        "kam teekha dikhao",
        "isko kam spicy karo",
        "kuch kam teekha dikhao",
        "kam spicy chahiye",
    }:
        return ""
    for pattern in (
        r"(?:swap|replace|change) (?:the )?([\w -]{1,150}) (?:for|with|to) something (?:less spicy|milder)",
        r"make (?:the )?([\w -]{1,150}) (?:less spicy|milder)",
        r"([\w -]{1,150}) ki jagah (?:kuch )?kam (?:spicy|teekha) dikhao",
        r"([\w -]{1,150}) ko (?:thoda )?kam (?:spicy|teekha) karo",
    ):
        match = re.fullmatch(pattern, phrase)
        if match:
            name = match[1]
            return (
                "" if name in {"it", "this", "this one", "that", "that one"} else name
            )
    return None


def is_milder_request(text):
    phrase, _, blocked = _limits(text)
    return not blocked and _target(phrase) is not None


async def offer_swap(client, restaurant, filters, text, *, session_key, chat, turn):
    """Use trusted chat context. Return no offer if the source is ambiguous."""
    if not session_key or not chat or not turn:
        raise ValueError("Missing chat context")
    request = " ".join(text.casefold().split())
    phrase, cap, blocked = _limits(request)
    if blocked:
        return None, []
    name = _target(phrase)
    if name is None:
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
    sources = current
    if name:
        target = re.compile(r"\b" + re.escape(name) + r"\b")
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
        and (cap is None or r["price_paise"] * ids[source["id"]] <= cap)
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


async def swap_prompt(client, restaurant, filters, text, *, session_key, chat, turn):
    """Return one question for the chat controller, or defer unrelated messages."""
    request = " ".join(text.casefold().split())
    phrase, _, blocked = _limits(request)
    if blocked or _target(phrase) is None:
        return None, [], None
    shown, rows = await offer_swap(
        client, restaurant, filters, text, session_key=session_key, chat=chat, turn=turn
    )
    if shown:
        return shown, rows, "Which milder replacement would you like?"
    cart = await _read(client, "view_cart", {})
    if not cart["quantities"]:
        return None, [], "Your cart is empty. What would you like to try?"
    if len(cart["quantities"]) > 1 and not _target(phrase):
        return None, [], "Which dish would you like to replace?"
    return None, [], "I couldn't find a matching swap. Which dish should I check next?"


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
