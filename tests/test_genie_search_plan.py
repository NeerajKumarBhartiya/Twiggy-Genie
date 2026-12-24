import unittest

from backend.commerce.models import ALLERGENS
from backend.commerce.search import SearchFilters
from backend.genie.search_plan import checked_search, search_tool


class SearchPlanTests(unittest.TestCase):
    def setUp(self):
        self.name = "search_restaurants"
        self.args = {
            "diet": "veg",
            "avoid": ["peanut"],
            "max_unit_paise": 30000,
            "max_eta_minutes": 30,
        }
        self.required = SearchFilters(**self.args)

    def test_schema(self):
        props = search_tool()["function"]["parameters"]["properties"]
        self.assertEqual(set(props["avoid"]["items"]["enum"]), set(ALLERGENS))

    def test_valid(self):
        self.assertEqual(checked_search(self.name, self.args, self.required), self.args)

    def test_omissions(self):
        for key in self.args:
            with self.subTest(key=key), self.assertRaises(ValueError):
                other = self.args.copy()
                del other[key]
                checked_search(self.name, other, self.required)

    def test_invalid_changes(self):
        for change in (
            {"avoid": []},
            {"avoid": ["peanuts"]},
            {"avoid": ["peanut", "peanut"]},
            {"avoid": ["soy"]},
            {"diet": "nonveg"},
            {"max_unit_paise": 30001},
            {"max_eta_minutes": 31},
            {"max_eta_minutes": True},
            {"user_id": "other"},
            {"max_total_paise": 30000},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                checked_search(self.name, self.args | change, self.required)

    def test_wrong_tool(self):
        with self.assertRaises(ValueError):
            checked_search("place_order", self.args, self.required)
