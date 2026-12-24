import unittest
from unittest.mock import AsyncMock

from backend.genie.quantity import edit_quantity, quantity


class Response:
    def __init__(self, data):
        self.structured_content = data

    def model_dump(self, **kwargs):
        return {"isError": False}


class QuantityTests(unittest.IsolatedAsyncioTestCase):
    def test_phrases(self):
        for text, expected in (
            ("Make it two", 2),
            ("please make that 3!", 3),
            ("set quantity to 99", 99),
        ):
            self.assertEqual(quantity(text), expected)

    async def test_mixed_or_invalid(self):
        client = AsyncMock()
        for text in (
            "yes",
            "make it two and order",
            "make it 0",
            "make it 100",
            "make it two?",
            "make it -1",
        ):
            result = await edit_quantity(client, text, shown_revision=1)
            self.assertEqual(result.status, "clarify")
        client.call_tool.assert_not_awaited()

    async def test_no_context(self):
        client = AsyncMock()
        result = await edit_quantity(client, "make it two", shown_revision=None)
        self.assertEqual(result.status, "refresh")
        client.call_tool.assert_not_awaited()

    async def test_no_write(self):
        for items, rev, expected in (
            ({}, 1, "clarify"),
            ({"D0001": 1, "D0002": 1}, 1, "clarify"),
            ({"D0001": 2}, 1, "unchanged"),
            ({"D0001": 1}, 2, "refresh"),
        ):
            client = AsyncMock()
            client.call_tool.return_value = Response(
                {"revision": rev, "quantities": items}
            )
            result = await edit_quantity(client, "make it two", shown_revision=1)
            self.assertEqual(result.status, expected)
            client.call_tool.assert_awaited_once_with("view_cart", {})

    async def test_concurrent_change(self):
        client = AsyncMock()
        client.call_tool.side_effect = [
            Response({"revision": 1, "quantities": {"D0001": 1}}),
            Response({"ok": False, "reason": "stale_revision"}),
        ]
        result = await edit_quantity(client, "make it two", shown_revision=1)
        self.assertEqual(result.status, "refresh")
        self.assertEqual(client.call_tool.await_count, 2)

    async def test_set(self):
        client = AsyncMock()
        client.call_tool.side_effect = [
            Response({"revision": 1, "quantities": {"D0001": 1}}),
            Response({"ok": True, "cart": {"revision": 2, "quantities": {"D0001": 2}}}),
        ]
        result = await edit_quantity(client, "make it two", shown_revision=1)
        self.assertEqual(result.status, "updated")
        client.call_tool.assert_awaited_with(
            "add_to_cart",
            {
                "action": "set",
                "dish_id": "D0001",
                "quantity": 2,
                "expected_revision": 1,
            },
        )
