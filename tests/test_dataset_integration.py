"""Integration tests against the official dataset archive."""

import contextlib
import io
import unittest
from zipfile import ZipFile

from scripts import validate_dataset as validator


class OfficialArchiveTests(unittest.TestCase):
    """Verify the complete official archive contract."""

    def setUp(self):
        output = io.StringIO()
        redirect = contextlib.redirect_stdout(output)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)


    def test_official_archive(self):
        self.assertEqual(
            validator.validate_archive(validator.ARCHIVE), 19
        )


    def test_repeated_validation_is_independent(self):
        first = validator.validate_archive(validator.ARCHIVE)
        second = validator.validate_archive(validator.ARCHIVE)
        self.assertEqual(first, 19)
        self.assertEqual(second, 19)


class CatalogueConstraintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ZipFile(validator.ARCHIVE) as archive:
            cls.restaurants = validator.load_json(
                archive, "restaurants.json"
            )
            cls.dishes = validator.load_json(
                archive, "dishes.json"
            )
            cls.intents = validator.load_json(
                archive, "intents.json"
            )

        cls.restaurant_ids = {
            restaurant["id"] for restaurant in cls.restaurants
        }

    def assert_invalid_dish(self, changes, message):
        dishes = [dict(dish) for dish in self.dishes]
        dishes[0].update(changes)

        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, message):
                validator.validate_dishes(
                    dishes, self.restaurant_ids
                )

    def test_invalid_restaurant_reference(self):
        self.assert_invalid_dish(
            {"restaurant_id": "R999"},
            "Invalid or missing restaurant references",
        )

    def test_invalid_dietary_category(self):
        self.assert_invalid_dish(
            {"veg_type": "unknown"},
            "invalid dietary category",
        )

    def test_inconsistent_jain_classification(self):
        self.assert_invalid_dish(
            {"veg_type": "nonveg", "jain_friendly": True},
            "inconsistent Jain classification",
        )

    def test_unknown_allergen(self):
        self.assert_invalid_dish(
            {"allergens": ["unknown"]},
            "unknown allergen",
        )

    def test_duplicate_allergen(self):
        self.assert_invalid_dish(
            {"allergens": ["peanut", "peanut"]},
            "duplicate allergens",
        )

    def test_invalid_price(self):
        self.assert_invalid_dish(
            {"price": 0}, "invalid price"
        )

    def test_invalid_rating(self):
        self.assert_invalid_dish(
            {"rating": 6.0}, "invalid rating"
        )

    def test_invalid_spice_level(self):
        self.assert_invalid_dish(
            {"spice_level": 6}, "invalid spice level"
        )

    def test_invalid_preparation_time(self):
        self.assert_invalid_dish(
            {"prep_minutes": 0}, "invalid preparation time"
        )

    def test_invalid_evaluation_profile(self):
        intents = [dict(intent) for intent in self.intents]
        intents[0]["profile"] = {
            **intents[0]["profile"],
            "diet": "unknown",
        }

        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, "diet"):
                validator.validate_intents(intents)



if __name__ == "__main__":
    unittest.main()
