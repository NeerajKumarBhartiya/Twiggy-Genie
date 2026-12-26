"""Stream public MCP progress events for one Genie turn."""

import asyncio
import json
from contextvars import ContextVar
from dataclasses import asdict

from backend.genie.shopping import Reply, order_timing

_LABELS = {
    "search_restaurants": "Finding restaurants",
    "get_menu": "Checking the menu",
    "view_cart": "Reading your cart",
    "add_to_cart": "Updating your cart",
    "preview_order": "Checking prices and delivery time",
    "place_order": "Submitting your confirmation",
    "track_order": "Checking order status",
    "cancel_order": "Requesting cancellation",
}
_events: ContextVar[asyncio.Queue | None] = ContextVar("genie_events", default=None)


def _frame(event, data):
    payload = json.dumps(
        data, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    )
    return f"event: {event}\ndata: {payload}\n\n".encode()


class TracedClient:
    """Wrap an authenticated client. Never copy tool inputs or results into traces."""

    def __init__(self, client):
        self._client = client

    async def call_tool(self, name, arguments):
        if name not in _LABELS:
            raise ValueError("Unknown commerce tool")
        queue = _events.get()
        public = {"tool": name, "label": _LABELS[name]}
        if queue is not None:
            await queue.put(_frame("tool", public | {"state": "started"}))
        try:
            result = await self._client.call_tool(name, arguments)
            data = result.structured_content
            if result.model_dump(by_alias=True).get("isError") or not isinstance(
                data, dict
            ):
                state = "failed"
            elif data.get("ok") is False or data.get("status") == "REJECTED":
                state = "rejected"
            elif data.get("status") == "AWAITING_EXTRA_CONFIRMATION":
                state = "confirmation_required"
            else:
                state = "completed"
        except Exception:
            if queue is not None:
                await queue.put(_frame("tool", public | {"state": "failed"}))
            raise
        if queue is not None:
            await queue.put(_frame("tool", public | {"state": state}))
        return result


async def stream_turn(run, *, stream_text=False):
    """Run one async reply factory. Close the generator on disconnect."""
    queue = asyncio.Queue(maxsize=16)

    async def produce():
        token = _events.set(queue)
        try:
            (outcome,) = await asyncio.gather(run(), return_exceptions=True)
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
            reply = outcome
            if not isinstance(reply, Reply):
                raise TypeError("Expected a shopping reply")
            final = _frame("reply", asdict(reply))
            # Serialize the entire validated reply before exposing any text.
            if stream_text:
                words = reply.message.split(" ")
                stride = max(2, (len(words) + 11) // 12)
                for start in range(0, len(words), stride):
                    part = " ".join(words[start:start + stride])
                    if start:
                        part = " " + part
                    await queue.put(_frame("delta", {"text": part}))
                    if start + stride < len(words):
                        await asyncio.sleep(0.035)
        except (RuntimeError, TypeError, ValueError, OverflowError):
            final = _frame(
                "error",
                {
                    "message": "Unable to verify the result. Check your cart or orders before retrying."
                },
            )
        finally:
            _events.reset(token)
        await queue.put(final)

    task = asyncio.create_task(produce())
    try:
        while True:
            try:
                async with asyncio.timeout(15):
                    frame = await queue.get()
            except TimeoutError:
                if task.done():
                    break
                yield b": keep-alive\n\n"
                continue
            yield frame
            if frame.startswith((b"event: reply\n", b"event: error\n")):
                break
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def order_events(read, order_id):
    """Push only verified status changes. Never send the private order snapshot."""
    from datetime import UTC, datetime

    stages = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
    last = None
    try:
        async with asyncio.timeout(240):
            while True:
                async with asyncio.timeout(15):
                    data = await read()
                order = data.get("order") or {}
                stage = order.get("status")
                if data.get("ok") is not True or order.get("order_id") != order_id:
                    raise ValueError
                if stage == "CANCELLED":
                    if last not in (None, "PLACED", "ACCEPTED"):
                        raise ValueError
                elif stage not in stages or (
                    last and stages.index(stage) < stages.index(last)
                ):
                    raise ValueError
                if stage != last:
                    yield _frame("status", {"status": stage, **order_timing(order, datetime.now(UTC))})
                    last = stage
                else:
                    yield b": heartbeat\n\n"
                if stage in ("CANCELLED", "DELIVERED"):
                    return
                change = datetime.fromisoformat(order["next_change_at"])
                delay = (change - datetime.now(UTC)).total_seconds()
                await asyncio.sleep(max(2, min(15, delay + 0.3)))
    except Exception:
        # A dropped stream must never cause a placement or cancellation retry.
        yield _frame("paused", {})
