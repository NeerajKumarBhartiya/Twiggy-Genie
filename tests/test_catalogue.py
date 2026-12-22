import io
import json
import zipfile
import sqlite3
import unittest
from pathlib import Path

from backend.catalogue.store import rows, search, seed

ROOT = Path(__file__).resolve().parents[1]


class CatalogueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = (ROOT / "backend/catalogue/001_catalogue.sql").read_text(encoding="utf8")
        cls.blob = (ROOT / "data/twiggy_genie_v1.zip").read_bytes()

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA foreign_keys=ON")
        with self.db:
            self.counts = seed(self.db, self.schema, self.blob)

    def test_repeated_import(self):
        self.assertEqual(self.counts, dict(restaurants=120, dishes=3000, allergens=7, dish_allergens=3133))
        self.assertEqual(seed(self.db, self.schema, self.blob), self.counts)
        self.assertEqual(self.db.execute("SELECT count(*) FROM dishes WHERE spice_level=0").fetchone()[0], 430)

    def test_drift(self):
        self.db.execute("DELETE FROM dish_allergens WHERE dish_id='D0003'")
        with self.assertRaises(ValueError):
            seed(self.db, self.schema, self.blob)

    def test_bad_archive(self):
        with self.assertRaises(ValueError):
            rows(self.blob + b"x")

    def test_menu(self):
        menu = search(self.db, "Bengaluru", "nonveg", restaurant="R001")
        self.assertEqual(len(menu), 25)
        self.assertEqual(dict((x[0], x[2]) for x in menu)["D0001"], 34300)
        self.assertFalse(search(self.db, "Mumbai", "nonveg", restaurant="R001"))
        self.assertFalse(search(self.db, "Bengaluru' OR TRUE --", "nonveg"))

    def test_restrictions(self):
        menu = search(self.db, "Bengaluru", "jain", ["gluten", "tree_nut"], max_unit_paise=35000)
        self.assertTrue(menu)
        for key, _, price, *_ in menu:
            self.assertLessEqual(price, 35000)
            self.assertEqual(self.db.execute("SELECT veg_type,jain_friendly FROM dishes WHERE id=?", (key,)).fetchone(), ("veg", 1))
            self.assertIsNone(self.db.execute("SELECT 1 FROM dish_allergens WHERE dish_id=? AND allergen IN ('tree_nut','gluten')", (key,)).fetchone())

    def test_closed(self):
        for key, city in self.db.execute("SELECT id,city FROM restaurants WHERE NOT is_open"):
            self.assertFalse(search(self.db, city, "nonveg", restaurant=key))

    def test_unknown(self):
        for diet, avoid in [("unknown", []), ("veg", ["unknown"]), ("veg", None)]:
            with self.assertRaises(ValueError):
                search(self.db, "Mumbai", diet, avoid)

    def test_integrity(self):
        for sql in ["UPDATE dishes SET price_paise=-1", "UPDATE dishes SET spice_level=6",
                    "UPDATE dishes SET restaurant_id='missing'", "UPDATE dishes SET jain_friendly=TRUE WHERE veg_type='egg'",
                    "INSERT INTO dish_allergens VALUES ('D0003','gluten')"]:
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(sql)

    def test_every_city_and_diet_against_source(self):
        with zipfile.ZipFile(io.BytesIO(self.blob)) as archive:
            restaurants = json.loads(archive.read("twiggy_genie_v1/restaurants.json"))
            dishes = json.loads(archive.read("twiggy_genie_v1/dishes.json"))
        cities = {r["city"] for r in restaurants}
        self.assertEqual(len(cities), 6)
        diets = {
            "veg": {"veg"},
            "jain": {"veg"},
            "eggetarian": {"veg", "egg"},
            "nonveg": {"veg", "egg", "nonveg"},
        }
        for city in sorted(cities):
            stores = {r["id"]: r["name"] for r in restaurants
                      if r["is_open"] and r["city"] == city}
            for diet, allowed in diets.items():
                with self.subTest(city=city, diet=diet):
                    eligible = [
                        d for d in dishes
                        if d["restaurant_id"] in stores and d["veg_type"] in allowed
                        and (diet != "jain" or d["jain_friendly"])
                        and d["price"] <= 350
                        and {"peanut", "dairy"}.isdisjoint(d["allergens"])
                    ]
                    eligible.sort(key=lambda d: (-d["rating"], d["id"]))
                    expected = [
                        (d["id"], d["name"], d["price"] * 100,
                         d["restaurant_id"], stores[d["restaurant_id"]])
                        for d in eligible
                    ]
                    actual = search(self.db, city, diet, ["peanut", "dairy"],
                                    max_unit_paise=35000)
                    self.assertEqual(actual, expected)

    def test_price_boundary_and_invalid_limits(self):
        for limit, included in [(34299, False), (34300, True)]:
            menu = search(self.db, "Bengaluru", "nonveg", restaurant="R001",
                          max_unit_paise=limit)
            self.assertEqual("D0001" in {row[0] for row in menu}, included)
        for invalid in (True, False, -1, 35000.0, "35000"):
            with self.subTest(limit=invalid), self.assertRaises(ValueError):
                search(self.db, "Bengaluru", "veg", max_unit_paise=invalid)

    def test_failed_initial_migration_can_retry(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("PRAGMA foreign_keys=ON")
        with self.assertRaises(sqlite3.OperationalError):
            with db:
                seed(db, self.schema + " CREATE TABLE broken (", self.blob)
        tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        self.assertEqual(tables, [])
        with db:
            self.assertEqual(seed(db, self.schema, self.blob), self.counts)

    def test_seed_respects_caller_transaction(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("BEGIN")
        seed(db, self.schema, self.blob)
        db.rollback()
        self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [])
