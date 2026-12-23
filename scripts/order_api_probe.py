"""Exercise checkout over HTTP in the isolated commerce environment."""

import asyncio
import unittest
from unittest.mock import patch
from uuid import UUID

import httpx

from backend.commerce.app import app

PREVIEW = "/api/orders/preview"
PLACE = "/api/orders/place"
CART = "/api/cart"


class CheckoutAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.0.2.82", 1234)),
            base_url="http://testserver",
            trust_env=False,
        )
        self.addAsyncCleanup(self.client.aclose)
        self.headers = await self.issue()

    async def issue(self, budget=3000):
        response = await self.client.post(
            "/api/eval/token",
            json={
                "city": "Bengaluru",
                "diet": "jain",
                "allergens": ["peanut"],
                "budget": budget,
            },
        )
        self.assertEqual(response.status_code, 200)
        return {"Authorization": "Bearer " + response.json()["token"]}

    async def call(self, path, body, status=200, headers=None):
        response = await self.client.post(
            path, headers=self.headers if headers is None else headers, json=body
        )
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        if status == 401:
            self.assertEqual(response.headers.get("www-authenticate"), "Bearer")
        for key in ("confirmation_id", "extra_confirmation_id"):
            if body.get(key):
                self.assertFalse(
                    body[key] in response.text, "Submitted confirmation was echoed"
                )
        return response.json()

    async def add(self, quantity=1, revision=0):
        response = await self.client.patch(
            CART,
            headers=self.headers,
            json={
                "action": "add",
                "dish_id": "D0005",
                "quantity": quantity,
                "expected_revision": revision,
            },
        )
        self.assertEqual(response.status_code, 200)

    async def contents(self):
        response = await self.client.get(CART, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        return response.json()["quantities"]

    async def prepare(self, quantity=1):
        await self.add(quantity)
        preview = await self.call(PREVIEW, {})
        self.assertEqual(preview["quote"]["totals"]["total_paise"], quantity * 28600)
        return {"confirmation_id": preview["confirmation_id"], "confirmed": True}

    async def test_authentication(self):
        request = await self.prepare()
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            await self.call(PREVIEW, {}, 401, headers)
            await self.call(PLACE, request, 401, headers)
        logout = await self.client.post("/api/auth/logout", headers=self.headers)
        self.assertEqual(logout.status_code, 204)
        await self.call(PREVIEW, {}, 401)
        await self.call(PLACE, request, 401)

    async def test_declined_requires_active_session(self):
        request = await self.prepare()
        declined = request | {"confirmed": False}
        await self.call(PLACE, declined, 401, {"Authorization": "Bearer invalid"})
        result = await self.call(PLACE, declined, 409)
        self.assertEqual(result["detail"], "confirmation_required")
        self.assertEqual(await self.contents(), {"D0005": 1})
        logout = await self.client.post("/api/auth/logout", headers=self.headers)
        self.assertEqual(logout.status_code, 204)
        await self.call(PLACE, declined, 401)

    async def test_limits(self):
        self.assertEqual((await self.call(PREVIEW, {}, 409))["detail"], "empty_cart")
        await self.add()
        for limits, reason in (
            ({"max_total_paise": 28599}, "total_limit_exceeded"),
            ({"max_eta_minutes": 0}, "eta_limit_exceeded"),
        ):
            self.assertEqual((await self.call(PREVIEW, limits, 409))["detail"], reason)
        preview = await self.call(PREVIEW, {"max_total_paise": 28600})
        self.assertEqual(preview["quote"]["totals"]["total_paise"], 28600)

    async def test_invalid_input(self):
        request = await self.prepare()
        for body in (
            {"user_id": "other"},
            {"fees_paise": 0},
            {"max_total_paise": True},
            {"max_eta_minutes": -1},
        ):
            await self.call(PREVIEW, body, 422)
        for body in (
            {},
            {"confirmed": True},
            request | {"confirmed": 1},
            request | {"total_paise": 1},
            request | {"user_id": "other"},
            request | {"extra_confirmation_id": "bad"},
        ):
            await self.call(PLACE, body, 422)
        await self.call(PLACE, request | {"confirmed": False}, 409)
        self.assertEqual(await self.contents(), {"D0005": 1})

    async def test_isolation_and_replay(self):
        request = await self.prepare()
        owner = self.headers
        self.headers = await self.issue()
        await self.prepare()
        await self.call(PLACE, request, 409)
        self.headers = owner
        order = await self.call(PLACE, request)
        self.assertEqual(order["status"], "PLACED")
        self.assertEqual(UUID(order["order_id"]).version, 4)
        self.assertEqual(order["quote"]["totals"]["total_paise"], 28600)
        self.assertEqual(await self.contents(), {})
        await self.call(PLACE, request, 409)

    async def test_expired(self):
        with patch("backend.commerce.preview_store.PREVIEW_SECONDS", -1):
            request = await self.prepare()
        await self.call(PLACE, request, 409)
        self.assertEqual(await self.contents(), {"D0005": 1})

    async def test_changed_cart(self):
        request = await self.prepare()
        await self.add(revision=1)
        result = await self.call(PLACE, request, 409)
        self.assertEqual(result["detail"], "stale_confirmation")
        self.assertEqual(await self.contents(), {"D0005": 2})

    async def test_second_confirmation(self):
        request = await self.prepare(7)
        pending = await self.call(PLACE, request)
        self.assertEqual(pending["status"], "AWAITING_EXTRA_CONFIRMATION")
        self.assertNotIn("order_id", pending)
        self.assertEqual(await self.contents(), {"D0005": 7})
        second = request | {"extra_confirmation_id": pending["extra_confirmation_id"]}
        order = await self.call(PLACE, second)
        self.assertEqual(order["status"], "PLACED")
        self.assertEqual(order["quote"], pending["quote"])
        await self.call(PLACE, second, 409)

    async def test_budget(self):
        self.headers = await self.issue(200)
        request = await self.prepare()
        pending = await self.call(PLACE, request)
        self.assertEqual(pending["status"], "AWAITING_EXTRA_CONFIRMATION")
        self.assertTrue(pending["quote"]["totals"]["over_budget"])
        self.assertEqual(await self.contents(), {"D0005": 1})

    async def test_concurrent_placement(self):
        request = await self.prepare()
        await self.assert_one_placement(request)

    async def test_concurrent_second_confirmation(self):
        request = await self.prepare(7)
        first = await self.call(PLACE, request)
        current = await self.call(PLACE, request)
        self.assertEqual(current["status"], "AWAITING_EXTRA_CONFIRMATION")
        stale = request | {"extra_confirmation_id": first["extra_confirmation_id"]}
        await self.call(PLACE, stale, 409)
        self.assertEqual(await self.contents(), {"D0005": 7})
        second = request | {"extra_confirmation_id": current["extra_confirmation_id"]}
        await self.assert_one_placement(second)
        await self.call(PLACE, second, 409)

    async def assert_one_placement(self, request):
        responses = await asyncio.gather(
            *(
                self.client.post(PLACE, headers=self.headers, json=request)
                for _ in range(2)
            )
        )
        self.assertCountEqual([r.status_code for r in responses], [200, 409])
        self.assertEqual(
            next(r for r in responses if r.status_code == 200).json()["status"],
            "PLACED",
        )
        self.assertEqual(await self.contents(), {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
