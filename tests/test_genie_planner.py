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

    async def test_plan_cache_context_and_expiry(self):
        from unittest.mock import patch
        from backend.genie import planner
        cache = planner._PlanCache()

        async def run(text="Find food!", user="a", **kwargs):
            return await plan_search(text, self.required, api_key="synthetic",
                                     dialogue=planner.Dialogue(**kwargs), cache_scope=user,
                                     transport=httpx.MockTransport(self.respond))

        with patch.object(planner, "_plans", cache), patch.object(planner, "monotonic", return_value=10) as clock:
            original = await run()
            original.arguments["avoid"].clear()
            hit = await run("  FIND   food? ")
            self.assertEqual(hit.arguments["avoid"], ["peanut"])
            self.assertEqual(hit.input_tokens, 0)
            self.assertEqual(len(self.requests), 1)
            await run(user="b")
            await run(language="hi")
            await run(exclusions={"soy"})
            await run(history=(("tea", "Which kind?"),))
            await run("Find food under 23.50")
            await run("Find food under 2350")
            self.assertEqual(len(self.requests), 7)
            clock.return_value = 910
            await run()
            self.assertEqual(len(self.requests), 8)
            self.assertEqual(cache.metrics["saved_calls"], 1)

    async def test_reuse_plan_but_refresh_mcp_results(self):
        from unittest.mock import AsyncMock, Mock, patch
        from backend.genie import planner, mcp_search
        client = AsyncMock()
        client.call_tool.side_effect = [
            Mock(structured_content={"items": rows, "total": len(rows), "offset": 0, "limit": 100},
                 model_dump=Mock(return_value={})) for rows in ([{"restaurant_id": "R001"}], [])
        ]
        with patch.object(planner, "_plans", planner._PlanCache()):
            for n in (1, 0):
                _, page = await mcp_search.search(client, "Find food", self.required,
                                                  api_key="synthetic", cache_scope=("session",),
                                                  transport=httpx.MockTransport(self.respond))
                self.assertEqual(page["total"], n)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(client.call_tool.await_count, 2)

    async def test_concurrent_plan_and_failure_recovery(self):
        import asyncio
        from backend.genie import planner
        cache = planner._PlanCache()

        async def make():
            await asyncio.sleep(0)
            return await self.propose()

        self.status = 429
        with self.assertRaises(PlanningError):
            await cache.resolve("one", make)
        self.assertFalse(cache.pending or cache.entries)
        self.status = 200
        results = await asyncio.gather(*(cache.resolve("one", make) for _ in range(5)))
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(cache.metrics["joined"], 4)
        self.assertEqual(len({id(r.arguments) for r in results}), 5)

    async def test_cache_log_is_aggregate_only(self):
        from backend.genie.planner import _PlanCache
        cache = _PlanCache()
        with self.assertLogs("backend.genie.planner", level="INFO") as logs:
            await cache.resolve("private-session", self.propose)
            await cache.resolve("private-session", self.propose)
        self.assertIn("requests=2 hits=1 joined=0 misses=1 saved_calls=1", logs.output[-1])
        self.assertNotIn("private-session", str(logs.output))
        self.assertNotIn("peanut", str(logs.output))
