import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backend.commerce.lifecycle import rank_choices
from backend.genie.tool_stream import order_events


def response(stage, oid="mine"):
    return {
        "ok": True,
        "order": {
            "status": stage,
            "order_id": oid,
            "next_change_at": "2099-01-01T00:00:00Z",
            "quote": "private",
        },
    }


class LiveTests(unittest.IsolatedAsyncioTestCase):
    async def collect(self, *rows):
        read = AsyncMock(side_effect=rows)
        with patch("backend.genie.tool_stream.asyncio.sleep", new_callable=AsyncMock):
            return [frame async for frame in order_events(read, "mine")]

    async def test_tracking_shares_only_public_timing(self):
        from datetime import UTC, datetime, timedelta

        row = response("PREPARING")
        row["order"].update(quote={"eta_minutes": 24, "items": "private"},
                            placed_at=(datetime.now(UTC) - timedelta(seconds=65)).isoformat())
        active, final = await self.collect(row, response("DELIVERED"))
        self.assertIn(b'"eta_minutes":24', active)
        self.assertIn(b'"demo_seconds":', active)
        for key in (b"private", b"placed_at", b"quote", b"mine"):
            self.assertNotIn(key, active)
        self.assertNotIn(b"demo_seconds", final)

    def test_simulator_boundaries_and_invalid_clock(self):
        from datetime import UTC, datetime, timedelta
        from backend.genie.shopping import order_timing

        now = datetime.now(UTC)
        for elapsed, left in ((-1, None), (0, 180), (45, 135), (120, 60), (179, 1), (180, None)):
            data = {"placed_at": (now - timedelta(seconds=elapsed)).isoformat()}
            self.assertEqual(order_timing(data, now).get("demo_seconds"), left)
        self.assertEqual(order_timing({"placed_at": "invalid"}, now), {})
        self.assertEqual(order_timing({"status": "CANCELLED", "placed_at": now.isoformat()}, now), {})

    async def test_all_stages(self):
        stages = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
        frames = await self.collect(*(response(s) for s in stages))
        self.assertEqual(len(frames), 5)
        for frame, stage in zip(frames, stages):
            self.assertIn(stage.encode(), frame)
            self.assertNotIn(b"private", frame)
            self.assertNotIn(b"mine", frame)

    async def test_heartbeat_and_cancel(self):
        frames = await self.collect(response("PLACED"), response("PLACED"), response("CANCELLED"))
        self.assertEqual(frames[1], b": heartbeat\n\n")
        self.assertIn(b"CANCELLED", frames[-1])

    async def test_refuse_unknown_or_wrong_order(self):
        for row in (response("MISSING"), response("DELIVERED", "other"), {"ok": False}):
            self.assertEqual(await self.collect(row), [b"event: paused\ndata: {}\n\n"])

    async def test_stop_on_regression_or_disconnect(self):
        for row in (response("PLACED"), response("CANCELLED"), TimeoutError()):
            frames = await self.collect(response("PREPARING"), row)
            self.assertIn(b"paused", frames[-1])

    def test_frequency_then_recency(self):
        def quote(*items):
            return SimpleNamespace(deliveries=[SimpleNamespace(
                restaurant_id="R001",
                items=[SimpleNamespace(dish_id=item) for item in items],
            )])

        history = [quote("a", "a", "b"), quote("c", "b"), quote("d")]
        self.assertEqual(rank_choices(history), [("R001", "b"), ("R001", "a"), ("R001", "c")])
