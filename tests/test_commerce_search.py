import sqlite3
import unittest
from pathlib import Path

from pydantic import ValidationError

from backend.catalogue.store import search, seed
from backend.commerce.models import CITIES, UserProfile
from backend.commerce.search import (
    Coordinates,
    SearchFilters,
    distance_km,
    search_dishes,
)


class CommerceSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(":memory:")
        cls.addClassCleanup(cls.db.close)
        schema = Path("backend/catalogue/001_catalogue.sql").read_text(encoding="utf8")
        seed(cls.db, schema, Path("data/twiggy_genie_v1.zip").read_bytes())

    def setUp(self):
        self.profile = UserProfile(
            city="Bengaluru",
            diet="veg",
            allergens=[],
            address="Test",
            latitude=13.04221,
            longitude=77.61355,
        )

    def find(self, **kwargs):
        return search_dishes(self.db, self.profile, SearchFilters(**kwargs))

    def test_all_cities_and_diets(self):
        for city in CITIES:
            for diet in ("veg", "jain", "eggetarian", "nonveg"):
                with self.subTest(city=city, diet=diet):
                    self.profile.city = city
                    self.profile.diet = diet
                    expected = search(self.db, city, diet, ["egg", "peanut"])
                    actual = self.find(avoid=["egg", "peanut"])
                    self.assertEqual(
                        sorted(d["id"] for d in actual), sorted(r[0] for r in expected)
                    )

    def test_distance(self):
        a = Coordinates(latitude=0, longitude=0)
        b = Coordinates(latitude=0, longitude=1)
        self.assertAlmostEqual(distance_km(a, b), 111.195, places=3)
        self.assertEqual(distance_km(a, a), 0)
        self.assertAlmostEqual(distance_km(a, b), distance_km(b, a))

    def test_exact_boundaries(self):
        filters = {
            "cuisine": "south indian",
            "dish": "MYSORE masala dosa",
            "min_spice": 4,
        }
        item = next(d for d in self.find(**filters) if d["id"] == "D0001")
        self.assertEqual(item["eta_minutes"], 10)
        self.assertEqual(item["restaurant_id"], "R001")
        self.assertIn(
            item, self.find(max_eta_minutes=10, max_unit_paise=34300, min_rating=4.7)
        )
        for change in (
            {"max_eta_minutes": 9},
            {"max_unit_paise": 34299},
            {"min_rating": 4.8},
            {"min_spice": 5},
        ):
            self.assertNotIn(item, self.find(**change))

    def test_travel_rounding(self):
        self.profile.latitude += 0.01
        item = next(d for d in self.find() if d["id"] == "D0001")
        self.assertEqual((item["travel_minutes"], item["eta_minutes"]), (4, 14))

    def test_profile_constraints(self):
        self.profile.diet = "jain"
        self.profile.allergens = ["gluten", "tree_nut"]
        self.assertEqual(len(self.find(max_unit_paise=35000)), 99)
        rows = self.find(diet="nonveg", avoid=["peanut"], max_unit_paise=35000)
        self.assertEqual(len(rows), 71)
        for row in rows:
            self.assertTrue(row["jain_friendly"])
            self.assertEqual(row["veg_type"], "veg")
            self.assertFalse(set(row["allergens"]) & {"gluten", "tree_nut", "peanut"})
            self.assertNotIn("description", row)

    def test_invalid_filters(self):
        for change in (
            {"max_eta_minutes": -1},
            {"min_rating": 5.1},
            {"min_spice": True},
            {"max_unit_paise": -1},
            {"avoid": ["unknown"]},
            {"user_id": "x"},
            {"dish": "   "},
            {"cuisine": "   "},
            {"dish": "\t\n"},
            {"cuisine": "\t\n"},
        ):
            with self.assertRaises(ValidationError):
                SearchFilters(**change)

    def test_repeatable_and_empty(self):
        self.assertEqual(self.find(), self.find())
        self.assertEqual(self.find(max_unit_paise=0), [])
        self.assertEqual(self.find(dish="No such dish"), [])
