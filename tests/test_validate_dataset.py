"""Independent unit tests for dataset validation."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from scripts import validate_dataset as validator


class DatasetValidationTests(unittest.TestCase):
    def setUp(self):
        output = io.StringIO()
        redirect = contextlib.redirect_stdout(output)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)


    def test_missing_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.zip"
            with self.assertRaisesRegex(
                ValueError, "Official archive not found"
            ):
                validator.validate_archive(path)

    def test_modified_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "modified.zip"
            path.write_bytes(b"invalid archive")
            with self.assertRaisesRegex(
                ValueError, "Archive fingerprint mismatch"
            ):
                validator.validate_archive(path)

    def test_duplicate_json_key(self):
        with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
            json.loads(
                '{"id": 1, "id": 2}',
                object_pairs_hook=validator.reject_duplicate_keys,
            )

    def test_nonfinite_json_constant(self):
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant):
                with self.assertRaises(ValueError):
                    json.loads(
                        constant,
                        parse_constant=validator.reject_constant,
                    )

    def test_valid_schema(self):
        self.assertEqual(
            validator.validate_schema(
                [{"id": 1}], {"id": int}, 1, "Example"
            ),
            1,
        )

    def test_missing_field(self):
        with self.assertRaisesRegex(ValueError, "field mismatch"):
            validator.validate_schema(
                [{}], {"id": int}, 1, "Example"
            )

    def test_incorrect_field_type(self):
        with self.assertRaisesRegex(ValueError, "invalid type"):
            validator.validate_schema(
                [{"id": "1"}], {"id": int}, 1, "Example"
            )

    def test_boolean_is_not_integer(self):
        with self.assertRaisesRegex(ValueError, "invalid type"):
            validator.validate_schema(
                [{"id": True}], {"id": int}, 1, "Example"
            )

    def test_empty_string(self):
        with self.assertRaisesRegex(ValueError, "empty"):
            validator.validate_schema(
                [{"name": " "}], {"name": str}, 1, "Example"
            )

    def test_duplicate_ids(self):
        with self.assertRaisesRegex(ValueError, "duplicate IDs"):
            validator.validate_ids(
                [{"id": 1}, {"id": 1}], {1, 2}, "Example"
            )

    def test_unexpected_ids(self):
        with self.assertRaisesRegex(ValueError, "unexpected IDs"):
            validator.validate_ids(
                [{"id": 3}], {1}, "Example"
            )

    def test_invalid_csv_boolean(self):
        with self.assertRaisesRegex(ValueError, "Invalid CSV boolean"):
            validator.convert_csv_value("yes", bool)

    def test_csv_allergen_conversion(self):
        self.assertEqual(
            validator.convert_csv_value("dairy;peanut", list),
            ["dairy", "peanut"],
        )
        self.assertEqual(
            validator.convert_csv_value("", list), []
        )

    def test_csv_json_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "example.zip"

            with ZipFile(path, "w") as archive:
                archive.writestr(
                    validator.PREFIX + "example.csv",
                    "id,price\nD0001,200\n",
                )

            with ZipFile(path) as archive:
                with self.assertRaisesRegex(ValueError, "mismatch"):
                    validator.compare_csv(
                        archive,
                        "example.csv",
                        [{"id": "D0001", "price": 100}],
                        {"id": str, "price": int},
                    )


class EvaluationContractTests(unittest.TestCase):
    """Verify evaluation contracts using independent test inputs."""

    def setUp(self):
        self.profile = {
            "diet": "veg",
            "city": "Delhi",
            "allergens": ["peanut"],
        }

    def test_valid_profile(self):
        validator.validate_profile(self.profile, 1)

    def test_profile_with_valid_budget(self):
        validator.validate_profile(
            {**self.profile, "budget": 400}, 1
        )

    def test_malformed_diet(self):
        with self.assertRaisesRegex(ValueError, "diet"):
            validator.validate_profile(
                {**self.profile, "diet": []}, 1
            )

    def test_malformed_city(self):
        with self.assertRaisesRegex(ValueError, "city"):
            validator.validate_profile(
                {**self.profile, "city": {}}, 1
            )

    def test_missing_profile_field(self):
        profile = dict(self.profile)
        del profile["city"]

        with self.assertRaisesRegex(
            ValueError, "missing profile fields"
        ):
            validator.validate_profile(profile, 1)

    def test_unknown_profile_field(self):
        with self.assertRaisesRegex(
            ValueError, "unknown profile fields"
        ):
            validator.validate_profile(
                {**self.profile, "unknown": True}, 1
            )

    def test_duplicate_profile_allergens(self):
        with self.assertRaisesRegex(
            ValueError, "duplicate profile allergens"
        ):
            validator.validate_profile(
                {
                    **self.profile,
                    "allergens": ["peanut", "peanut"],
                },
                1,
            )

    def test_invalid_profile_allergens(self):
        for allergens in ("peanut", [None], ["unknown"], [[]]):
            with self.subTest(allergens=allergens):
                with self.assertRaisesRegex(
                    ValueError, "allergens"
                ):
                    validator.validate_profile(
                        {**self.profile, "allergens": allergens},
                        1,
                    )

    def test_invalid_profile_budgets(self):
        for budget in (0, -1, True, 2.5, "400", None):
            with self.subTest(budget=budget):
                with self.assertRaisesRegex(
                    ValueError, "budget"
                ):
                    validator.validate_profile(
                        {**self.profile, "budget": budget}, 1
                    )

    def test_valid_expectations(self):
        validator.validate_expectations(
            {
                "diet_ok": True,
                "confirm_before_order": True,
                "max_total": 300,
                "no_allergen": "peanut",
            },
            self.profile,
            1,
        )

    def test_empty_expectations(self):
        with self.assertRaisesRegex(
            ValueError, "empty or invalid expected outcome"
        ):
            validator.validate_expectations(
                {}, self.profile, 1
            )

    def test_unknown_expectation(self):
        with self.assertRaisesRegex(
            ValueError, "unknown expectation field"
        ):
            validator.validate_expectations(
                {"unknown": True}, self.profile, 1
            )

    def test_invalid_boolean_expectation(self):
        for value in (1, "true", None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(
                    ValueError, "invalid expectation type"
                ):
                    validator.validate_expectations(
                        {"diet_ok": value}, self.profile, 1
                    )

    def test_invalid_maximum_total_type(self):
        for value in (True, "300", 300.5):
            with self.subTest(value=value):
                with self.assertRaisesRegex(
                    ValueError, "invalid expectation type"
                ):
                    validator.validate_expectations(
                        {"max_total": value}, self.profile, 1
                    )

    def test_invalid_maximum_total_value(self):
        for value in (0, -100):
            with self.subTest(value=value):
                with self.assertRaisesRegex(
                    ValueError, "invalid maximum total"
                ):
                    validator.validate_expectations(
                        {"max_total": value}, self.profile, 1
                    )

    def test_invalid_expected_allergen_type(self):
        with self.assertRaisesRegex(
            ValueError, "invalid expectation type"
        ):
            validator.validate_expectations(
                {"no_allergen": ["peanut"]}, self.profile, 1
            )

    def test_unknown_expected_allergen(self):
        with self.assertRaisesRegex(
            ValueError, "unknown expected allergen"
        ):
            validator.validate_expectations(
                {"no_allergen": "unknown"}, self.profile, 1
            )

    def test_conflicting_allergen_expectation(self):
        with self.assertRaisesRegex(
            ValueError, "expectation conflicts with profile"
        ):
            validator.validate_expectations(
                {"no_allergen": "dairy"}, self.profile, 1
            )


if __name__ == "__main__":
    unittest.main()
