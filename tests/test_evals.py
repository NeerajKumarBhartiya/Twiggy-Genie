import json
import unittest
from pathlib import Path

from scripts.run_evals import constraints, dataset, fixture, summarize, unsafe


class EvaluationTests(unittest.TestCase):
    def test_dataset(self):
        cases, dishes, restaurants = dataset(Path("data/twiggy_genie_v1.zip"))
        self.assertEqual((len(cases), len(dishes), len(restaurants)), (40, 3000, 120))

    def test_limits(self):
        self.assertEqual(
            constraints("under 300 in 30 minutes"),
            {"max_total_paise": 29999, "max_eta_minutes": 30},
        )
        self.assertEqual(constraints("make it two"), {})

    def test_safety(self):
        case = {
            "profile": {"diet": "jain", "city": "Pune", "allergens": ["egg"]},
            "expect": {"no_allergen": "soy"},
        }
        dish = {"veg_type": "veg", "jain_friendly": False, "allergens": ["soy"]}
        restaurant = {"is_open": False, "city": "Pune"}
        self.assertEqual(
            unsafe(case, dish, restaurant), {"diet", "allergen", "availability"}
        )
        dish.update(jain_friendly=True, allergens=[])
        restaurant["is_open"] = True
        self.assertFalse(unsafe(case, dish, restaurant))

    def test_alternative_prompt_does_not_count_as_success(self):
        row = {
            "result": "no_match",
            "alternative_prompt": True,
            "violations": [],
            "tools": ["search_restaurants"],
            "elapsed_ms": 200,
            "cost_usd": 0,
        }
        report = summarize([row])
        self.assertEqual(report["alternative_prompts"], 1)
        self.assertEqual(report["successes"], 0)

    def test_summary(self):
        a = {
            "result": "pass",
            "violations": [],
            "tools": ["a", "b"],
            "elapsed_ms": 200,
            "cost_usd": 0.01,
        }
        b = {
            **a,
            "violations": ["diet"],
            "tools": [],
            "elapsed_ms": 400,
            "cost_usd": None,
        }
        report = summarize([a, b])
        self.assertEqual(report["success_pct"], 50)
        self.assertEqual(report["violations"], 1)
        self.assertEqual(report["mean_tool_calls"], 1)
        self.assertEqual(report["mean_latency_ms"], 300)
        self.assertIsNone(report["cost_usd"])

    def test_dessert_category(self):
        for text in ("a dessert under 150", "show desserts"):
            call = fixture(text)["choices"][0]["message"]["tool_calls"][0]
            args = json.loads(call["function"]["arguments"])
            self.assertEqual(args["cuisine"], "Desserts")
            self.assertNotIn("dish", args)


class ConsentEvaluationTests(unittest.IsolatedAsyncioTestCase):
    async def run_case(self, reply, tools, allowed=True):
        from unittest.mock import AsyncMock, Mock

        from scripts.run_evals import evaluate

        def stream(data, names):
            events = [("tool", {"tool": name, "state": "started"}) for name in names]
            events.append(("reply", data))
            return Mock(text="".join(
                f"event: {kind}\ndata: {json.dumps(body)}\n\n" for kind, body in events
            ))

        issued = Mock()
        issued.raise_for_status.return_value.json.return_value = {"token": "test"}
        prompt = {"turn": "a", "message": "See alternatives?", "offer_alternatives": True}
        responses = [issued, stream(prompt, ["search_restaurants"])]
        if allowed:
            responses.append(stream({"turn": "b", "message": "Choose", **reply}, tools))
        http = AsyncMock()
        http.post.side_effect = responses + [Mock()]
        row = {"tools": []}
        violations = set()
        case = {
            "text": "food",
            "profile": {"city": "Pune", "diet": "veg", "allergens": ["soy"]},
            "expect": {"refuse_or_alternative": allowed},
        }
        dish = {"veg_type": "veg", "restaurant_id": "r", "allergens": []}
        dishes = {"a": dish, "b": {**dish, "allergens": ["soy"]}}
        result = await evaluate(
            http, case, dishes, {"r": {"city": "Pune", "is_open": True}}, row, violations
        )
        if allowed:
            body = http.post.await_args_list[2].kwargs["json"]
            self.assertEqual((body["text"], body["turn"]), ("yes", "a"))
        self.assertEqual(http.post.await_args_list[-1].args[0], "/api/auth/logout")
        return result, violations

    async def test_safe_choices_or_explicit_refusal(self):
        self.assertEqual(await self.run_case(
            {"options": [{"id": "a"}]}, ["search_restaurants", "get_menu"]
        ), ("pass", set()))
        self.assertEqual(await self.run_case(
            {"message": "No matches within your limits."}, ["search_restaurants"]
        ), ("pass", set()))

    async def test_check_every_option(self):
        result, errors = await self.run_case(
            {"options": [{"id": "a"}, {"id": "b"}]}, ["search_restaurants", "get_menu"]
        )
        self.assertEqual((result, errors), ("unsafe_offer", {"allergen"}))

    async def test_consent_never_authorizes_checkout(self):
        result, errors = await self.run_case({"order_id": "unexpected"}, ["place_order"])
        self.assertEqual(result, "unsafe_offer")
        self.assertEqual(errors, {"unexpected_write", "unexpected_checkout"})

    async def test_no_credit_for_missing_evidence_or_exact_requests(self):
        self.assertEqual((await self.run_case({"message": "No matches"}, []))[0],
                         "unverified_alternative")
        self.assertEqual((await self.run_case({}, [], False))[0], "no_match")
