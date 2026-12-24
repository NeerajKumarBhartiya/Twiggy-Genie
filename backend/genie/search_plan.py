"""Validate a proposed search before handing it to the MCP client."""

from backend.commerce.search import SearchFilters


def search_tool() -> dict:
    schema = SearchFilters.model_json_schema()
    schema["properties"]["avoid"]["uniqueItems"] = True
    # Some providers emit null instead of omitting optional numeric filters.
    props = schema["properties"]
    for field in ("min_rating", "min_spice"):
        props[field] = {"anyOf": [props[field], {"type": "null"}]}
    return {
        "type": "function",
        "function": {
            "name": "search_restaurants",
            "description": (
                "Find dishes. Use canonical allergen names. One rupee is 100 paise. "
                "Unit price excludes fees. Never treat it as the final cart total."
            ),
            "parameters": schema,
        },
    }


def checked_search(name: str, arguments: dict, required: SearchFilters) -> dict:
    """Required constraints come from trusted application state, never the model."""
    if name != "search_restaurants":
        raise ValueError("Unexpected tool")
    if not isinstance(arguments, dict):
        raise TypeError("Expected a search object")
    normalized = {
        key: value
        for key, value in arguments.items()
        if value is not None or key not in ("min_rating", "min_spice")
    }
    plan = SearchFilters.model_validate(normalized, strict=True)
    if len(plan.avoid) != len(set(plan.avoid)):
        raise ValueError("Duplicate allergen")
    if not set(required.avoid).issubset(plan.avoid):
        raise ValueError("Missing allergen exclusion")
    if required.diet is not None and plan.diet != required.diet:
        raise ValueError("Diet changed")
    for key in ("max_unit_paise", "max_eta_minutes"):
        cap = getattr(required, key)
        value = getattr(plan, key)
        if cap is not None and (value is None or value > cap):
            raise ValueError("Missing or relaxed limit")
    if plan.min_spice < required.min_spice or plan.min_rating < required.min_rating:
        raise ValueError("Minimum filter relaxed")
    for key in ("dish", "cuisine"):
        target = getattr(required, key)
        if target is not None and getattr(plan, key) != target:
            raise ValueError("Search target changed")
    return plan.model_dump(exclude_none=True, exclude_unset=True)
