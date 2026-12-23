"""Exercise cart routes with real sessions in the disposable test database."""

import asyncio
import unittest

import httpx

from backend.commerce.app import app

PATH = "/api/cart"
ADD = {"action": "add", "dish_id": "D0005", "quantity": 1, "expected_revision": 0}


class CartAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.0.2.81", 1234)),
            base_url="http://testserver",
            trust_env=False,
        )
        self.addAsyncCleanup(self.client.aclose)
        self.headers = await self.issue()

    async def issue(self):
        response = await self.client.post(
            "/api/eval/token",
            json={
                "city": "Bengaluru",
                "diet": "jain",
                "allergens": ["peanut"],
                "budget": 500,
            },
        )
        self.assertEqual(response.status_code, 200)
        return {"Authorization": "Bearer " + response.json()["token"]}

    async def call(self, body=None, status=200, headers=None):
        auth = self.headers if headers is None else headers
        if body is None:
            response = await self.client.get(PATH, headers=auth)
        else:
            response = await self.client.patch(PATH, headers=auth, json=body)
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        if status == 401:
            self.assertEqual(response.headers.get("www-authenticate"), "Bearer")
        return response.json()

    async def test_auth(self):
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            await self.call(status=401, headers=headers)
            await self.call(ADD, 401, headers)
        result = await self.client.post("/api/auth/logout", headers=self.headers)
        self.assertEqual(result.status_code, 204)
        await self.call(status=401)
        await self.call(ADD, 401)

    async def test_edits(self):
        first = await self.call(ADD)
        self.assertEqual(first["revision"], 1)
        self.assertEqual(first["totals"]["subtotal_paise"], 28600)
        second = await self.call(
            ADD | {"action": "set", "quantity": 7, "expected_revision": 1}
        )
        self.assertEqual(second, await self.call())
        self.assertEqual(second["totals"]["total_paise"], 200200)
        self.assertTrue(second["totals"]["requires_extra_confirmation"])
        self.assertTrue(second["totals"]["over_budget"])
        removed = await self.call(
            {"action": "remove", "dish_id": "D0005", "expected_revision": 2}
        )
        self.assertEqual(removed["quantities"], {})
        await self.call(ADD | {"expected_revision": 3})
        cleared = await self.call({"action": "clear", "expected_revision": 4})
        self.assertEqual(cleared["revision"], 5)
        self.assertEqual(cleared["quantities"], {})

    async def test_independent_accounts(self):
        other = await self.issue()
        first = await self.call(ADD)
        self.assertEqual((await self.call(headers=other))["quantities"], {})
        await self.call(ADD | {"quantity": 3}, headers=other)
        self.assertEqual(first, await self.call())

    async def test_input(self):
        for key, value in {
            "price_paise": 1,
            "user_id": "other",
            "fees_paise": 0,
            "quantity": True,
            "expected_revision": False,
            "city": "Delhi",
            "allergens": [],
        }.items():
            with self.subTest(field=key):
                await self.call(ADD | {key: value}, 422)
        await self.call({"action": "clear"}, 422)
        self.assertEqual((await self.call())["revision"], 0)

    async def test_constraints(self):
        for dish, reason in (
            ("D0301", "restaurant_closed"),
            ("D0010", "allergen_conflict"),
            ("D0002", "diet_conflict"),
            ("D9999", "unknown_dish"),
        ):
            result = await self.call(
                ADD | {"dish_id": dish}, 404 if dish == "D9999" else 409
            )
            self.assertEqual(result["detail"], reason)
        self.assertEqual((await self.call())["quantities"], {})

    async def test_concurrent_requests(self):
        responses = await asyncio.gather(
            *(self.client.patch(PATH, headers=self.headers, json=ADD) for _ in range(2))
        )
        self.assertCountEqual([r.status_code for r in responses], [200, 409])
        conflict = next(r for r in responses if r.status_code == 409)
        self.assertEqual(conflict.json()["detail"], "stale_revision")
        self.assertEqual((await self.call())["quantities"], {"D0005": 1})

    async def test_search_and_cart(self):
        response = await self.client.post(
            "/api/commerce/search", headers=self.headers, json={"limit": 1}
        )
        self.assertEqual(response.status_code, 200)
        item = response.json()["items"][0]
        result = await self.call(ADD | {"dish_id": item["id"]})
        self.assertEqual(result["totals"]["subtotal_paise"], item["price_paise"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
