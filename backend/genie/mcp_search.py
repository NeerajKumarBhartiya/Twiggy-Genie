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


def explicit_exclusions(text: str) -> set[str]:
    """Supplement planner filters for common explicit exclusions in this search."""
    words = " ".join(re.sub(r"[-_]", " ", text.casefold()).split())
    lists = re.findall(
        r"\b(?:no|without|avoid|allergic to|allergy to|free of) ("
        + _TERM + r"(?:(?:, ?(?:and |or )?| and | or | & )" + _TERM + r")*)",
        words,
    )
    lists.extend(re.findall("(" + _TERM + r") free\b", words))
    return {
        key
        for group in lists
        for term in re.findall(_TERM, group)
        for key in _FOODS[term.removesuffix("s")]
    }


async def search(
    client, text: str, required: SearchFilters, *, api_key: str, transport=None
) -> tuple[SearchProposal, dict]:
    """Only search is permitted. Leave saved profile enforcement to commerce."""
    proposal = await plan_search(text, required, api_key=api_key, transport=transport)
    arguments = checked_search("search_restaurants", proposal.arguments, required)
    avoid = explicit_exclusions(text)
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
