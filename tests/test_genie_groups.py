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
from backend.genie.quantity import cart_command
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
        elif name == "preview_order":
            self.assertEqual(args, {"max_total_paise": 50000, "max_eta_minutes": 35})
            total = sum(self.cart["quantities"].values()) * 10000
            data = dict(status="PREVIEW", confirmation_id="private-preview",
                        expires_at="2099-01-01T00:00:00Z",
                        quote=dict(revision=self.cart["revision"], limits=args,
                                   deliveries=[], eta_minutes=20,
                                   totals=dict(subtotal_paise=total, total_paise=total,
                                               fees_paise=0, over_budget=False,
                                               requires_extra_confirmation=False)))
        else:
            self.assertEqual(name, "add_to_cart")
            self.assertEqual(args["expected_revision"], self.cart["revision"])
            data = {"ok": args["dish_id"] != self.reject}
            if data["ok"]:
                items = self.cart["quantities"].copy()
                if args["action"] == "swap":
                    items[args["replacement_id"]] = items.pop(args["dish_id"])
                else:
                    items[args["dish_id"]] = args["quantity"]
                self.cart = dict(self.cart, quantities=items,
                                 names={r["id"]: r["name"] for r in self.menu if r["id"] in items})
                data["cart"] = self.cart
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

    async def imported(self):
        self.menu[0].update(name="Dal Makhani")
        self.menu[1].update(name="Paneer Butter Masala", spice_level=4)
        self.menu.append(dict(self.menu[0], id="D0003", name="Jeera Rice"))
        await self.pick(index=0)
        await self.pick(index=1, version=1)
        self.assertEqual((await self.manage("import", 2)).json()["added"], 2)
        self.ctx = dict(session_key=b"owner", chat=self.host["chat"])
        return self.state.shopping

    async def test_import_quantity_then_milder_swap(self):
        shop = await self.imported()
        ask = await shop.cart_request(cart_command("Make it two"), 2)
        self.assertIn("Which dish", ask.message)
        changed = await shop.follow("Paneer Butter Masala", turn=ask.turn, **self.ctx)
        self.assertEqual(changed.cart["quantities"], {"D0001": 1, "D0002": 2})
        offer = await shop.follow("Swap the paneer for something less spicy",
                                  turn=changed.turn, displayed_revision=3, **self.ctx)
        self.assertEqual([r["id"] for r in offer.options], ["D0003"])
        self.assertEqual(self.calls.count("add_to_cart"), 3)
        result = await shop.follow("first", turn=offer.turn, **self.ctx)
        self.assertEqual(result.cart["quantities"], {"D0001": 1, "D0003": 2})
        self.assertEqual(result.quote["revision"], 4)
        await shop.follow("first", turn=offer.turn, **self.ctx)
        self.assertEqual(self.calls.count("add_to_cart"), 4)
        self.assertNotIn("place_order", self.calls)

    async def test_group_swap_rechecks_revision_and_menu(self):
        shop = await self.imported()
        text = "Make paneer milder"
        self.assertTrue(shop.group_swap_requested(text))
        self.assertFalse(shop.group_swap_requested("Don't make paneer milder"))
        self.assertFalse((await shop.group_swap(text, 1)).options)
        offer = await shop.group_swap(text, 2)
        self.assertTrue(offer.options)
        self.menu[-1]["spice_level"] = 5
        await shop.follow("first", turn=offer.turn, **self.ctx)
        self.assertEqual(self.calls.count("add_to_cart"), 2)

    async def test_group_swap_replaces_checkout_turn(self):
        shop = await self.imported()
        preview = await shop.resume_checkout(CheckoutLimits())
        offer = await shop.follow("Make paneer milder", turn=preview.turn, **self.ctx)
        self.assertTrue(offer.options)
        await shop.follow("yes", turn=preview.turn, **self.ctx)
        await shop.follow("no", turn=offer.turn, **self.ctx)
        self.assertNotIn("place_order", self.calls)
        self.assertEqual(self.calls.count("add_to_cart"), 2)
