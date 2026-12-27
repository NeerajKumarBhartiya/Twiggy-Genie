"""Run a validated search through the caller's authenticated MCP session."""

import re
import unicodedata
from dataclasses import replace

from backend.commerce.search import SearchFilters
from backend.genie.planner import PlanningError, SearchProposal, plan_search
from backend.genie.search_plan import checked_search


# Match whole ingredients in any supported script. Keep Devanagari combining
# marks attached to words instead of treating them as regex word boundaries.
_ALIASES = {
    "peanut": "peanut peanuts groundnut groundnuts moongfali mungfali moongphali "
              "mungphali moongfalli moongfalee mungfalee singdana shengdana मूंगफली मूँगफली मूगफली",
    "dairy": "milk dairy doodh dudh dhoodh दूध डेयरी",
    "egg": "egg eggs anda ande anday अंडा अंडे अण्डा अण्डे",
    "gluten": "gluten ग्लूटेन",
    "soy": "soy soya सोया",
    "shellfish": "shellfish shrimp prawns prawn crab jhinga झींगा शेलफिश",
    "tree_nut": "treenut treenuts badam badaam kaju cashew cashews almond almonds काजू बादाम",
}
_FOODS = {word: (name,) for name, words in _ALIASES.items() for word in words.split()}
_FOODS.update({"nut": ("peanut", "tree_nut"), "nuts": ("peanut", "tree_nut")})
_MEAT = {"chicken", "chiken", "chikn", "chickn", "chikin", "murga", "murgi",
         "machhli", "machli", "gosht", "keema", "कीमा", "गोश्त", "मुर्गी", "murgh", "murg", "mutton", "meat", "fish",
        "pork", "beef", "lamb", "nonveg", "nonvegetarian", "seafood", "चिकन",
        "मटन", "मछली", "मुर्गा", "मांसाहारी", "नॉनवेज"}
_INGREDIENTS = dict(_FOODS)
_INGREDIENTS.update({x: ("meat",) for x in _MEAT})
_INGREDIENTS.update({term: ("dairy",) for term in "paneer cheese butter ghee पनीर घी".split()})

_PREFIX = re.compile(
    r"(?:^| )(?:no|not|without|avoid|skip|exclude|leave out|allergic to|allergy to|free of|bina|बिना|"
    r"(?:can't|cant|cannot|can not|don't|dont|do not) (?:eat|have|consume)|"
    r"(?:don't|dont|do not) (?:add|include|want|like|need)|allergens?) $"
)
_SUFFIX = re.compile(
    r" (?:free|mat|मत|allergies|allergy|se al{1,2}erg[iy]|ke bina|nahin?|"
    r"के बिना|नहीं|से एलर्जी|फ्री)(?: |$)"
)
_JOIN = {"and", "or", "aur", "ya", "और", "या", "&", "+", "/"}
_FORMS = {"oil", "oils", "butter", "sauce", "powder", "flour", "tel", "तेल"}


def _ingredient_groups(text: str):
    """Apply an explicit exclusion cue to its whole connected ingredient list."""
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    text = re.sub(r"[-_‐‑–—:()‘“”\"*]", " ", text)
    text = re.sub(r"(?<![a-z])'|'(?![a-z])", " ", text)
    text = re.sub(r"[,，、،]", " , ", text)
    text = re.sub(r"([/&+.!?।;])", r" \1 ", text)
    words = " ".join(text.split())
    words = re.sub(r"(?<!\S)(?:tree nuts?|ट्री नट्स?)(?!\S)", "treenut", words)
    words = re.sub(r"(?<!\S)(?:non veg(?:etarian)?|नॉन वेज)(?!\S)", "nonveg", words)
    words = re.sub(r"\b(?:mock|vegan|plant based|meatless|soy|soya) (?:chicken|meat|fish)\b",
                   lambda m: m[0].split()[0], words)
    words = re.sub(r"\b(?:non dairy|(?:cocoa|apple|sunflower) butter)\b", "substitute", words)
    tokens = words.split()
    i = 0
    while i < len(tokens):
        if tokens[i] not in _INGREDIENTS:
            i += 1
            continue
        start = i
        group = []
        while True:
            group.append(tokens[i])
            i += 1
            if tokens[i:i + 2] in (["ka", "tel"], ["का", "तेल"]):
                i += 2
            elif i < len(tokens) and tokens[i] in _FORMS:
                i += 1
            # Consume separators only when another known ingredient follows.
            j = i
            if j < len(tokens) and tokens[j] == ",":
                j += 1
            if j < len(tokens) and tokens[j] in _JOIN:
                j += 1
            if j == i or j >= len(tokens) or tokens[j] not in _INGREDIENTS:
                break
            i = j
        before = " ".join(tokens[max(0, start - 4):start]) + " "
        after = " " + " ".join(tokens[i:i + 4])
        yield group, bool(_PREFIX.search(before) or _SUFFIX.match(after))


def explicit_exclusions(text: str) -> set[str]:
    """Only catalogue allergen codes may cross the MCP boundary."""
    return {code for group, excluded in _ingredient_groups(text) if excluded
            for token in group for code in _FOODS.get(token, ())}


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
    client, text: str, required: SearchFilters, *, api_key: str, transport=None, dialogue=None,
    cache_scope=None,
) -> tuple[SearchProposal, dict]:
    """Only search is permitted. Leave saved profile enforcement to commerce."""
    if restaurant_request(text)[1] and not (dialogue and (dialogue.history or dialogue.recovering)):
        proposal = SearchProposal(required.model_dump(exclude_none=True, exclude_unset=True), None, None)
    else:
        proposal = await plan_search(
            text, required, api_key=api_key, transport=transport, dialogue=dialogue,
            cache_scope=cache_scope,
        )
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


def profile_conflict(text, diet, allergens):
    """Explain explicit ingredient conflicts. Catalogue checks remain authoritative."""
    for group, excluded in _ingredient_groups(text):
        if excluded:
            continue
        for token in group:
            for ingredient in _INGREDIENTS[token]:
                if ingredient in allergens:
                    return "allergy", ingredient.replace("_", " ")
                if ((ingredient in {"meat", "shellfish"} and diet != "nonveg")
                        or (ingredient == "egg" and diet in {"veg", "jain"})):
                    return "diet", {"veg": "vegetarian", "jain": "Jain", "eggetarian": "eggetarian"}[diet]
    return None
