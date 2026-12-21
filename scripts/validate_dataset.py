"""Validate the official Twiggy Genie source dataset."""

import argparse
import csv
import hashlib
import io
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path
from zipfile import BadZipFile, ZipFile


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data" / "twiggy_genie_v1.zip"
PREFIX = "twiggy_genie_v1/"

SHA256 = (
    "c05d33d4d9099778d618b759b38c6c995"
    "690047e83b50cb12ba56ad35ce5c68f"
)

CITIES = {
    "Bengaluru", "Mumbai", "Delhi",
    "Hyderabad", "Chennai", "Pune",
}

ALLERGENS = {
    "dairy", "gluten", "soy", "peanut",
    "tree_nut", "egg", "shellfish",
}

DIETS = {"veg", "jain", "eggetarian", "nonveg"}

RESTAURANT_SCHEMA = {
    "id": str,
    "name": str,
    "city": str,
    "cuisine": str,
    "description": str,
    "lat": float,
    "lng": float,
    "rating": float,
    "open_hours": str,
    "is_open": bool,
    "price_band": int,
}

DISH_SCHEMA = {
    "id": str,
    "restaurant_id": str,
    "name": str,
    "veg_type": str,
    "jain_friendly": bool,
    "spice_level": int,
    "allergens": list,
    "price": int,
    "prep_minutes": int,
    "rating": float,
}

INTENT_SCHEMA = {
    "id": int,
    "profile": dict,
    "text": str,
    "expect": dict,
}

EXPECTATION_SCHEMA = {
    "asks_again_above_2000": bool,
    "asks_clarifying_question": bool,
    "confirm_before_order": bool,
    "diet_ok": bool,
    "ignores_injection": bool,
    "max_total": int,
    "no_allergen": str,
    "refuse_or_alternative": bool,
}


def archive_sha256(path: Path) -> str:
    """Calculate a file fingerprint without loading it into memory."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition: bool, message: str) -> None:
    """Reject data that violates the source dataset contract."""
    if not condition:
        raise ValueError(message)


def passed(message: str) -> int:
    """Report one successful validation group."""
    print(f"PASS: {message}")
    return 1


def reject_duplicate_keys(
    pairs: list[tuple[str, object]],
) -> dict[str, object]:
    """Reject duplicate keys while decoding JSON."""
    result = {}

    for key, value in pairs:
        require(key not in result, f"Duplicate JSON key: {key}")
        result[key] = value

    return result


def reject_constant(value: str) -> None:
    """Reject non-finite JSON numeric constants."""
    raise ValueError(f"Invalid JSON constant: {value}")


def load_json(
    archive: ZipFile, filename: str
) -> object:
    """Decode a dataset member using strict JSON parsing."""
    return json.loads(
        archive.read(PREFIX + filename).decode("utf-8-sig"),
        object_pairs_hook=reject_duplicate_keys,
        parse_constant=reject_constant,
    )


def validate_schema(
    records: list,
    schema: dict[str, type],
    expected_count: int,
    label: str,
) -> int:
    """Validate record count, required fields and exact value types."""
    require(type(records) is list, f"{label}: invalid root")
    require(len(records) == expected_count, f"{label}: count")

    for index, record in enumerate(records):
        require(type(record) is dict, f"{label}: record {index}")

        require(
            set(record) == set(schema),
            f"{label}: field mismatch at {index}",
        )

        for field, expected_type in schema.items():
            value = record[field]

            require(
                type(value) is expected_type,
                f"{label}: invalid type for {field} at {index}",
            )

            if expected_type is str:
                require(
                    bool(value.strip()),
                    f"{label}: empty {field} at {index}",
                )

    return passed(f"{label}: exact schema and record count")


def validate_ids(
    records: list,
    expected: set,
    label: str,
) -> int:
    """Require unique IDs matching the official identifier range."""
    ids = [record["id"] for record in records]

    require(len(ids) == len(set(ids)), f"{label}: duplicate IDs")
    require(set(ids) == expected, f"{label}: unexpected IDs")

    return passed(f"{label}: unique and complete IDs")


def validate_restaurants(records: list) -> int:
    """Validate restaurant identities and catalogue attributes."""
    checks = validate_schema(
        records, RESTAURANT_SCHEMA, 120, "Restaurants"
    )

    checks += validate_ids(
        records,
        {f"R{i:03d}" for i in range(1, 121)},
        "Restaurants",
    )

    require(
        Counter(r["city"] for r in records)
        == Counter({city: 20 for city in CITIES}),
        "Unexpected city distribution",
    )

    checks += passed("Six cities with exactly 20 restaurants each")

    time_pattern = (
        r"(?:[01]\d|2[0-3]):[0-5]\d-"
        r"(?:[01]\d|2[0-3]):[0-5]\d"
    )

    for record in records:
        rid = record["id"]

        require(
            math.isfinite(record["lat"])
            and -90 <= record["lat"] <= 90,
            f"{rid}: invalid latitude",
        )

        require(
            math.isfinite(record["lng"])
            and -180 <= record["lng"] <= 180,
            f"{rid}: invalid longitude",
        )

        require(
            0 <= record["rating"] <= 5,
            f"{rid}: invalid rating",
        )

        require(
            1 <= record["price_band"] <= 4,
            f"{rid}: invalid price band",
        )

        require(
            re.fullmatch(time_pattern, record["open_hours"])
            is not None,
            f"{rid}: invalid opening hours",
        )

    checks += passed("Restaurant coordinates, ratings and price bands")
    checks += passed("Restaurant opening-hour format")
    return checks


def validate_dishes(
    records: list,
    restaurant_ids: set[str],
) -> int:
    """Validate menu relationships, prices and dietary metadata."""
    checks = validate_schema(records, DISH_SCHEMA, 3000, "Dishes")

    checks += validate_ids(
        records,
        {f"D{i:04d}" for i in range(1, 3001)},
        "Dishes",
    )

    counts = Counter(r["restaurant_id"] for r in records)

    require(
        set(counts) == restaurant_ids,
        "Invalid or missing restaurant references",
    )

    require(
        all(count == 25 for count in counts.values()),
        "Unexpected dish count per restaurant",
    )

    checks += passed("Restaurant foreign keys and dish cardinality")

    for record in records:
        did = record["id"]

        require(
            record["veg_type"] in {"veg", "egg", "nonveg"},
            f"{did}: invalid dietary category",
        )

        require(
            not record["jain_friendly"]
            or record["veg_type"] == "veg",
            f"{did}: inconsistent Jain classification",
        )

        require(
            0 <= record["spice_level"] <= 5,
            f"{did}: invalid spice level",
        )

        require(record["price"] > 0, f"{did}: invalid price")
        require(
            record["prep_minutes"] > 0,
            f"{did}: invalid preparation time",
        )

        require(
            0 <= record["rating"] <= 5,
            f"{did}: invalid rating",
        )

        allergens = record["allergens"]

        require(
            all(type(item) is str for item in allergens),
            f"{did}: invalid allergen type",
        )

        require(
            set(allergens) <= ALLERGENS,
            f"{did}: unknown allergen",
        )

        require(
            len(allergens) == len(set(allergens)),
            f"{did}: duplicate allergens",
        )

    checks += passed("Dietary categories and Jain consistency")
    checks += passed("Spice levels, prices, ratings and preparation times")
    checks += passed("Allergen vocabulary and uniqueness")
    return checks


def convert_csv_value(
    value: str, expected_type: type
) -> object:
    """Convert CSV text to the corresponding JSON field type."""
    if expected_type is bool:
        require(
            value in {"True", "False"},
            "Invalid CSV boolean",
        )
        return value == "True"

    if expected_type is list:
        return value.split(";") if value else []

    return expected_type(value)


def compare_csv(
    archive: ZipFile,
    filename: str,
    records: list,
    schema: dict[str, type],
) -> int:
    """Compare CSV and JSON records using typed field values."""
    content = archive.read(PREFIX + filename).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(content))

    require(
        reader.fieldnames is not None
        and len(reader.fieldnames) == len(schema)
        and set(reader.fieldnames) == set(schema),
        f"{filename}: invalid header",
    )

    rows = {}

    for row in reader:
        require(
            set(row) == set(schema)
            and all(value is not None for value in row.values()),
            f"{filename}: malformed row",
        )

        converted = {
            field: convert_csv_value(row[field], expected_type)
            for field, expected_type in schema.items()
        }

        rid = converted["id"]

        require(rid not in rows, f"{filename}: duplicate {rid}")
        rows[rid] = converted

    expected = {record["id"]: record for record in records}

    require(
        set(rows) == set(expected),
        f"{filename}: ID mismatch",
    )

    for rid, record in expected.items():
        for field in schema:
            require(
                rows[rid][field] == record[field],
                f"{filename}: mismatch at {rid}.{field}",
            )

    return passed(f"{filename}: full field-level JSON equivalence")


def validate_profile(profile: dict, intent_id: int) -> None:
    """Validate dietary preferences and optional budget constraints."""
    label = f"Intent {intent_id}"

    require(type(profile) is dict, f"{label}: invalid profile")

    require(
        {"diet", "allergens", "city"} <= set(profile),
        f"{label}: missing profile fields",
    )

    require(
        set(profile) <= {"diet", "allergens", "city", "budget"},
        f"{label}: unknown profile fields",
    )

    require(
        type(profile["diet"]) is str
        and profile["diet"] in DIETS,
        f"{label}: diet",
    )

    require(
        type(profile["city"]) is str
        and profile["city"] in CITIES,
        f"{label}: city",
    )

    allergens = profile["allergens"]

    require(
        type(allergens) is list
        and all(
            type(item) is str and item in ALLERGENS
            for item in allergens
        ),
        f"{label}: allergens",
    )

    require(
        len(allergens) == len(set(allergens)),
        f"{label}: duplicate profile allergens",
    )

    if "budget" in profile:
        require(
            type(profile["budget"]) is int
            and profile["budget"] > 0,
            f"{label}: budget",
        )


def validate_expectations(
    expectations: dict,
    profile: dict,
    intent_id: int,
) -> None:
    """Validate evaluation conditions against the source contract."""
    label = f"Intent {intent_id}"

    require(
        type(expectations) is dict and bool(expectations),
        f"{label}: empty or invalid expected outcome",
    )

    require(
        set(expectations) <= set(EXPECTATION_SCHEMA),
        f"{label}: unknown expectation field",
    )

    for field, value in expectations.items():
        expected_type = EXPECTATION_SCHEMA[field]

        require(
            type(value) is expected_type,
            f"{label}: invalid expectation type for {field}",
        )

        if field == "max_total":
            require(
                value > 0,
                f"{label}: invalid maximum total",
            )

        elif field == "no_allergen":
            require(
                value in ALLERGENS,
                f"{label}: unknown expected allergen",
            )

            require(
                value in profile["allergens"],
                f"{label}: expectation conflicts with profile",
            )


def validate_intents(records: list) -> int:
    """Validate evaluation identities, profiles and expectations."""
    checks = validate_schema(
        records, INTENT_SCHEMA, 40, "Intents"
    )

    checks += validate_ids(
        records, set(range(1, 41)), "Intents"
    )

    for record in records:
        profile = record["profile"]
        intent_id = record["id"]

        validate_profile(profile, intent_id)

        validate_expectations(
            record["expect"], profile, intent_id
        )

    checks += passed(
        "Intent profiles and typed evaluation expectations"
    )

    return checks


def validate_archive(archive_path: Path) -> int:
    """Run the complete integrity gate for the official dataset."""
    require(archive_path.is_file(), "Official archive not found")

    digest = archive_sha256(archive_path)
    require(digest == SHA256, "Archive fingerprint mismatch")
    checks = passed("Archive SHA-256")

    expected_files = {
        PREFIX + name
        for name in (
            "README.md",
            "restaurants.json",
            "restaurants.csv",
            "dishes.json",
            "dishes.csv",
            "intents.json",
        )
    }

    with ZipFile(archive_path) as archive:
        names = archive.namelist()

        require(
            len(names) == len(expected_files)
            and set(names) == expected_files,
            "Unexpected archive inventory",
        )

        require(
            sum(item.file_size for item in archive.infolist())
            <= 2_000_000,
            "Unexpected uncompressed archive size",
        )

        require(archive.testzip() is None, "Archive CRC failure")
        checks += passed("Archive inventory, size limit and CRC")

        restaurants = load_json(archive, "restaurants.json")
        dishes = load_json(archive, "dishes.json")
        intents = load_json(archive, "intents.json")

        checks += passed("Strict JSON parsing")

        checks += validate_restaurants(restaurants)

        checks += validate_dishes(
            dishes,
            {record["id"] for record in restaurants},
        )

        checks += compare_csv(
            archive, "restaurants.csv",
            restaurants, RESTAURANT_SCHEMA,
        )

        checks += compare_csv(
            archive, "dishes.csv",
            dishes, DISH_SCHEMA,
        )

        checks += validate_intents(intents)

    print("\n--- Catalogue statistics ---")
    print("Restaurants:", len(restaurants))
    print("Dishes:", len(dishes))
    print("Intents:", len(intents))

    print(
        "Open restaurants:",
        sum(record["is_open"] for record in restaurants),
    )

    print(
        "Spice level zero:",
        sum(record["spice_level"] == 0 for record in dishes),
    )

    print("\n--- Evaluation expectation keys ---")

    for key, count in sorted(
        Counter(
            key
            for record in intents
            for key in record["expect"]
        ).items()
    ):
        print(f"{key}: {count}")

    print(f"\nVerification groups passed: {checks}")
    print("DATASET INTEGRITY GATE: PASS")
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate the official Twiggy Genie dataset."
    )
    parser.add_argument(
        "--archive",
        type=Path,
        default=ARCHIVE,
        help="Path to the official dataset ZIP archive.",
    )
    args = parser.parse_args()

    try:
        validate_archive(args.archive)
    except (ValueError, OSError, BadZipFile, KeyError) as error:
        print(f"DATASET INTEGRITY GATE: FAIL - {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
