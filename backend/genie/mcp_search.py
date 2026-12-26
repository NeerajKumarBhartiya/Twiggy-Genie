"""Run a validated search through the caller's authenticated MCP session."""

import re
from dataclasses import replace

from backend.commerce.search import SearchFilters
from backend.genie.planner import PlanningError, SearchProposal, plan_search
from backend.genie.search_plan import checked_search


_FOODS = {
    "milk": ("dairy",), "dairy": ("dairy",), "egg": ("egg",),
    "gluten": ("gluten",), "peanut": ("peanut",), "groundnut": ("peanut",),
    "soy": ("soy",), "soya": ("soy",), "shellfish": ("shellfish",),
    "tree nut": ("tree_nut",), "nut": ("peanut", "tree_nut"),
}
_TERM = r"\b(?:" + "|".join(_FOODS) + r")s?\b"


# Match explicit Hindi / Hinglish exclusions without treating a dish name as a ban.
_LOCAL_FOODS = {
    "peanut": r"मू[ँं]?गफली|मूँगफली|mungfali|moongfali|peanuts?",
    "dairy": r"दूध|डेयरी|doodh|dudh|milk|dairy",
    "egg": r"अंडा|अंडे|anda|ande|eggs?",
    "soy": r"सोया|soya?",
    "gluten": r"ग्लूटेन|gluten",
    "shellfish": r"शेलफिश|shellfish",
    "tree_nut": r"ट्री नट्स|tree nuts?",
}


def local_exclusions(words: str) -> set[str]:
    result = set()
    for name, term in _LOCAL_FOODS.items():
        food = rf"(?:{term})"
        if re.search(
            rf"(?:^|[ ,])(?:(?:बिना|bina) {food}|{food} "
            rf"(?:के बिना|मत डालो|नहीं|से एलर्जी|फ्री|ke bina|mat dalo|nahi|se allergy|free))"
            r"(?=$|[ ,.!?।])", words
        ):
            result.add(name)
    return result


def explicit_exclusions(text: str) -> set[str]:
    """Supplement planner filters for common explicit exclusions in this search."""
    words = " ".join(re.sub(r"[-_]", " ", text.casefold()).split())
    separator = r"(?: ?, ?(?:(?:and|or|aur) )?| ?[/&+] ?| (?:and|or|aur) )"
    foods = rf"({_TERM}(?:{separator}{_TERM})*)"
    lists = re.findall(
        r"\b(?:no|without|avoid|allergic to|allergy to|free of|bina) " + foods, words
    )
    lists.extend(re.findall(foods + r" (?:free|(?:se )?allerg(?:y|ies)|ke bina)\b", words))
    return local_exclusions(words) | {
        key
        for group in lists
        for term in re.findall(_TERM, group)
        for key in _FOODS[term.removesuffix("s")]
    }


# Catalogue names have a numeric branch suffix. Only bypass planning for
# unambiguous menu requests with no extra free-form food constraints.
_BRANCH = r"([a-z][a-z&'’.-]*(?: [a-z&'’.-]+){0,6} [0-9]{1,4})"
_DIRECT = re.compile(
    r"(?:please )?(?:order from|show me|show|find|menu for|show me the menu for) "
    + _BRANCH + r"(?: in (?:bengaluru|chennai|delhi|hyderabad|mumbai|pune))?"
    r"(?:,? whatever they recommend)?"
)


def restaurant_request(text):
    words = " ".join(text.casefold().split()).rstrip(".!?")
    direct = _DIRECT.fullmatch(words)
    if direct and not re.search(
        r"\b(?:from|under|below|within|for|budget|upto|to|than|max|around|in|at|without|no)\b",
        direct[1],
    ):
        return direct[1], True
    branch = re.search(r"\bfrom " + _BRANCH + r"\b", words)
    if branch:
        return branch[1], False
    other = re.search(r"\bfrom ([\w &'’.-]+?)(?=,|[?!]|$)", words)
    return (other[1].strip(), False) if other else ("", False)


# Exact requests only. Leave compound requests and negations to the planner.
_SIMPLE_DISH = re.compile(
    r"(?:(?:bhai|please) )?(?:(?:i said|i want|show me|find|mujhe|मुझे) )?"
    r"(?:(veg|vegetarian) )?"
    r"(biryani|बिरयानी|dosa|idli|rasmalai|gulab jamun|paneer|fried rice|"
    r"pav bhaji|chole bhature|noodles|paratha|thali|kathi roll|brownie)"
    r"(?: chahiye| चाहिए| please)?(?: under ₹?([1-9][0-9]{0,4}))?"
    r"(?: within ([1-9][0-9]{0,2}) minutes?)?"
)


def normalize_food(text):
    return re.sub(r"\b(?:briyani|biriyani|biryanii)\b", "biryani", text, flags=re.I)


def dish_request(text, filters):
    words = " ".join(normalize_food(text).casefold().split()).rstrip(".!?।")
    match = _SIMPLE_DISH.fullmatch(words)
    if not match:
        return None
    veg, dish, price, eta = match.groups()
    if veg and filters.diet not in (None, "veg", "jain"):
        return None
    changes = {"dish": "biryani" if dish == "बिरयानी" else dish, "cuisine": None}
    if veg and filters.diet is None:
        changes["diet"] = "veg"
    if price:
        cap = int(price) * 100 - 1
        changes["max_unit_paise"] = cap if filters.max_unit_paise is None else min(cap, filters.max_unit_paise)
    if eta:
        changes["max_eta_minutes"] = (int(eta) if filters.max_eta_minutes is None
                                      else min(int(eta), filters.max_eta_minutes))
    return filters.model_copy(update=changes, deep=True)


async def search(
    client, text: str, required: SearchFilters, *, api_key: str, transport=None, dialogue=None
) -> tuple[SearchProposal, dict]:
    """Only search is permitted. Leave saved profile enforcement to commerce."""
    if restaurant_request(text)[1] and not (dialogue and (dialogue.history or dialogue.recovering)):
        proposal = SearchProposal(required.model_dump(exclude_none=True, exclude_unset=True), None, None)
    else:
        proposal = await plan_search(text, required, api_key=api_key, transport=transport, dialogue=dialogue)
    arguments = checked_search("search_restaurants", proposal.arguments, required)
    avoid = explicit_exclusions(text)
    if dialogue:
        avoid.update(dialogue.exclusions)
    if avoid:
        arguments["avoid"] = sorted(avoid.union(arguments.get("avoid", [])))
        proposal = replace(proposal, arguments=arguments)
    result = await client.call_tool("search_restaurants", {**arguments, "limit": 100})
    data = result.structured_content
    if (
        result.model_dump(by_alias=True).get("isError", False)
        or not isinstance(data, dict)
        or type(data.get("total")) is not int
        or not isinstance(data.get("items"), list)
        or not 0 <= len(data["items"]) <= min(data["total"], 100)
        or data.get("offset") != 0
        or data.get("limit") != 100
    ):
        raise PlanningError("Invalid restaurant search response")
    return proposal, data
