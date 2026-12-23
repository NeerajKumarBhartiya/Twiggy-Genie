"""Tracking routes in the disposable commerce test deployment."""

import asyncio
import unittest
from uuid import uuid4

import httpx

from backend.commerce.app import app
from backend.commerce.order_store import Placement, place_order
from scripts.order_store_probe import account, prepare


def fixture():
    token = account()
    preview = prepare(token)
    order = place_order(
        token, Placement(confirmation_id=preview.confirmation_id, confirmed=True)
    )
    return token, order


class TrackingHTTP(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            trust_env=False,
        )
        self.addAsyncCleanup(self.client.aclose)
        token, self.order = await asyncio.to_thread(fixture)
        self.headers = {"Authorization": "Bearer " + token}

    async def call(self, cancel=False, headers=None, key=None):
        url = "/api/orders/" + str(key or self.order.order_id)
        response = await self.client.request(
            "POST" if cancel else "GET",
            url + ("/cancel" if cancel else ""),
            headers=self.headers if headers is None else headers,
        )
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        return response

    async def test_read_and_cancel(self):
        response = await self.call()
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["order_id"], str(self.order.order_id))
        self.assertEqual(body["quote"], self.order.quote.model_dump(mode="json"))
        self.assertTrue(body["cancellable"])
        self.assertTrue(
            {"delivery_address", "confirmation_digest", "user_id"}.isdisjoint(body)
        )
        result = await self.call(True)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["status"], "CANCELLED")
        self.assertEqual((await self.call()).json(), result.json())
        self.assertEqual((await self.call(True)).status_code, 409)

    async def test_session(self):
        logout = await self.client.post("/api/auth/logout", headers=self.headers)
        self.assertEqual(logout.status_code, 204)
        for headers in ({}, self.headers, {"Authorization": "Bearer invalid"}):
            for cancel in (False, True):
                result = await self.call(cancel, headers)
                self.assertEqual(result.status_code, 401)
                self.assertEqual(result.headers.get("www-authenticate"), "Bearer")

    async def test_ownership(self):
        other = {"Authorization": "Bearer " + await asyncio.to_thread(account)}
        for cancel in (False, True):
            foreign = await self.call(cancel, other)
            missing = await self.call(cancel, key=uuid4())
            self.assertEqual(foreign.status_code, 404)
            self.assertEqual(missing.status_code, 404)
            self.assertEqual(foreign.json(), missing.json())
        self.assertTrue((await self.call()).json()["cancellable"])

    async def test_invalid_id(self):
        for cancel in (False, True):
            self.assertEqual((await self.call(cancel, key="invalid")).status_code, 422)

    async def test_concurrent_cancel(self):
        results = await asyncio.gather(self.call(True), self.call(True))
        self.assertCountEqual([r.status_code for r in results], [200, 409])
        self.assertEqual((await self.call()).json()["status"], "CANCELLED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
