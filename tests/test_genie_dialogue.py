"""Exercise the web planner with synthetic provider responses and no network."""
import json
import unittest
from unittest.mock import AsyncMock, Mock

import httpx

from backend.commerce.preview import CheckoutLimits
from backend.commerce.search import SearchFilters
from backend.genie.planner import MODEL, Dialogue, PlanningError, parse_question
from backend.genie.shopping import Shopping


def call(name, **args):
    return {"type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def packet(*calls):
    return {"model": MODEL, "choices": [{"finish_reason": "tool_calls",
            "message": {"tool_calls": list(calls)}}]}


class DialogueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.requests = []
        self.dialogue = Dialogue(language="mix")
        self.client = AsyncMock()
        self.flow = Shopping(self.client, session_key=b"test", chat="private")

    async def ask(self, text, filters, *calls):
        def provider(req):
            self.requests.append(json.loads(req.content))
            return httpx.Response(200, json=packet(*calls))

        return await self.flow.find(
            text, filters, api_key="offline", transport=httpx.MockTransport(provider),
            dialogue=self.dialogue,
        )

    async def test_allergy_list_survives_clarification_and_planner_omission(self):
        first = await self.ask("मुझे मूंगफली और दूध से एलर्जी है", SearchFilters(),
                               call("ask_preference", topic="taste", question="How spicy?"))
        self.assertTrue(first.needs_search)
        self.client.call_tool.assert_not_awaited()
        page = {"items": [], "total": 0, "offset": 0, "limit": 100}
        self.client.call_tool.return_value = Mock(structured_content=page,
                                                  model_dump=Mock(return_value={}))
        await self.ask("something spicy", SearchFilters(max_unit_paise=29999),
                       call("search_restaurants", min_spice=3, max_unit_paise=29999, avoid=["soy"]))
        self.client.call_tool.assert_awaited_once_with(
            "search_restaurants", {"avoid": ["dairy", "peanut", "soy"], "min_spice": 3,
                                   "limit": 100, "max_unit_paise": 29999}
        )

    async def test_mood_then_budget_then_catalogue(self):
        question = "Aaj kuch halka try karein?"
        first = await self.ask("Mood kharab hai, bina moongfali", SearchFilters(),
                               call("ask_preference", topic="taste", question=question.strip()))
        self.assertEqual(first.message, question.strip())
        self.assertTrue(first.needs_search)
        second = await self.ask("Budget bhi kam hai", SearchFilters(),
                                call("ask_preference", topic="budget", question="Kitna budget hai?"))
        self.assertTrue(second.needs_search)
        self.client.call_tool.assert_not_awaited()
        text, filters, limits = self.dialogue.prepare(
            "₹200", SearchFilters(), CheckoutLimits(), CheckoutLimits()
        )
        self.assertEqual(limits.max_total_paise, 20000)
        page = {"items": [], "total": 0, "offset": 0, "limit": 100}
        self.client.call_tool.return_value = Mock(structured_content=page,
                                                 model_dump=Mock(return_value={}))
        last = await self.ask(text, filters, call("search_restaurants", max_unit_paise=20000))
        self.assertFalse(last.options)
        self.assertIsNone(last.quote)
        self.client.call_tool.assert_awaited_once_with(
            "search_restaurants", {"limit": 100, "avoid": ["peanut"], "max_unit_paise": 20000}
        )
        self.assertEqual(len(self.requests), 3)
        messages = self.requests[-1]["messages"]
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant",
                                                        "user", "assistant", "user"])
        self.assertNotIn("private", str(messages))
        self.assertIn("Roman Hinglish", messages[0]["content"])

    async def test_mixed_or_mutating_calls_cannot_execute(self):
        with self.assertLogs("backend.genie.shopping", level="WARNING"):
            reply = await self.ask("Help", SearchFilters(),
                                   call("ask_preference", topic="meal", question="What sounds good?"),
                                   call("place_order", confirmed=True))
        self.assertTrue(reply.needs_search)
        self.assertFalse(self.dialogue.history)
        self.client.call_tool.assert_not_awaited()

    def test_invalid_questions(self):
        for q in ("What is your password?", "Can I confirm?", "Try ₹120?", "A? B?",
                  "https://example.org?", "Should I ask for your OTP?", "No question"):
            with self.subTest(q=q), self.assertRaises(PlanningError):
                parse_question(json.dumps(packet(call("ask_preference", topic="meal",
                                                       question=q))).encode())

    def test_history_is_bounded_and_limits_do_not_increase(self):
        for i in range(5):
            self.dialogue.remember(str(i), "Budget?", "budget",
                                   SearchFilters(max_unit_paise=15000, max_eta_minutes=25))
        self.assertEqual(len(self.dialogue.history), 3)
        self.assertFalse(Dialogue().history)
        _, filters, limits = self.dialogue.prepare(
            "300", SearchFilters(max_eta_minutes=45), CheckoutLimits(max_total_paise=40000),
            CheckoutLimits(max_total_paise=14999, max_eta_minutes=25)
        )
        self.assertEqual(filters.max_unit_paise, 15000)
        self.assertEqual(filters.max_eta_minutes, 25)
        self.assertEqual(limits.max_total_paise, 14999)
        self.assertEqual(limits.max_eta_minutes, 25)

    async def test_paneer_preference_does_not_ban_all_dairy(self):
        from backend.genie.selection import MenuFilters, _menu

        filters = MenuFilters()
        filters._skip_paneer = True
        page = {"items": [{"restaurant_id": "R001", "name": name}
                          for name in ("Paneer Tikka", "पनीर मसाला", "Lassi")]}
        self.client.call_tool.return_value = Mock(structured_content=page,
                                                 model_dump=Mock(return_value={}))
        rows = await _menu(self.client, "R001", filters.model_copy(deep=True))
        self.assertEqual([r["name"] for r in rows], ["Lassi"])
        self.client.call_tool.assert_awaited_once_with(
            "get_menu", {"restaurant_id": "R001", "limit": 100}
        )

    async def test_failed_openers_preserve_budget_question_and_paneer_preference(self):
        mood = await self.ask("Mood kharab hai, kuch suggest karo.", SearchFilters())
        budget = await self.ask("Budget bhi kam hai.", SearchFilters())
        self.assertIn("chatpata", mood.message)
        self.assertIn("rupaye", budget.message)
        paneer = await self.ask("Paneer nahi chahiye.", SearchFilters())
        self.assertIn("rupaye", paneer.message)
        self.assertTrue(self.dialogue.skip_paneer)
        self.assertFalse(self.requests)
        self.client.call_tool.assert_not_awaited()
        _, filters, limits = self.dialogue.prepare(
            "200", SearchFilters(), CheckoutLimits(), CheckoutLimits()
        )
        self.assertEqual(filters.max_unit_paise, 20000)
        self.assertEqual(limits.max_total_paise, 20000)

    async def test_specific_meal_is_never_replaced_by_fallback_search(self):
        self.dialogue.language = "hi"
        with self.assertLogs("backend.genie.shopping", level="WARNING"):
            result = await self.ask("मसाला डोसा बिना मूंगफली", SearchFilters())
        self.assertIn("खोज पूरी नहीं हुई", result.message)
        self.assertIn("peanut", self.dialogue.exclusions)
        self.client.call_tool.assert_not_awaited()

    async def test_unsafe_question_replaced_without_retry(self):
        reply = await self.ask("Kuch naya dikhao", SearchFilters(),
                               call("ask_preference", topic="taste", question="What is your password?"))
        self.assertIn("Kuch halka", reply.message)
        self.assertNotIn("password", str(self.dialogue.history))
        self.assertEqual(len(self.requests), 1)
        self.client.call_tool.assert_not_awaited()

    async def test_repeated_question_changes_topic(self):
        question = call("ask_preference", topic="taste", question="Kuch halka chahiye?")
        first = await self.ask("Suggest food", SearchFilters(), question)
        second = await self.ask("Pata nahi", SearchFilters(), question)
        self.assertNotEqual(first.message, second.message)
        self.assertEqual(self.dialogue.topic, "meal")
        self.client.call_tool.assert_not_awaited()

    async def test_failed_plan_preserves_price_limits(self):
        with self.assertLogs("backend.genie.shopping", level="WARNING"):
            # Use a compound request that still requires the remote planner.
            await self.ask("Dosa with extra chutney", SearchFilters(max_unit_paise=20000))
        _, filters, limits = self.dialogue.prepare(
            "dosa", SearchFilters(), CheckoutLimits(max_total_paise=30000),
            CheckoutLimits(max_total_paise=19999)
        )
        self.assertEqual(filters.max_unit_paise, 20000)
        self.assertEqual(limits.max_total_paise, 19999)
        self.client.call_tool.assert_not_awaited()

    async def test_budget_paneer_then_english_spice(self):
        previous = CheckoutLimits()
        async def send(text, current=None, caps=None):
            nonlocal previous
            text, filters, previous = self.dialogue.prepare(
                text, current or SearchFilters(), caps or CheckoutLimits(), previous
            )
            return await self.ask(text, filters)

        await send("Aaj mood kharab hai, kuch suggest karo.")
        await send("Budget bhi kam hai.")
        answer = await send("200 rupaye tak.", SearchFilters(max_unit_paise=20000),
                            CheckoutLimits(max_total_paise=19999))
        self.assertIn("Teekha", answer.message)
        self.assertNotIn("Kitne", (await send("Paneer nahi chahiye.")).message)
        self.assertTrue(self.dialogue.skip_paneer)
        self.dialogue.language = "en"
        page = {"items": [], "total": 0, "offset": 0, "limit": 100}
        self.client.call_tool.return_value = Mock(structured_content=page,
                                                 model_dump=Mock(return_value={}))
        await send("Something spicy please.")
        self.assertEqual(previous.max_total_paise, 19999)
        self.assertFalse(self.requests)
        self.client.call_tool.assert_awaited_once_with(
            "search_restaurants", {"max_unit_paise": 20000, "min_spice": 3, "limit": 100}
        )

    def test_budget_suffixes_only_match_standalone_amounts(self):
        self.dialogue.topic = "budget"
        for text in ("200 rupaye tak.", "₹200 तक", "200 रुपये तक।", "200 ke andar"):
            _, filters, _ = self.dialogue.prepare(
                text, SearchFilters(), CheckoutLimits(), CheckoutLimits()
            )
            self.assertEqual(filters.max_unit_paise, 20000)
        text = "200 rupaye tak without peanuts"
        self.assertEqual(self.dialogue.prepare(
            text, SearchFilters(), CheckoutLimits(), CheckoutLimits()
        )[0], text)

    async def test_spice_followup_does_not_discard_unresolved_dish(self):
        await self.ask("Dosa without peanuts", SearchFilters(),
                       call("ask_preference", topic="taste", question="How spicy?"))
        with self.assertLogs("backend.genie.shopping", level="WARNING") as logs:
            await self.ask("Something spicy please.", SearchFilters())
        self.assertEqual(len(self.requests), 2)
        self.assertIn("peanut", self.dialogue.exclusions)
        self.assertIn("question_validation", str(logs.output))
        self.assertNotIn("Dosa", str(logs.output))
        self.client.call_tool.assert_not_awaited()

    async def test_hinglish_dessert_keeps_price_and_exclusions(self):
        page = {"items": [], "total": 0, "offset": 0, "limit": 100}
        self.client.call_tool.return_value = Mock(structured_content=page,
                                                 model_dump=Mock(return_value={}))
        for text in ("Mai Meetha", "Meetha Dish", "Kuchh meetha"):
            await self.ask(text, SearchFilters(max_unit_paise=18000, avoid=["peanut"]))
            self.client.call_tool.assert_awaited_with(
                "search_restaurants", {"cuisine": "Desserts", "max_unit_paise": 18000,
                                       "avoid": ["peanut"], "limit": 100}
            )
        self.assertFalse(self.requests)
