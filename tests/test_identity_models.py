import hashlib
import json
import unittest
import zipfile
from pathlib import Path

from pydantic import ValidationError

from backend.commerce.models import ALLERGENS, CITIES, EvalProfile, UserProfile


class ProfileContracts(unittest.TestCase):
    def setUp(self):
        self.data = {"city": "Bengaluru", "diet": "veg", "allergens": [], "budget": 500}

    def test_evaluator_contract(self):
        value = EvalProfile.model_validate(self.data)
        self.assertEqual(value.budget_paise, 50000)
        self.assertEqual(value.model_dump(), self.data)

    def test_official_intent_profiles(self):
        archive = Path("data/twiggy_genie_v1.zip")
        self.assertEqual(
            hashlib.sha256(archive.read_bytes()).hexdigest(),
            "c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f",
        )
        with zipfile.ZipFile(archive) as z:
            intents = json.loads(z.read("twiggy_genie_v1/intents.json"))
        self.assertEqual(len(intents), 40)
        for intent in intents:
            with self.subTest(intent=intent["id"]):
                EvalProfile.model_validate(intent["profile"])

    def test_default_budget(self):
        value = EvalProfile.model_validate(
            {k: v for k, v in self.data.items() if k != "budget"}
        )
        self.assertEqual(value.budget_paise, 50000)

    def test_six_cities_and_four_diets(self):
        for city in CITIES:
            for diet in ("veg", "jain", "eggetarian", "nonveg"):
                with self.subTest(city=city, diet=diet):
                    value = EvalProfile.model_validate(
                        dict(self.data, city=city.lower(), diet=diet)
                    )
                    self.assertEqual(value.city, city)
                    self.assertEqual(value.diet, diet)

    def test_all_allergens(self):
        value = EvalProfile.model_validate(
            dict(self.data, allergens=list(reversed(ALLERGENS)))
        )
        self.assertEqual(value.allergens, sorted(ALLERGENS))

    def test_reject_bad_values(self):
        for change in (
            {"city": "Patna"},
            {"city": ""},
            {"city": 12},
            {"diet": "anything"},
            {"allergens": ["peanut", "peanut"]},
            {"allergens": ["unknown"]},
            {"allergens": "peanut"},
            {"budget": 0},
            {"budget": -1},
            {"budget": True},
            {"budget": "500"},
            {"budget": 499.5},
            {"budget": 1_000_001},
            {"user_id": "someone else"},
            {"is_evaluation": True},
            {"address": "x"},
        ):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                EvalProfile.model_validate(dict(self.data, **change))

    def test_address_and_coordinates(self):
        base = dict(
            self.data, address="  नमस्ते, परीक्षण पता  ", latitude=12.97, longitude=77.59
        )
        profile = UserProfile.model_validate(base)
        self.assertEqual(profile.address, "नमस्ते, परीक्षण पता")
        for change in (
            {"address": " "},
            {"address": "x\n y"},
            {"address": "a" * 501},
            {"latitude": 91},
            {"latitude": float("nan")},
            {"longitude": 181},
            {"longitude": float("inf")},
            {"latitude": "12.97"},
            {"latitude": True},
            {"location_is_simulated": True},
        ):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                UserProfile.model_validate(dict(base, **change))
        with self.assertRaises(ValidationError):
            UserProfile.model_validate(self.data)


if __name__ == "__main__":
    unittest.main()
