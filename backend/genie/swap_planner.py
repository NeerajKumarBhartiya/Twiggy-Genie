"""Interpret a milder-dish follow-up. Only the user can choose a replacement."""

import json
import re
from dataclasses import dataclass, field

import httpx

from backend.genie.planner import MODEL, URL, PlanningError, _tokens, _unique
from backend.genie.swap import _limits, swap_prompt

TOOL = {
    "type": "function",
    "function": {
        "name": "suggest_milder",
        "description": "Find milder alternatives for a current cart dish. No edits.",
        "parameters": {
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "description": "Exact dish words from the user, or empty for an implicit reference.",
                }
            },
            "required": ["source"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True)
class SwapPlan:
    phrase: str | None = field(repr=False)
    input_tokens: int | None
    output_tokens: int | None


def _parse(raw, text):
    try:
        result = json.loads(raw, object_pairs_hook=_unique)
        (choice,) = result["choices"]
        if result["model"] != MODEL:
            raise ValueError
        usage = result.get("usage") or {}
        counts = (
            _tokens(usage.get("prompt_tokens")),
            _tokens(usage.get("completion_tokens")),
        )
        calls = choice["message"].get("tool_calls")
        if choice["finish_reason"] == "stop" and not calls:
            return SwapPlan(None, *counts)
        (call,) = calls
        fn = call["function"]
        if (
            choice["finish_reason"] != "tool_calls"
            or call["type"] != "function"
            or fn["name"] != "suggest_milder"
        ):
            raise ValueError
        args = json.loads(fn["arguments"], object_pairs_hook=_unique)
        if not isinstance(args, dict) or set(args) != {"source"}:
            raise ValueError
        name = args["source"]
        if not isinstance(name, str):
            raise TypeError
        if not name:
            return SwapPlan("make it milder", *counts)
        if not re.fullmatch(r"[\w][\w -]{0,149}", name) or name != name.strip():
            raise ValueError
        if not re.search(r"\b" + re.escape(name.casefold()) + r"\b", text.casefold()):
            raise ValueError
        if name.casefold() in {"it", "this", "this one", "that", "that one", "the"}:
            raise ValueError
        return SwapPlan(f"swap the {name} for something milder", *counts)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise PlanningError("Invalid swap proposal") from None


async def plan_swap(text, *, api_key, transport=None):
    """Call only for a possible swap in an active cart conversation."""
    if not isinstance(text, str) or not text.strip() or len(text) > 500:
        raise PlanningError("Invalid swap message")
    _, cap, blocked = _limits(text)
    if blocked or cap is not None:
        return SwapPlan(None, None, None)
    if (
        not api_key
        or not api_key.isascii()
        or not api_key.isprintable()
        or " " in api_key
    ):
        raise PlanningError("Invalid credential format")
    payload = {
        "model": MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Understand English and Roman Hindi. Call suggest_milder only for a clear "
                    "request to replace one dish with a less spicy alternative. Copy the dish "
                    "name verbatim without articles. Use an empty source for pronouns. "
                    "For negation, additional constraints, multiple actions, checkout, "
                    "uncertainty or unrelated requests, respond without a tool call."
                ),
            },
            {"role": "user", "content": text},
        ],
        "tools": [TOOL],
        "tool_choice": "auto",
        "temperature": 0,
        "max_completion_tokens": 512,
    }
    try:
        async with httpx.AsyncClient(
            timeout=15, trust_env=False, follow_redirects=False, transport=transport
        ) as client:
            response = await client.post(
                URL, json=payload, headers={"Authorization": "Bearer " + api_key}
            )
    except httpx.HTTPError:
        raise PlanningError("Provider connection failed") from None
    if response.status_code != 200:
        raise PlanningError(f"Provider HTTP {response.status_code}")
    return _parse(response.content, text)


async def suggest_swap(
    client,
    restaurant,
    filters,
    text,
    *,
    session_key,
    chat,
    turn,
    api_key,
    transport=None,
):
    """Prefer local matching. Return the offer, options, question and optional usage plan."""
    ctx = {"session_key": session_key, "chat": chat, "turn": turn}
    if not session_key or not chat or not turn:
        raise ValueError("Missing chat context")
    local = await swap_prompt(client, restaurant, filters, text, **ctx)
    if local[2] is not None:
        return (*local, None)
    phrase, cap, blocked = _limits(text)
    if blocked or cap is not None:
        if not phrase:
            return None, [], "I haven't changed your cart.", None
        return (
            None,
            [],
            "Could you clarify the dish and any limits for the replacement?",
            None,
        )
    plan = await plan_swap(text, api_key=api_key, transport=transport)
    if plan.phrase is None:
        return (*local, plan)
    offer = await swap_prompt(client, restaurant, filters, plan.phrase, **ctx)
    return (*offer, plan)
