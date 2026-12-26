import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock

from backend.genie.shopping import Reply
from backend.genie.tool_stream import TracedClient, stream_turn


def payload(frame):
    return json.loads(frame.split(b"data: ", 1)[1])


class StreamTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.raw = AsyncMock()
        self.raw.call_tool.return_value = Mock(
            structured_content={"confirmation_id": "sensitive"},
            model_dump=Mock(return_value={}),
        )
        self.client = TracedClient(self.raw)

    async def collect(self, tool):
        async def run():
            await self.client.call_tool(tool, {"token": "sensitive"})
            return Reply("turn", "Done")

        return [frame async for frame in stream_turn(run)]

    async def test_disconnect_during_text(self):
        async def run():
            return Reply("turn", "Select a restaurant for your next meal.")
        stream = stream_turn(run, stream_text=True)
        self.assertTrue((await anext(stream)).startswith(b"event: delta"))
        await stream.aclose()
        with self.assertRaises(StopAsyncIteration):
            await anext(stream)

    async def test_text_before_actions(self):
        message = "दो व्यंजन  ₹300 में मिलेंगे। Choose a dish."
        async def run():
            await self.client.call_tool("get_menu", {})
            return Reply("turn", message, options=({"id": "D0001"},))

        frames = [f async for f in stream_turn(run, stream_text=True)]
        self.assertTrue(all(f.startswith(b"event: tool") for f in frames[:2]))
        chunks = frames[2:-1]
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(f.startswith(b"event: delta") and set(payload(f)) == {"text"}
                            for f in chunks))
        self.assertEqual("".join(payload(f)["text"] for f in chunks), message)
        self.assertEqual(payload(frames[-1])["options"], [{"id": "D0001"}])

    async def test_trace_privacy(self):
        for tool in (
            "view_cart",
            "get_menu",
            "search_restaurants",
            "preview_order",
            "place_order",
            "add_to_cart",
            "track_order",
            "cancel_order",
        ):
            frames = await self.collect(tool)
            self.assertEqual(
                [payload(f)["state"] for f in frames[:-1]], ["started", "completed"]
            )
            self.assertEqual(payload(frames[0])["tool"], tool)
            self.assertNotIn(b"sensitive", b"".join(frames))
            self.assertEqual(payload(frames[-1])["message"], "Done")

    async def test_rejection_and_challenge(self):
        for status, state in (
            ("REJECTED", "rejected"),
            ("AWAITING_EXTRA_CONFIRMATION", "confirmation_required"),
        ):
            self.raw.call_tool.return_value.structured_content = {"status": status}
            frames = await self.collect("place_order")
            self.assertEqual(payload(frames[1])["state"], state)

    async def test_timeout_no_retry(self):
        self.raw.call_tool.side_effect = TimeoutError("sensitive")
        frames = await self.collect("place_order")
        self.assertNotIn(b"sensitive", b"".join(frames))
        self.assertEqual(payload(frames[1])["state"], "failed")
        self.assertTrue(frames[-1].startswith(b"event: error"))
        self.raw.call_tool.assert_awaited_once()

    async def test_unknown(self):
        frames = await self.collect("sensitive")
        self.assertEqual(len(frames), 1)
        self.assertNotIn(b"sensitive", frames[0])
        self.raw.call_tool.assert_not_awaited()

    async def test_parallel(self):
        a, b = await asyncio.gather(
            self.collect("get_menu"), self.collect("track_order")
        )
        self.assertNotIn(b"track_order", b"".join(a))
        self.assertNotIn(b"get_menu", b"".join(b))

    async def test_disconnect(self):
        stopped = asyncio.Event()

        async def wait(*args):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        self.raw.call_tool.side_effect = wait

        async def run():
            await self.client.call_tool("view_cart", {})
            return Reply("turn", "Done")

        stream = stream_turn(run)
        first = await anext(stream)
        self.assertEqual(payload(first)["state"], "started")
        await stream.aclose()
        self.assertTrue(stopped.is_set())

    async def test_frame_injection(self):
        async def run():
            return Reply("turn", "Name\n\nevent: tool\ndata: forged")

        frames = [frame async for frame in stream_turn(run)]
        self.assertEqual(frames[0].count(b"\n\n"), 1)
