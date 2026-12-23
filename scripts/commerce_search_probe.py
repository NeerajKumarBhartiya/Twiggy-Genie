"""Exercise authenticated search against a temporary PostgreSQL catalogue."""

import unittest

import httpx

from backend.commerce.commerce_api import app

PATH = "/api/commerce/search"


class CommerceSearch(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.0.2.80", 12345)),
            base_url="http://testserver",
            trust_env=False,
        )
        self.addAsyncCleanup(self.client.aclose)
        self.headers = await self.issue("Bengaluru")

    async def issue(self, city):
        r = await self.client.post(
            "/api/eval/token",
            json={
                "city": city,
                "diet": "jain",
                "allergens": ["gluten", "tree_nut"],
                "budget": 500,
            },
        )
        self.assertEqual(r.status_code, 200)
        return {"Authorization": "Bearer " + r.json()["token"]}

    async def query(self, headers, status=200, **options):
        r = await self.client.post(
            PATH, headers=headers, json={"max_unit_paise": 35000, **options}
        )
        self.assertEqual(r.status_code, status)
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        return r.json()

    async def test_authentication(self):
        await self.query({}, 401)
        await self.query({"Authorization": "Bearer invalid"}, 401)
        await self.query(self.headers)
        r = await self.client.post("/api/auth/logout", headers=self.headers)
        self.assertEqual(r.status_code, 204)
        await self.query(self.headers, 401)

    async def test_filters(self):
        page = await self.query(self.headers, limit=100)
        self.assertEqual(page["total"], 99)
        self.assertEqual(len(page["items"]), 99)
        self.assertEqual(
            page, await self.query(self.headers, limit=100, diet="nonveg", avoid=[])
        )
        restricted = await self.query(self.headers, limit=100, avoid=["peanut"])
        self.assertEqual(restricted["total"], 71)
        self.assertEqual(
            restricted["items"],
            [d for d in page["items"] if "peanut" not in d["allergens"]],
        )
        for item in page["items"]:
            self.assertTrue(item["jain_friendly"])
            self.assertEqual(item["veg_type"], "veg")
            self.assertFalse({"gluten", "tree_nut"}.intersection(item["allergens"]))
            self.assertLessEqual(item["price_paise"], 35000)
            self.assertEqual(
                item["eta_minutes"], item["prep_minutes"] + item["travel_minutes"]
            )

    async def test_city_isolation(self):
        other = await self.issue("Delhi")
        first = await self.query(self.headers, limit=100)
        second = await self.query(other, limit=100)
        self.assertTrue(second["items"])
        self.assertTrue(
            {d["restaurant_id"] for d in first["items"]}.isdisjoint(
                d["restaurant_id"] for d in second["items"]
            )
        )
        self.assertEqual(first, await self.query(self.headers, limit=100))
        for key, value in {
            "city": "Delhi",
            "dish": "   ",
            "cuisine": "   ",
            "latitude": 28,
            "longitude": 77,
            "user_id": "other",
            "allergens": [],
            "limit": 101,
            "offset": -1,
            "max_unit_paise": True,
            "avoid": ["unknown"],
        }.items():
            with self.subTest(key=key):
                await self.query(self.headers, 422, **{key: value})

    async def test_pages(self):
        page = await self.query(self.headers, limit=100)
        for offset in (0, 5, 95, 99, 100):
            part = await self.query(self.headers, limit=5, offset=offset)
            self.assertEqual(
                part,
                {
                    "limit": 5,
                    "offset": offset,
                    "total": 99,
                    "items": page["items"][offset : offset + 5],
                },
            )
        self.assertEqual(
            (await self.query(self.headers, max_eta_minutes=0))["total"], 0
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
