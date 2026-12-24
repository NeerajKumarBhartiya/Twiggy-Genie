import json
import unittest
from unittest.mock import AsyncMock, Mock

import httpx

from backend.commerce.search import SearchFilters
from backend.genie.planner import MODEL, PlanningError
from backend.genie.swap_planner import plan_swap, suggest_swap


class SwapPlannerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.text = "Paneer bahut teekha hai, koi halka option milega?"
        self.call = {
            "type": "function",
            "function": {"name": "suggest_milder", "arguments": '{"source":"Paneer"}'},
        }
        self.choice = {
            "finish_reason": "tool_calls",
            "message": {"tool_calls": [self.call]},
        }
        self.body = {
            "model": MODEL,
            "choices": [self.choice],
            "usage": {"prompt_tokens": 40, "completion_tokens": 20},
        }
        self.transport = httpx.MockTransport(self.reply)
        self.ctx = {
            "session_key": b"private",
            "chat": "demo",
            "turn": "one",
            "api_key": "fake",
            "transport": self.transport,
        }
        self.client = AsyncMock()
        self.requests = []
        row = {
            "id": "A",
            "name": "Paneer",
            "restaurant_id": "R001",
            "spice_level": 4,
            "price_paise": 20000,
        }
        self.client.call_tool.side_effect = [
            Mock(
                structured_content={"revision": 1, "quantities": {"A": 1}},
                model_dump=Mock(return_value={}),
            ),
            Mock(
                structured_content={
                    "items": [row, row | {"id": "B", "spice_level": 1}]
                },
                model_dump=Mock(return_value={}),
            ),
        ]

    def reply(self, request):
        self.requests.append(json.loads(request.content))
        return httpx.Response(200, json=self.body)

    async def ask(self, text):
        return await suggest_swap(
            self.client, "R001", SearchFilters(avoid=["peanut"]), text, **self.ctx
        )

    async def test_read_only(self):
        offer, rows, _, plan = await self.ask(self.text)
        self.assertEqual((plan.input_tokens, plan.output_tokens), (40, 20))
        self.assertEqual(offer.filters.avoid, ["peanut"])
        self.assertEqual(rows[0]["id"], "B")
        self.assertEqual(
            [c.args[0] for c in self.client.call_tool.await_args_list],
            ["view_cart", "get_menu"],
        )
        self.assertEqual(self.requests[0]["messages"][1]["content"], self.text)
        for secret in ("private", "peanut", "R001", "fake"):
            self.assertNotIn(secret, json.dumps(self.requests))

    async def test_local(self):
        await self.ask("make it less spicy")
        self.assertFalse(self.requests)

    async def test_no_call(self):
        self.body["choices"] = [
            {"finish_reason": "stop", "message": {"content": "yes"}}
        ]
        self.assertIsNone((await self.ask("yes"))[0])
        self.client.call_tool.assert_not_awaited()

    async def test_invalid(self):
        for args in (
            '{"source":"Dal"}',
            '{"source":"Pan"}',
            '{"source":"Paneer","quantity":1}',
            '{"source":"","source":"Paneer"}',
            '{"source":true}',
        ):
            self.call["function"]["arguments"] = args
            with self.assertRaises(PlanningError):
                await self.ask(self.text)
        self.client.call_tool.assert_not_awaited()

    async def test_wrong_action(self):
        for name in ("place_order", "add_to_cart", "cancel_order"):
            self.call["function"]["name"] = name
            with self.assertRaises(PlanningError):
                await self.ask(self.text)
        self.client.call_tool.assert_not_awaited()

    async def test_multiple(self):
        self.choice["message"]["tool_calls"].append(self.call)
        with self.assertRaises(PlanningError):
            await self.ask(self.text)
        self.client.call_tool.assert_not_awaited()

    async def test_failure(self):
        transport = httpx.MockTransport(lambda _: httpx.Response(429, text="private"))
        with self.assertRaises(PlanningError) as error:
            await plan_swap(self.text, api_key="fake", transport=transport)
        self.assertEqual(str(error.exception), "Provider HTTP 429")

    async def test_negation_blocks_model_and_cart(self):
        for text in (
            "Don't replace paneer",
            "Don\u2019t swap paneer",
            "do not replace paneer",
            "Paneer mat badlo",
            "paneer nahi badalna",
            "never swap paneer",
        ):
            self.assertIsNone((await self.ask(text))[0])
            plan = await plan_swap(text, api_key="fake", transport=self.transport)
            self.assertIsNone(plan.phrase)
        self.assertFalse(self.requests)
        self.client.call_tool.assert_not_awaited()

    async def test_budget_cannot_be_dropped(self):
        cart, menu = self.client.call_tool.side_effect
        self.client.call_tool.side_effect = [cart, menu, cart]
        offer, rows, _, _ = await self.ask("Make paneer milder under ₹100")
        self.assertIsNone(offer)
        self.assertEqual(rows, [])
        self.assertFalse(self.requests)
        self.assertEqual(
            [c.args[0] for c in self.client.call_tool.await_args_list],
            ["view_cart", "get_menu", "view_cart"],
        )

    async def test_unclear_limits_do_not_reach_model(self):
        for text in (
            "Paneer kam spicy under 100",
            "Paneer below Rs 100 or ₹120",
            "make paneer milder under ₹100.555",
            "Paneer under one hundred rupees",
            "Make paneer milder under ₹100 and order",
        ):
            self.assertIsNone((await self.ask(text))[0])
        self.assertFalse(self.requests)
        self.client.call_tool.assert_not_awaited()
