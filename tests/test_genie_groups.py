"""Run the actual group routes with an isolated chat and an in-memory MCP client."""
import unittest
from contextlib import asynccontextmanager
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException

from backend.commerce.preview import CheckoutLimits
from backend.commerce.search import SearchFilters
from backend.genie.groups import install_groups
from backend.genie.recommendations import discovery_mode, occasion
from backend.genie.shopping import Shopping


class GroupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cart = {"revision": 0, "quantities": {}}
        self.calls = []
        self.menu = [
            dict(id=f"D000{i}", name=name, restaurant_name="Test restaurant", restaurant_id="R001",
                 price_paise=10000, eta_minutes=20, spice_level=1, allergens=[], veg_type="veg",
                 jain_friendly=True, description="Never display me")
            for i, name in enumerate(("Rice", "Dal"), 1)
        ]
        self.reject = None
        app = FastAPI()
        chat = str(uuid4())
        shop = Shopping(self, session_key=b"owner", chat=chat)
        reply = await shop._offer([{"restaurant_id": "R001"}], SearchFilters(
            avoid=["egg"], max_eta_minutes=35))
        self.state = SimpleNamespace(shopping=shop, busy=False, draft=None, touched=monotonic(),
                                     limits=CheckoutLimits(max_total_paise=50000))

        async def auth(request):
            if "authorization" not in request.headers:
                raise HTTPException(401)
            return request.headers["authorization"].encode(), "private"

        @asynccontextmanager
        async def connect(token, port):
            self.assertEqual(token, "private")
            yield self

        install_groups(app, {(b"owner", chat): self.state}, auth, connect)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test:80")
        self.addAsyncCleanup(self.http.aclose)
        self.host = {"chat": chat, "turn": reply.turn}
        response = await self.manage("create")
        self.assertEqual(response.status_code, 200)
        self.host["code"] = response.json()["code"]
        self.calls.clear()

    async def call_tool(self, name, args):
        self.calls.append(name)
        if name == "view_cart":
            data = self.cart
        elif name == "get_menu":
            self.assertEqual(args["avoid"], ["egg"])
            data = {"items": self.menu}
        else:
            self.assertEqual(name, "add_to_cart")
            self.assertEqual(args["expected_revision"], self.cart["revision"])
            data = {"ok": args["dish_id"] != self.reject}
            if data["ok"]:
                self.cart["quantities"][args["dish_id"]] = args["quantity"]
                self.cart["revision"] += 1
        return Mock(structured_content=data, model_dump=Mock(return_value={}))

    async def manage(self, action, version=0, user="owner"):
        return await self.http.post("/api/genie/group/host", headers={"Authorization": user},
                                    json=dict(self.host, action=action, version=version))

    async def pick(self, **fields):
        return await self.http.post("/api/genie/group/pick",
                                    json={"code": self.host["code"], **fields})

    async def test_guest_scope_and_stale_owner_review(self):
        page = await self.pick()
        for secret in ("owner", "private", "D0001", "Never display me", self.host["turn"]):
            self.assertNotIn(secret, page.text)
        self.assertEqual((await self.pick(index=0)).status_code, 200)
        self.assertEqual((await self.pick(index=0)).status_code, 409)
        self.assertEqual((await self.manage("import", 1, "guest")).status_code, 409)
        self.assertEqual((await self.pick(index=1, version=1)).status_code, 200)
        self.assertEqual((await self.manage("import", 1)).status_code, 409)
        self.assertEqual(self.calls, [])
        self.assertEqual((await self.manage("import", 2)).json(), {"added": 2, "requested": 2})
        self.assertEqual(self.calls, ["view_cart", "get_menu", "add_to_cart", "add_to_cart"])
        self.assertEqual(self.state.shopping._cart_limits, CheckoutLimits(
            max_total_paise=50000, max_eta_minutes=35))
        self.assertEqual((await self.manage("import", 2)).status_code, 409)
        self.assertEqual((await self.pick()).status_code, 404)

    async def test_revoke_and_expiry(self):
        self.assertEqual((await self.manage("close")).status_code, 200)
        self.assertEqual((await self.pick()).status_code, 404)
        self.host["code"] = (await self.manage("create")).json()["code"]
        await self.pick(index=0)
        self.state.draft.expires = 0
        self.assertEqual((await self.pick()).status_code, 404)
        self.assertEqual((await self.manage("import", 1)).status_code, 409)
        self.assertFalse(self.calls)

    async def test_changed_prices(self):
        await self.pick(index=0)
        self.menu[0]["price_paise"] += 1
        self.assertEqual((await self.manage("import", 1)).status_code, 409)
        self.assertNotIn("add_to_cart", self.calls)

    async def test_changed_cart(self):
        await self.pick(index=0)
        self.cart["revision"] += 1
        self.assertEqual((await self.manage("import", 1)).status_code, 409)
        self.assertEqual(self.calls, ["view_cart"])

    async def test_guest_limits(self):
        self.assertEqual((await self.pick(index=2)).status_code, 409)
        self.assertEqual((await self.pick(index=True)).status_code, 422)
        self.assertEqual((await self.pick(index=1, price=0)).status_code, 422)
        for version in range(12):
            self.assertEqual((await self.pick(index=0, version=version)).status_code, 200)
        self.assertEqual((await self.pick(index=0, version=12)).status_code, 409)
        self.assertFalse(self.calls)

    async def test_partial_result_is_explicit(self):
        await self.pick(index=0)
        await self.pick(index=1, version=1)
        self.reject = "D0002"
        self.assertEqual((await self.manage("import", 2)).json(), {"added": 1, "requested": 2})
        self.assertEqual(self.cart["quantities"], {"D0001": 1})

    def test_weather_shortcuts(self):
        for word, value in (("rainy day", "rain"), ("hot weather", "heat"), ("बारिश", "rain")):
            self.assertEqual(occasion(word), value)
            self.assertEqual(discovery_mode(word), "more")
        self.assertIsNone(discovery_mode("rainy day no dairy"))
