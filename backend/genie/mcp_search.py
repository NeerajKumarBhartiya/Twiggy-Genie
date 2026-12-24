"""Run a validated search through the caller's authenticated MCP session."""

from backend.commerce.search import SearchFilters
from backend.genie.planner import PlanningError, SearchProposal, plan_search
from backend.genie.search_plan import checked_search


async def search(
    client, text: str, required: SearchFilters, *, api_key: str, transport=None
) -> tuple[SearchProposal, dict]:
    """Only search is permitted. Leave saved profile enforcement to commerce."""
    proposal = await plan_search(text, required, api_key=api_key, transport=transport)
    arguments = checked_search("search_restaurants", proposal.arguments, required)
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
