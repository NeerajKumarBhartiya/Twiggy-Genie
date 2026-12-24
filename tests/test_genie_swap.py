import unittest
from unittest.mock import AsyncMock, Mock

from backend.commerce.search import SearchFilters
from backend.genie.swap import choose_swap, offer_swap


def response(data):
    result = Mock(structured_content=data)
    result.model_dump.return_value = {"isError": False}
    return result


class SwapTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = AsyncMock()
        self.ctx = {"session_key": b"private", "chat": "a", "turn": "b"}
        self.cart = {"revision": 7, "quantities": {"A": 2}}
        self.old = {
            "restaurant_id": "R001",
            "id": "A",
            "name": "Paneer Tikka",
            "price_paise": 25000,
            "spice_level": 3,
        }
        self.new = self.old | {"id": "B", "name": "Idli", "spice_level": 1}
        self.rows = [
            self.old,
            self.new,
            self.new | {"id": "C", "price_paise": 25001},
            self.old | {"id": "D"},
        ]
        self.filters = SearchFilters(
            dish="paneer", min_spice=3, avoid=["peanut"], max_eta_minutes=30
        )
        self.status = {"ok": True}
        self.client.call_tool.side_effect = self.reply

    def reply(self, tool, args):
        return response(
            {
                "view_cart": self.cart,
                "get_menu": {"items": self.rows},
                "add_to_cart": self.status,
            }[tool]
        )

    async def offer(self, text="Swap the paneer for something less spicy"):
        return await offer_swap(self.client, "R001", self.filters, text, **self.ctx)

    async def test_swap(self):
        shown, rows = await self.offer()
        self.assertEqual(rows, [self.new])
        self.assertEqual(shown.filters.avoid, ["peanut"])
        self.assertEqual(shown.filters.max_eta_minutes, 30)
        self.assertEqual(self.filters.min_spice, 3)
        self.assertEqual(
            await choose_swap(self.client, shown, "first", **self.ctx), "swapped"
        )
        self.client.call_tool.assert_awaited_with(
            "add_to_cart",
            {
                "action": "swap",
                "dish_id": "A",
                "replacement_id": "B",
                "expected_revision": 7,
            },
        )

    async def test_ambiguous(self):
        self.cart["quantities"]["D"] = 1
        self.assertEqual(await self.offer(), (None, []))

    async def test_no_match(self):
        for text in (
            "yes",
            "swap rice for something milder",
            "swap paneer for something milder and order",
        ):
            self.assertEqual(await self.offer(text), (None, []))
        self.rows.remove(self.new)
        self.assertEqual(await self.offer(), (None, []))

    async def test_binding(self):
        shown, _ = await self.offer()
        self.client.call_tool.reset_mock()
        for change in ({"chat": "x"}, {"turn": "x"}, {"session_key": b"x"}):
            self.assertEqual(
                await choose_swap(self.client, shown, "first", **(self.ctx | change)),
                "refresh",
            )
        for text in ("yes", "first and order", "add the first one", "second"):
            self.assertTrue(
                (await choose_swap(self.client, shown, text, **self.ctx)).endswith("?")
            )
        self.client.call_tool.assert_not_awaited()

    async def test_changed(self):
        shown, _ = await self.offer()
        for change in ({"price_paise": 20000}, {"spice_level": 3}, {"name": "Other"}):
            self.rows[1] = self.new | change
            self.assertEqual(
                await choose_swap(self.client, shown, "1", **self.ctx), "refresh"
            )
        self.rows[1] = self.new
        self.cart["revision"] = 8
        self.assertEqual(
            await choose_swap(self.client, shown, "1", **self.ctx), "refresh"
        )
        self.assertFalse(
            any(
                c.args[0] == "add_to_cart"
                for c in self.client.call_tool.await_args_list
            )
        )

    async def test_race(self):
        shown, _ = await self.offer()
        self.status = {"ok": False, "reason": "stale_revision"}
        self.assertEqual(
            await choose_swap(self.client, shown, "1", **self.ctx), "refresh"
        )
