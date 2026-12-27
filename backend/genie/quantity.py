"""Resolve explicit quantity follow-ups against the last cart shown to this user."""

import re
from dataclasses import dataclass
from typing import Literal

WORDS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


@dataclass(frozen=True)
class EditResult:
    status: Literal["updated", "unchanged", "clarify", "refresh", "rejected"]
    message: str


def quantity(text: str) -> int | None:
    words = " ".join(text.casefold().split())
    hindi = {"ek": 1, "do": 2, "teen": 3, "chaar": 4, "paanch": 5}
    change = re.fullmatch(
        r"(?:(?:isko|ise|quantity) )?(ek|do|teen|chaar|paanch|[1-9][0-9]?) (?:kar do|kardo)[.!]?",
        words,
    )
    if change:
        value = change[1]
        return int(value) if value.isdigit() else hindi[value]
    match = re.fullmatch(
        r"(?:please )?(?:make (?:it|that)|set (?:the )?quantity to) ([a-z]+|[1-9][0-9]?)(?: please)?[.!]?",
        words,
    )
    if not match:
        return None
    value = match[1]
    if value.isdigit():
        return int(value)
    return WORDS.index(value) + 1 if value in WORDS else None


async def edit_quantity(client, text: str, *, shown_revision: int | None) -> EditResult:
    """Use the authenticated conversation's last displayed revision. Never retry writes."""
    count = quantity(text)
    if count is None:
        return EditResult("clarify", "What quantity would you like, from 1 to 99?")
    refresh = EditResult("refresh", "Please review the latest cart before editing.")
    if type(shown_revision) is not int or shown_revision < 0:
        return refresh
    response = await client.call_tool("view_cart", {})
    cart = response.structured_content
    if (
        response.model_dump(by_alias=True).get("isError", False)
        or not isinstance(cart, dict)
        or type(cart.get("revision")) is not int
        or cart["revision"] != shown_revision
    ):
        return refresh
    items = cart.get("quantities")
    if not isinstance(items, dict):
        return refresh
    if not items:
        return EditResult("clarify", "Which dish would you like to add?")
    if len(items) != 1:
        return EditResult("clarify", f"Which dish should I change to {count}?")
    dish, current = next(iter(items.items()))
    if (
        not isinstance(dish, str)
        or not re.fullmatch(r"D[0-9]{4}", dish)
        or type(current) is not int
        or not 1 <= current <= 99
    ):
        return refresh
    if count == current:
        return EditResult("unchanged", f"The quantity is already {count}.")
    result = await client.call_tool(
        "add_to_cart",
        {
            "action": "set",
            "dish_id": dish,
            "quantity": count,
            "expected_revision": shown_revision,
        },
    )
    data = result.structured_content
    if (
        result.model_dump(by_alias=True).get("isError", False)
        or not isinstance(data, dict)
        or data.get("reason") == "stale_revision"
    ):
        return refresh
    if data.get("ok") is False:
        return EditResult("rejected", "The cart rejected this change.")
    saved = data.get("cart")
    if (
        data.get("ok") is not True
        or not isinstance(saved, dict)
        or saved.get("revision") != shown_revision + 1
        or saved.get("quantities") != {dish: count}
    ):
        return refresh
    return EditResult("updated", f"Quantity updated to {count}.")


def requested_units(words: str) -> int | None:
    """Interpret simple single-dish counts. Conflicting counts need clarification."""
    number = r"([0-9]+|" + "|".join(WORDS) + r")"
    order = re.match(
        r"(?:please )?(?:order|add|get)(?: me)? " + number
        + r" (?!minutes?\b|mins?\b|rupees?\b|options?\b|restaurants?\b)[a-z]",
        words,
    )
    servings = re.search(r"\bfor " + number + r"(?: people| persons)?(?: please)?$", words)
    if servings and servings[1].isdigit() and " people" not in servings[0] and " persons" not in servings[0]:
        return None  # A bare price such as "dosa for 99" is ambiguous.
    if order and re.search(r"\band (?:another )?" + number + r"\b", words):
        return None
    counts = set()
    for match in (order, servings):
        if match:
            value = match[1]
            if value.isdigit() and len(value) > 2:
                return None
            counts.add(int(value) if value.isdigit() else WORDS.index(value) + 1)
    if not counts:
        return 1
    return counts.pop() if len(counts) == 1 and 0 not in counts else None


def tracking_request(text):
    words = " ".join(text.casefold().split()).rstrip(".!?।")
    return bool(re.fullmatch(
        r"(?:please )?(?:track (?:my )?(?:(?:last|latest|current) )?order|where is my order|"
        r"(?:show )?(?:my )?(?:delivery|order) status|has my order arrived|"
        r"when will my (?:food|order) arrive|(?:mera )?order kaha[n]? hai|ऑर्डर कहाँ है)", words))


def cart_command(text):
    """Recognize a single cart operation, never turn a qualified yes into approval."""
    words = " ".join(text.casefold().replace("’", "'").split()).rstrip(".!?।")
    words = re.sub(r"^(?:(?:yes|haan|actually|please),? )+(?:but )?", "", words)
    words = re.sub(r" (?:instead|first|please)$", "", words)
    if re.fullmatch(
        r"(?:(?:show(?: me)?|view|open|edit) )?(?:(?:my|the) )?(?:cart|basket)(?: summary)?|"
        r"what(?:'s| is) in my (?:cart|basket)|how much is my cart|what have i added|"
        r"show selected items|cart dikhao", words):
        return "view", "", None
    if re.fullmatch(r"(?:clear|empty) (?:(?:my|the) )?(?:cart|basket)|"
                    r"remove (?:everything|all items)(?: from (?:my |the )?(?:cart|basket))?", words):
        return "clear", "", None
    if words in {"make it zero", "make it 0", "remove it"}:
        return "remove", "", None
    match = re.fullmatch(r"(?:remove|delete) (one )?(?:the )?(.+?)(?: from (?:my |the )?(?:cart|basket))?", words)
    if match:
        return ("minus" if match[1] else "remove"), match[2], None
    match = re.fullmatch(r"set (d[0-9]{4}) to ([1-9][0-9]?)", words)
    if match:
        return "set", match[1], int(match[2])
    number = r"([1-9][0-9]?|" + "|".join(WORDS) + r")"
    named = re.fullmatch(r"make (?:the )?(.+?) (?:to )?" + number, words)
    if named and named[1] not in {"it", "that"}:
        name, value = named.groups()
        return "set", name, int(value) if value.isdigit() else WORDS.index(value) + 1
    edit = re.fullmatch(
        r"(?:change|update|set|reduce|increase) (?:the )?(?:quantity of )?(.+?)"
        r"(?: quantity)? to " + number + r"(?: servings?| portions?)?", words)
    if edit:
        target, value = edit.groups()
        if target == "quantity":
            target = ""
        return "set", target, int(value) if value.isdigit() else WORDS.index(value) + 1
    only = re.fullmatch(r"i want only " + number + r" (.+?) dishes", words)
    if only:
        value, target = only.groups()
        return "set", target, int(value) if value.isdigit() else WORDS.index(value) + 1
    count = quantity(words)
    if count is not None:
        return "set", "", count


def history_request(text):
    words = " ".join(text.casefold().split()).rstrip(".!?।")
    if words in {"what did i order yesterday", "kal maine kya order kiya", "कल मैंने क्या ऑर्डर किया"}:
        return "yesterday"
    if re.fullmatch(r"(?:please )?(?:(?:show(?: me)?|list|view) )?(?:my )?"
                    r"(?:(?:(?:previous|past|recent|last(?: five| 5)?) )?orders|order history)"
                    r"|mere orders dikhao|मेरे ऑर्डर दिखाओ", words):
        return "recent"
