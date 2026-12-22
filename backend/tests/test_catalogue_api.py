import sqlite3
import unittest
from pathlib import Path

import httpx

from backend.catalogue.api import app, connection
from backend.catalogue.store import seed


class CatalogueApi(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[2]
        cls.db = sqlite3.connect(":memory:", check_same_thread=False)
        cls.addClassCleanup(cls.db.close)
        seed(cls.db, (root / "backend/catalogue/001_catalogue.sql").read_text(encoding="utf8"),
             (root / "data/twiggy_genie_v1.zip").read_bytes())
        app.dependency_overrides[connection] = lambda: cls.db
        cls.addClassCleanup(app.dependency_overrides.pop, connection)

    async def get(self, path, status=200):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test", trust_env=False) as client:
            response = await client.get(path)
        self.assertEqual(response.status_code, status, response.text[:300])
        return response.json()

    async def test_health(self):
        self.assertEqual((await self.get("/health"))["status"], "ready")

    async def test_restaurants(self):
        data = await self.get("/restaurants?city=bengaluru&open_only=false")
        self.assertEqual(data["total"], 20)
        self.assertTrue(all(type(r["is_open"]) is bool for r in data["items"]))
        self.assertTrue(all("description" not in row for row in data["items"]))
        rows = (await self.get("/restaurants?city=Bengaluru&cuisine=South%20Indian"))["items"]
        self.assertTrue(rows and all(r["is_open"] and r["cuisine"] == "South Indian" for r in rows))

    async def test_menu(self):
        rows = (await self.get("/restaurants/R001/menu"))["items"]
        self.assertEqual(len(rows), 25)
        self.assertEqual(next(d["price_paise"] for d in rows if d["id"] == "D0001"), 34300)
        await self.get("/restaurants/R999/menu", 404)

    async def test_closed(self):
        key = self.db.execute("SELECT id FROM restaurants WHERE NOT is_open LIMIT 1").fetchone()[0]
        result = await self.get(f"/restaurants/{key}/menu")
        self.assertFalse(result["is_open"])
        self.assertEqual(result["items"], [])

    async def test_diet(self):
        data = await self.get("/dishes?city=Bengaluru&diet=jain&avoid=gluten&avoid=tree_nut&max_unit_paise=35000&limit=100")
        self.assertEqual(data["total"], 99)
        self.assertEqual(len(data["items"]), 99)
        for d in data["items"]:
            self.assertEqual(d["veg_type"], "veg")
            self.assertTrue(d["jain_friendly"])
            self.assertFalse({"tree_nut","gluten"}.intersection(d["allergens"]))
            self.assertLessEqual(d["price_paise"], 35000)

    async def test_spice(self):
        items = (await self.get("/dishes?city=Delhi&max_spice=0"))["items"]
        self.assertTrue(items and all(d["spice_level"] == 0 for d in items))

    async def test_text(self):
        items = (await self.get("/dishes?city=Bengaluru&q=DoSa"))["items"]
        self.assertTrue(items and all("dosa" in d["name"].lower() for d in items))
        self.assertEqual((await self.get("/dishes?city=Delhi&q=%25"))["total"], 0)

    async def test_page(self):
        path = "/dishes?city=Delhi"
        first = (await self.get(path + "&limit=5"))["items"]
        second = (await self.get(path + "&limit=5&offset=5"))["items"]
        self.assertEqual(first + second, (await self.get(path + "&limit=10"))["items"])

    async def test_invalid(self):
        for query in ["limit=101", "offset=-1", "max_unit_paise=-1", "avoid=unknown",
                      "diet=invalid", "min_spice=4&max_spice=2", "unknown=1", "q=%20"]:
            await self.get("/dishes?city=Delhi&" + query, 422)
        await self.get("/dishes", 422)

    async def test_city_counts_and_open_restaurants(self):
        for city in ("Delhi", "Pune", "Hyderabad", "Mumbai", "Chennai", "Bengaluru"):
            with self.subTest(city=city):
                data = await self.get(f"/restaurants?city={city}")
                self.assertTrue(data["items"])
                self.assertTrue(all(r["city"] == city and r["is_open"] for r in data["items"]))
                all_rows = await self.get(f"/restaurants?city={city}&open_only=false")
                self.assertEqual(all_rows["total"], 20)

    async def test_menu_rejects_invalid_allergen(self):
        await self.get("/restaurants/R001/menu?avoid=unknown", 422)

    async def test_price_boundary(self):
        path = "/restaurants/R001/menu?max_unit_paise="
        for price, expected in [(34299, False), (34300, True)]:
            rows = (await self.get(path + str(price)))["items"]
            self.assertEqual(any(row["id"] == "D0001" for row in rows), expected)

    async def test_documentation(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            for path, marker in [("/docs", "API Explorer"), ("/swagger", "SwaggerUIBundle")]:
                response = await client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn(marker, response.text)
        paths = (await self.get("/openapi.json"))["paths"]
        for path in ["/health", "/restaurants", "/dishes", "/restaurants/{restaurant_id}/menu"]:
            operation = paths[path]["get"]
            self.assertTrue(operation["tags"])
            self.assertIn("$ref", operation["responses"]["200"]["content"]["application/json"]["schema"])
