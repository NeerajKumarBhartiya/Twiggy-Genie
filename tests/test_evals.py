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
