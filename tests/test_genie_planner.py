import json
import unittest

import httpx

from backend.commerce.search import SearchFilters
from backend.genie.planner import MODEL, URL, PlanningError, plan_search


class PlannerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.required = SearchFilters(avoid=["peanut"], max_eta_minutes=30)
        self.function = {
            "name": "search_restaurants",
            "arguments": self.required.model_dump_json(exclude_unset=True),
        }
        self.calls = [{"type": "function", "function": self.function}]
        self.body = {
            "model": MODEL,
            "choices": [
                {"finish_reason": "tool_calls", "message": {"tool_calls": self.calls}}
            ],
            "usage": {"prompt_tokens": 50, "completion_tokens": 12},
        }
        self.status = 200
        self.requests = []

    def respond(self, request):
        self.requests.append(request)
        return httpx.Response(self.status, json=self.body)

    async def propose(self, text="No peanuts, within 30 minutes"):
        return await plan_search(
            text,
            self.required,
            api_key="synthetic",
            transport=httpx.MockTransport(self.respond),
        )

    async def test_request_and_usage(self):
        result = await self.propose()
        (request,) = self.requests
        self.assertEqual(str(request.url), URL)
        self.assertEqual(request.headers["Authorization"], "Bearer synthetic")
        self.assertNotIn(b"synthetic", request.content)
        (tool,) = json.loads(request.content)["tools"]
        self.assertEqual(tool["function"]["name"], "search_restaurants")
        self.assertEqual(result.arguments["avoid"], ["peanut"])
        self.assertEqual((result.input_tokens, result.output_tokens), (50, 12))

    async def test_missing_allergen(self):
        self.function["arguments"] = '{"max_eta_minutes":30}'
        with self.assertRaises(PlanningError):
            await self.propose()

    async def test_checkout_rejected(self):
        self.function["name"] = "place_order"
        with self.assertRaises(PlanningError):
            await self.propose()

    async def test_multiple_calls(self):
        self.calls.append(self.calls[0])
        with self.assertRaises(PlanningError):
            await self.propose()

    async def test_duplicate_key(self):
        self.function["arguments"] = (
            '{"avoid":[],"avoid":["peanut"],"max_eta_minutes":30}'
        )
        with self.assertRaises(PlanningError):
            await self.propose()

    async def test_no_call(self):
        self.body["choices"][0]["finish_reason"] = "stop"
        with self.assertRaises(PlanningError):
            await self.propose()

    async def test_no_retry_or_body_leak(self):
        for status in (302, 401, 429, 503):
            self.status = status
            self.body = {"error": "private"}
            with self.assertRaises(PlanningError) as error:
                await self.propose()
            self.assertEqual(str(error.exception), f"Provider HTTP {status}")
        self.assertEqual(len(self.requests), 4)

    async def test_blank(self):
        with self.assertRaises(PlanningError):
            await self.propose("  ")
        self.assertFalse(self.requests)

    async def test_nullable_provider_minimums(self):
        self.required = SearchFilters()
        self.function["arguments"] = json.dumps(
            {"dish": "chicken biryani", "min_rating": None, "min_spice": None}
        )
        result = await self.propose("chicken biryani for two")
        self.assertEqual(result.arguments, {"dish": "chicken biryani"})
        props = json.loads(self.requests[0].content)["tools"][0]["function"][
            "parameters"
        ]["properties"]
        for key in ("min_rating", "min_spice"):
            self.assertIn({"type": "null"}, props[key]["anyOf"])

    async def test_null_cannot_remove_required_minimums(self):
        for key in ("min_rating", "min_spice"):
            self.required = SearchFilters(**{key: 3})
            self.function["arguments"] = json.dumps({key: None})
            with self.assertRaises(PlanningError):
                await self.propose()

    async def test_invalid_values_still_rejected(self):
        self.required = SearchFilters()
        for args in (
            {"min_spice": False},
            {"min_rating": 6},
            {"avoid": None},
            {"unknown": None},
        ):
            self.function["arguments"] = json.dumps(args)
            with self.assertRaises(PlanningError):
                await self.propose()
