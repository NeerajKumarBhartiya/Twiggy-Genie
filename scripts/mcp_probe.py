"""Exercise real HTTP and SDK clients against the disposable commerce database."""

import asyncio
import json
import os
import secrets
from importlib.metadata import version
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import httpx2
import uvicorn
from mcp import Client

from backend.commerce.search import SearchFilters
from backend.genie.mcp_search import search
from backend.genie.planner import MODEL, SearchProposal
from backend.genie.quantity import edit_quantity
from backend.genie.selection import select_dish, shortlist
from backend.genie.shopping import Shopping
from backend.genie.site import app
from backend.genie.swap import choose_swap, offer_swap

BASE = "http://127.0.0.1:8765"


class Bearer(httpx2.Auth):
    def __init__(self, token):
        self.token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = "Bearer " + self.token
        yield request


async def wire_checkout(http):
    """Use JSON-RPC directly to catch discrepancies hidden by SDK adapters."""
    issued = await http.post(
        "/api/eval/token",
        json={
            "city": "Bengaluru",
            "diet": "jain",
            "allergens": ["peanut"],
            "budget": 500,
        },
    )
    assert issued.status_code == 200
    token = issued.json()["token"]
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/json, text/event-stream",
    }
    seq = 0

    async def rpc(method, params):
        nonlocal seq
        seq += 1
        response = await http.post(
            "/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": seq, "method": method, "params": params},
        )
        assert response.status_code == 200, (method, response.status_code)
        assert response.headers.get("cache-control") == "no-store"
        assert token not in response.text
        body = response.json()
        assert (
            body.get("jsonrpc") == "2.0" and body.get("id") == seq and "result" in body
        ), method
        return body["result"]

    protocol = "2025-11-25"
    hello = await rpc(
        "initialize",
        {
            "protocolVersion": protocol,
            "capabilities": {},
            "clientInfo": {"name": "commerce-probe", "version": "1.0"},
        },
    )
    assert hello["protocolVersion"] == protocol and "tools" in hello["capabilities"]
    headers["MCP-Protocol-Version"] = protocol
    ready = await http.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert ready.status_code == 202, ready.status_code
    tools = (await rpc("tools/list", {}))["tools"]
    names = {tool["name"] for tool in tools}
    assert len(names) == len(tools) == 8
    used = set()

    async def call(name, **arguments):
        result = await rpc("tools/call", {"name": name, "arguments": arguments})
        assert not result.get("isError") and "structuredContent" in result, name
        used.add(name)
        return result["structuredContent"]

    found = await call("search_restaurants", max_unit_paise=35000)
    assert found["items"]
    rid = found["items"][0]["restaurant_id"]
    menu = await call("get_menu", restaurant_id=rid, max_unit_paise=35000)
    dish = menu["items"][0]
    assert (
        dish["restaurant_id"] == rid
        and dish["jain_friendly"]
        and "peanut" not in dish["allergens"]
    )
    cart = await call("view_cart")
    assert not cart["quantities"]
    edit = await call(
        "add_to_cart",
        dish_id=dish["id"],
        quantity=1,
        expected_revision=cart["revision"],
    )
    assert edit["ok"] and edit["cart"]["quantities"] == {dish["id"]: 1}
    preview = await call("preview_order", max_total_paise=50000)
    assert (
        preview["status"] == "PREVIEW"
        and preview["quote"]["totals"]["total_paise"] <= 50000
    )
    # The simulated user accepts only the displayed single-item quote.
    lines = [
        line
        for delivery in preview["quote"]["deliveries"]
        for line in delivery["items"]
    ]
    assert (
        len(lines) == 1
        and lines[0]["dish_id"] == dish["id"]
        and lines[0]["quantity"] == 1
    )
    assert lines[0]["unit_paise"] == dish["price_paise"]
    placed = await call(
        "place_order", confirmation_id=preview["confirmation_id"], confirmed=True
    )
    assert placed["status"] == "PLACED" and placed["quote"] == preview["quote"]
    oid = placed["order_id"]
    current = await call("track_order", order_id=oid)
    assert current["ok"] and current["order"]["cancellable"]
    cancelled = await call("cancel_order", order_id=oid)
    assert cancelled["ok"] and cancelled["order"]["status"] == "CANCELLED"
    assert (await call("track_order", order_id=oid)) == cancelled
    assert not (await call("view_cart"))["quantities"]
    assert used == names
    print(
        "PASS: Direct JSON-RPC initialization and all eight tools in one ordering flow"
    )


async def verify_chat(http, token, other):
    path = "/api/genie/chat"
    identity = {"Authorization": "Bearer " + token}
    chat_id = str(uuid4())
    bounds = {"max_total_paise": 50000, "max_eta_minutes": 180}
    initial = {
        "chat": chat_id,
        "action": "search",
        "text": "Jain lunch",
        "limits": bounds,
    }
    for headers in ({}, list(identity.items()) * 2):
        denied = await http.post(path, headers=headers, json=initial)
        assert denied.status_code == 401

    async def send(body):
        response = await http.post(path, headers=identity, json=body, timeout=20)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-store"
        assert all(
            secret not in response.text
            for secret in (token, other, "confirmation_id", "Authorization")
        )
        events = [
            json.loads(line[6:])
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        assert events and "turn" in events[-1], "Missing final chat reply"
        if body.get("stream_text"):
            chunks = [e["text"] for e in events[:-1] if set(e) == {"text"}]
            assert len(chunks) >= 2 and "".join(chunks) == events[-1]["message"]
            assert all(set(e) == {"text"} for e in events[-1-len(chunks):-1])
            events = events[:-1-len(chunks)] + [events[-1]]
        assert all(set(e) == {"label", "tool", "state"} for e in events[:-1])
        return events[-1], [e["tool"] for e in events[:-1] if e["state"] == "started"]

    def follow(reply, text):
        return {"chat": chat_id, "action": "reply", "turn": reply["turn"], "text": text}

    proposal = SearchProposal({"avoid": ["tree_nut"], "max_unit_paise": 35000}, 10, 5)
    with (
        patch.dict(os.environ, {"GROQ_API_KEY": "synthetic"}),
        patch("backend.genie.mcp_search.plan_search", return_value=proposal),
    ):
        shown, tools = await send(initial | {"stream_text": True})
    assert shown["options"] and tools == ["search_restaurants", "view_cart", "get_menu"]
    foreign = await http.post(
        path, headers={"Authorization": "Bearer " + other}, json=follow(shown, "first")
    )
    assert foreign.status_code == 409
    selected, tools = await send(follow(shown, "first"))
    assert selected["cart"]["quantities"] and tools.count("add_to_cart") == 1
    stale, tools = await send(follow(shown, "first"))
    assert not stale["turn"] and not tools
    preview, tools = await send(follow(selected, "checkout"))
    assert preview["quote"] and tools == ["preview_order"]
    declined, tools = await send(follow(preview, "no"))
    assert not declined["order_id"] and "place_order" not in tools
    resume = {"chat": chat_id, "action": "resume", "text": "checkout"}
    restored, tools = await send(resume)
    assert restored["quote"]["limits"] == bounds
    assert tools == ["view_cart", "preview_order"]
    with (
        patch.dict(os.environ, {"GROQ_API_KEY": "synthetic"}),
        patch("backend.genie.mcp_search.plan_search", return_value=proposal),
    ):
        await send({**initial, "limits": {}})
    resumed, _ = await send({**resume, "limits": {"max_total_paise": 90000}})
    assert resumed["quote"]["limits"] == bounds
    for key in bounds:
        denied_preview, tools = await send({**resume, "limits": {key: 0}})
        assert not denied_preview["quote"] and "place_order" not in tools
    print("PASS: Cart limits retained across new search and resume")
    with (
        patch.dict(os.environ, {"GROQ_API_KEY": "synthetic"}),
        patch("backend.genie.mcp_search.plan_search", return_value=proposal),
    ):
        group_menu, _ = await send(initial)
    host = "/api/genie/group/host"
    pick = "/api/genie/group/pick"
    request = {"chat": chat_id, "turn": group_menu["turn"], "action": "create"}
    invitation = await http.post(host, headers=identity, json=request)
    assert invitation.status_code == 200
    code = invitation.json()["code"]
    draft = await http.post(pick, json={"code": code, "index": 0})
    assert draft.status_code == 200 and draft.json()["version"] == 1
    assert token not in draft.text and "confirmation_id" not in draft.text
    review = dict(request, action="import", code=code, version=1)
    assert (await http.post(host, json=review)).status_code == 401
    assert (await http.post(host, headers={"Authorization": "Bearer " + other}, json=review)).status_code == 409
    imported = await http.post(host, headers=identity, json=review, timeout=30)
    assert imported.status_code == 200 and imported.json() == {"added": 1, "requested": 1}
    assert (await http.post(host, headers=identity, json=review)).status_code == 409
    assert (await http.post(pick, json={"code": code})).status_code == 404
    print("PASS: Group guest draft, owner import through MCP and replay rejection")
    assert (await http.post("/api/auth/logout", headers=identity)).status_code == 204
    assert (
        await http.post(path, headers=identity, json=follow(preview, "yes"))
    ).status_code == 401
    print(
        "PASS: Authenticated chat SSE, isolated selection, preview, decline and logout"
    )


async def verify(http):
    async def issue(budget=500):
        response = await http.post(
            "/api/eval/token",
            json={
                "city": "Bengaluru",
                "diet": "jain",
                "allergens": ["peanut"],
                "budget": budget,
            },
        )
        assert response.status_code == 200
        return response.json()["token"]

    a, b = await issue(), await issue()
    await verify_chat(http, await issue(), b)
    assert a != b
    auth = {"Authorization": "Bearer " + a}

    async def denied(headers):
        response = await http.post("/mcp", headers=headers, json={})
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.headers["cache-control"] == "no-store"

    for headers in (
        {},
        {"Authorization": "Bearer invalid"},
        {"Authorization": "Bearer " + secrets.token_urlsafe(32)},
        {"Authorization": "Basic " + a},
        list(auth.items()) * 2,
    ):
        await denied(headers)
    print(
        "PASS: Missing, malformed, unknown, wrong-scheme and duplicate credentials rejected"
    )
    edit = await http.patch(
        "/api/cart",
        headers=auth,
        json={
            "action": "add",
            "dish_id": "D0005",
            "quantity": 1,
            "expected_revision": 0,
        },
    )
    assert edit.status_code == 200
    assert edit.json()["quantities"] == {"D0005": 1}

    async def read(token, quantities):
        response = await http.get(
            "/api/cart", headers={"Authorization": "Bearer " + token}
        )
        assert (
            response.status_code == 200 and response.json()["quantities"] == quantities
        )
        async with Client(BASE + "/mcp", auth=Bearer(token)) as client:
            for _ in range(3):
                result = await client.call_tool("view_cart", {})
                assert result.structured_content == response.json(), (
                    "Unexpected cart owner or contents"
                )
                assert token not in str(result)

    await asyncio.gather(read(a, {"D0005": 1}), read(b, {}))
    print("PASS: Concurrent SDK clients received their own structured cart results")
    await catalogue(http, a)
    async with Client(BASE + "/mcp", auth=Bearer(await issue())) as shopper:
        filters = SearchFilters(
            avoid=["tree_nut"], max_unit_paise=35000, max_eta_minutes=60
        )

        def propose(request):
            function = {
                "name": "search_restaurants",
                "arguments": json.dumps(filters.model_dump(exclude_unset=True)),
            }
            reply = {"tool_calls": [{"type": "function", "function": function}]}
            return httpx.Response(
                200,
                json={
                    "model": MODEL,
                    "choices": [{"finish_reason": "tool_calls", "message": reply}],
                },
            )

        scope = {"chat": "shopping", "session_key": secrets.token_bytes(32)}
        flow = Shopping(shopper, **scope)
        choices = await flow.find(
            "Lunch without tree nuts",
            filters,
            api_key="synthetic",
            transport=httpx.MockTransport(propose),
        )
        assert choices.options and choices.message.endswith("?")
        clarification = await flow.follow("yes", turn=choices.turn, **scope)
        assert clarification.message.endswith("?")
        assert clarification.turn != choices.turn
        assert not (await flow.follow("first", turn=choices.turn, **scope)).turn
        declined_choice = await flow.follow("no", turn=clarification.turn, **scope)
        assert declined_choice.turn != clarification.turn
        assert not (await flow.follow("first", turn=clarification.turn, **scope)).turn
        assert not (await shopper.call_tool("view_cart", {})).structured_content[
            "quantities"
        ]
        print("PASS: Declined and superseded choices left the cart empty")
        clarification = await flow.find(
            "Lunch without tree nuts",
            filters,
            api_key="synthetic",
            transport=httpx.MockTransport(propose),
        )
        # A repeat search may rotate restaurants. Bind the edit to the current list.
        assert clarification.options and clarification.turn != choices.turn
        selected = clarification.options[0]["id"]
        added = await flow.follow("first", turn=clarification.turn, **scope)
        assert added.cart["quantities"] == {selected: 1}
        assert added.cart["names"][selected] == clarification.options[0]["name"]
        doubled = await flow.follow("make it two", turn=added.turn, **scope)
        assert doubled.cart["quantities"] == {selected: 2}
        replay = await flow.follow("make it three", turn=added.turn, **scope)
        assert not replay.turn
        assert (
            await shopper.call_tool("view_cart", {})
        ).structured_content == doubled.cart
        print(
            "PASS: Genie search, clarification, selection, quantity and replay through MCP"
        )

    async with Client(BASE + "/mcp", auth=Bearer(await issue())) as picker:
        constraints = SearchFilters(
            avoid=["tree_nut"], max_unit_paise=35000, max_eta_minutes=60
        )
        response = await picker.call_tool(
            "search_restaurants", constraints.model_dump(exclude_unset=True)
        )
        rid = response.structured_content["items"][0]["restaurant_id"]
        context = {
            "session_key": secrets.token_bytes(32),
            "chat": "demo",
            "turn": "first",
        }
        shown, rows = await shortlist(picker, rid, constraints, **context)
        assert shown and rows
        assert all(
            d["jain_friendly"]
            and not {"peanut", "tree_nut"}.intersection(d["allergens"])
            for d in rows
        )
        assert (await select_dish(picker, shown, "something nice", **context)).endswith(
            "?"
        )
        assert await select_dish(picker, shown, "the first one", **context) == "added"
        assert await select_dish(picker, shown, "first", **context) == "refresh"
        saved = (await picker.call_tool("view_cart", {})).structured_content
        assert saved["quantities"] == {rows[0]["id"]: 1}
        edit = await edit_quantity(
            picker, "make it two", shown_revision=saved["revision"]
        )
        assert edit.status == "updated"
        saved = (await picker.call_tool("view_cart", {})).structured_content
        assert saved["quantities"] == {rows[0]["id"]: 2}
        print(
            "PASS: Genie clarification, selection, replay rejection and quantity update"
        )

    await edits(http, await issue(), b)
    await checkout(await issue(3000), await issue(), await issue(3000), await issue())
    for amount, count in ((3000, 1), (3000, 7), (500, 2)):
        async with Client(BASE + "/mcp", auth=Bearer(await issue(amount))) as buyer:
            seeded = await buyer.call_tool(
                "add_to_cart",
                {"expected_revision": 0, "dish_id": "D0005", "quantity": count},
            )
            assert seeded.structured_content["ok"]
            scope = {"chat": "checkout", "session_key": secrets.token_bytes(32)}
            shopping = Shopping(buyer, **scope)
            saved = await shopping.review_cart("R001", SearchFilters())
            quote = await shopping.follow("checkout", turn=saved.turn, **scope)
            assert quote.quote["totals"]["total_paise"] == 28600 * count
            assert "confirmation_id" not in repr(quote)
            declined = await shopping.follow("no", turn=quote.turn, **scope)
            assert not declined.order_id
            saved = await shopping.review_cart("R001", SearchFilters())
            quote = await shopping.follow("preview order", turn=saved.turn, **scope)
            answer = await shopping.follow("yes", turn=quote.turn, **scope)
            if count > 1:
                assert (
                    not answer.order_id
                    and answer.quote == quote.quote
                    and answer.turn != quote.turn
                )
                assert not (
                    await shopping.follow("yes", turn=quote.turn, **scope)
                ).order_id
                answer = await shopping.follow("haan", turn=answer.turn, **scope)
            assert answer.order_id
            assert not (await shopping.follow("yes", turn=quote.turn, **scope)).order_id
            assert not (await buyer.call_tool("view_cart", {})).structured_content[
                "quantities"
            ]
            if count == 1:
                tracked = await shopping.follow(
                    "order status", turn=answer.turn, **scope
                )
                assert tracked.cancellable and tracked.order_id == answer.order_id
                prompt = await shopping.follow(
                    "cancel order", turn=tracked.turn, **scope
                )
                declined_cancel = await shopping.follow("no", turn=prompt.turn, **scope)
                assert not (
                    await shopping.follow("yes", turn=prompt.turn, **scope)
                ).turn
                again = await shopping.follow(
                    "order cancel karo", turn=declined_cancel.turn, **scope
                )
                assert again.cancellable
                cancelled = await shopping.follow("haan", turn=again.turn, **scope)
                assert cancelled.status == "CANCELLED" and not cancelled.cancellable
                final_status = await shopping.follow(
                    "mera order kahan hai?", turn=cancelled.turn, **scope
                )
                assert final_status.status == "CANCELLED"
                print(
                    "PASS: Genie order tracking, decline, stale reply and confirmed cancellation"
                )
    print("PASS: Genie checkout, decline, second confirmations and replay through MCP")

    logout = await http.post("/api/auth/logout", headers=auth)
    assert logout.status_code == 204
    await denied(auth)
    await read(b, {})
    print("PASS: Logout rejected on MCP while the second user remained active")


async def verify_tools(client):
    listing = await client.list_tools()
    tools = getattr(listing, "tools", listing)
    expected = {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
    assert len(tools) == len(expected) and {tool.name for tool in tools} == expected
    for tool in tools:
        schema = tool.model_dump(mode="json", by_alias=True)
        inputs = schema["inputSchema"]
        assert inputs["type"] == "object" and schema["outputSchema"]["type"] == "object"
        assert {"user_id", "token", "authorization", "session_id"}.isdisjoint(
            inputs.get("properties", {})
        )
        if tool.name == "place_order":
            assert {"confirmation_id", "confirmed"}.issubset(inputs["required"])
        if tool.name in {"track_order", "cancel_order"}:
            assert set(inputs["required"]) == {"order_id"}
    print("PASS: Eight MCP tool names and input/output schema checks")


async def tracking(client, outsider, second, order):
    oid = order["order_id"]

    async def call(connection, name, key=oid):
        response = await connection.call_tool(name, {"order_id": key})
        assert response.structured_content is not None, name
        return response.structured_content

    for name in ("track_order", "cancel_order"):
        denied = await call(outsider, name)
        absent = await call(outsider, name, str(uuid4()))
        assert (
            denied == absent
            and not denied["ok"]
            and denied["reason"] == "order_not_found"
        )
        assert denied.get("order") is None
    state = await call(client, "track_order")
    assert state["ok"]
    current = state["order"]
    assert current["order_id"] == oid and current["quote"] == order["quote"]
    assert current["status"] in {"PLACED", "ACCEPTED"} and current["cancellable"]
    assert current["next_change_at"] and not current.get("cancelled_at")
    assert {
        "user_id",
        "delivery_address",
        "confirmation_digest",
        "session_digest",
    }.isdisjoint(current)
    print("PASS: MCP tracking, quote consistency and cross-account isolation")
    replies = await asyncio.gather(
        call(client, "cancel_order"), call(second, "cancel_order")
    )
    assert sum(r["ok"] for r in replies) == 1
    assert next(r for r in replies if not r["ok"])["reason"] == "already_cancelled"
    stopped = next(r for r in replies if r["ok"])
    result = stopped["order"]
    assert result["status"] == "CANCELLED" and result["cancelled_at"]
    assert not result["cancellable"] and result.get("next_change_at") is None
    assert (await call(client, "cancel_order"))["reason"] == "already_cancelled"
    assert (await call(second, "track_order")) == stopped
    print(
        "PASS: MCP concurrent cancellation, repeat rejection and persistent cancelled state"
    )


async def checkout(token, other, high, budget):
    async def invoke(client, name, **params):
        result = await client.call_tool(name, params)
        data = result.structured_content
        assert data is not None, name
        if name == "place_order":
            assert params["confirmation_id"] not in str(result)
            if "extra_confirmation_id" in params:
                assert params["extra_confirmation_id"] not in str(result)
        return data

    def sdk(key):
        return Client(BASE + "/mcp", auth=Bearer(key))

    async def add(client, qty=1, rev=0):
        reply = await invoke(
            client, "add_to_cart", dish_id="D0005", quantity=qty, expected_revision=rev
        )
        assert reply["ok"]

    async def place(client, preview, confirmed=True, **kwargs):
        return await invoke(
            client,
            "place_order",
            confirmation_id=preview["confirmation_id"],
            confirmed=confirmed,
            **kwargs,
        )

    async with sdk(token) as client, sdk(other) as outsider:
        await verify_tools(client)
        assert (await invoke(client, "preview_order"))["reason"] == "empty_cart"
        await add(client)
        await add(outsider)
        for options, reason in (
            ({"max_total_paise": 28599}, "total_limit_exceeded"),
            ({"max_eta_minutes": 0}, "eta_limit_exceeded"),
        ):
            assert (await invoke(client, "preview_order", **options))[
                "reason"
            ] == reason
        with patch("backend.commerce.preview_store.PREVIEW_SECONDS", -1):
            expired = await invoke(client, "preview_order")
        assert (await place(client, expired))["reason"] == "invalid_confirmation"
        first = await invoke(client, "preview_order", max_total_paise=28600)
        assert first["status"] == "PREVIEW" and first["expires_at"]
        assert first["quote"]["totals"]["total_paise"] == 28600
        assert (await place(client, first, False))["reason"] == "confirmation_required"
        assert (await place(outsider, first))["reason"] == "invalid_confirmation"
        assert (await place(client, {"confirmation_id": secrets.token_urlsafe(32)}))[
            "reason"
        ] == "invalid_confirmation"
        current = await invoke(client, "preview_order")
        assert (await place(client, first))["reason"] == "invalid_confirmation"
        await add(client, rev=1)
        assert (await place(client, current))["reason"] == "stale_confirmation"
        assert (await invoke(client, "view_cart"))["quantities"] == {"D0005": 2}
        print(
            "PASS: MCP checkout limits, declined, expired, foreign, unknown, replaced and stale confirmations"
        )
        fresh = await invoke(client, "preview_order")
        async with sdk(token) as second:
            results = await asyncio.gather(place(client, fresh), place(second, fresh))
        assert sorted(r["status"] for r in results) == ["PLACED", "REJECTED"]
        order = next(r for r in results if r["status"] == "PLACED")
        assert UUID(order["order_id"]).version == 4 and order["quote"] == fresh["quote"]
        assert (await place(client, fresh))["status"] == "REJECTED"
        assert (await invoke(client, "view_cart"))["quantities"] == {}
        assert (await invoke(outsider, "view_cart"))["quantities"] == {"D0005": 1}
        async with sdk(token) as peer:
            await tracking(client, outsider, peer, order)
        path = f"/api/genie/orders/{order['order_id']}/events"
        async with httpx.AsyncClient(base_url=BASE, trust_env=False) as http:
            assert (await http.get(path)).status_code == 401
            for key, event in ((other, "paused"), (token, "status")):
                response = await http.get(path, headers={"Authorization": "Bearer " + key})
                assert response.status_code == 200
                assert response.text.startswith("event: " + event + "\n")
                assert ("CANCELLED" in response.text) == (key == token)
                assert order["order_id"] not in response.text
                assert "quote" not in response.text
        print("PASS: SSE ownership, minimal payload and cancellation")
        print("PASS: MCP single placement, replay rejection and isolated cart clearing")

    for key, qty in ((high, 7), (budget, 2)):
        async with sdk(key) as client:
            await add(client, qty)
            preview = await invoke(client, "preview_order")
            totals = preview["quote"]["totals"]
            assert totals["total_paise"] == 28600 * qty
            assert totals["requires_extra_confirmation"] == (qty == 7)
            assert totals["over_budget"] == (qty == 2)
            pending = await place(client, preview)
            assert pending[
                "status"
            ] == "AWAITING_EXTRA_CONFIRMATION" and not pending.get("order_id")
            extra = pending["extra_confirmation_id"]
            assert extra and extra != preview["confirmation_id"]
            wrong = await place(
                client, preview, extra_confirmation_id=secrets.token_urlsafe(32)
            )
            assert wrong["status"] == "REJECTED"
            assert (await invoke(client, "view_cart"))["quantities"] == {"D0005": qty}
            placed = await place(client, preview, extra_confirmation_id=extra)
            assert placed["status"] == "PLACED" and placed["quote"] == preview["quote"]
            assert (await place(client, preview, extra_confirmation_id=extra))[
                "status"
            ] == "REJECTED"
    print("PASS: MCP separate high-value and saved-budget challenges")


async def edits(http, token, other):
    auth = {"Authorization": "Bearer " + token}

    async def snapshot():
        response = await http.get("/api/cart", headers=auth)
        assert response.status_code == 200
        return response.json()

    async def change(client, rev, **kw):
        result = await client.call_tool("add_to_cart", {"expected_revision": rev, **kw})
        assert result.structured_content is not None, "Missing structured cart result"
        return result.structured_content

    async with Client(BASE + "/mcp", auth=Bearer(token)) as client:
        before = await snapshot()
        assert before["revision"] == 0
        for dish, reason in (
            ("D0301", "restaurant_closed"),
            ("D0010", "allergen_conflict"),
            ("D0002", "diet_conflict"),
            ("D9999", "unknown_dish"),
        ):
            reply = await change(client, 0, dish_id=dish)
            assert reply == {"ok": False, "reason": reason, "cart": None}, reason
            assert await snapshot() == before
        for params in (
            {"action": "clear", "dish_id": "D0005"},
            {"action": "set", "dish_id": "D0005"},
            {"action": "remove", "quantity": 1, "dish_id": "D0005"},
            {},
        ):
            assert (await change(client, 0, **params))["reason"] == "invalid_edit"
        assert await snapshot() == before
        print("PASS: MCP rejected unsafe dishes and invalid edits without cart changes")
        async with Client(BASE + "/mcp", auth=Bearer(token)) as second:
            replies = await asyncio.gather(
                *(change(c, 0, dish_id="D0005") for c in (client, second))
            )
        assert sum(r["ok"] for r in replies) == 1
        assert next(r for r in replies if not r["ok"])["reason"] == "stale_revision"
        current = await snapshot()
        assert current == next(r["cart"] for r in replies if r["ok"])
        assert current["revision"] == 1 and current["quantities"] == {"D0005": 1}
        assert (await change(client, 1, dish_id="D0005", quantity=99))[
            "reason"
        ] == "quantity_limit"
        assert await snapshot() == current
        for rev, params, expected in (
            (1, {"dish_id": "D0005", "action": "set", "quantity": 2}, {"D0005": 2}),
            (2, {"dish_id": "D0005", "action": "remove"}, {}),
            (3, {"dish_id": "D0005", "quantity": 3}, {"D0005": 3}),
            (4, {"action": "clear"}, {}),
        ):
            reply = await change(client, rev, **params)
            assert reply["ok"] and reply["cart"] == await snapshot()
            assert (
                reply["cart"]["revision"] == rev + 1
                and reply["cart"]["quantities"] == expected
            )
        empty = await edit_quantity(client, "make it two", shown_revision=5)
        assert empty.status == "clarify"
        added = await change(client, 5, dish_id="D0005")
        assert added["ok"]
        rev = added["cart"]["revision"]
        edit = await edit_quantity(client, "make it two", shown_revision=rev)
        assert edit.status == "updated"
        saved = await snapshot()
        assert saved["quantities"] == {"D0005": 2}
        stale = await edit_quantity(client, "make it three", shown_revision=rev)
        assert stale.status == "refresh" and await snapshot() == saved
        assert (await change(client, saved["revision"], action="clear"))["ok"]
        print("PASS: Genie quantity edit and stale revision rejection")
        original = await snapshot()
        added = await change(client, original["revision"], dish_id="D0005", quantity=3)
        assert added["ok"]
        previous = await snapshot()
        revision = previous["revision"]
        for candidate, reason in (
            ("D0010", "allergen_conflict"),
            ("D0002", "diet_conflict"),
            ("D0301", "restaurant_closed"),
            ("D9999", "unknown_dish"),
            ("D0005", "invalid_edit"),
        ):
            refused = await change(
                client,
                revision,
                action="swap",
                dish_id="D0005",
                replacement_id=candidate,
            )
            assert refused["ok"] is False and refused["reason"] == reason
            assert await snapshot() == previous
        async with Client(BASE + "/mcp", auth=Bearer(token)) as rival:
            swaps = await asyncio.gather(
                *(
                    change(
                        c, revision, action="swap", dish_id="D0005", replacement_id=d
                    )
                    for c, d in ((client, "D0003"), (rival, "D0013"))
                )
            )
        assert sum(s["ok"] for s in swaps) == 1
        assert next(s for s in swaps if not s["ok"])["reason"] == "stale_revision"
        after = await snapshot()
        assert after == next(s for s in swaps if s["ok"])["cart"]
        assert after["quantities"] in ({"D0003": 3}, {"D0013": 3})
        assert after["revision"] == revision + 1
        assert (await change(client, after["revision"], action="clear"))["ok"]
        print(
            "PASS: Atomic swap, rejected edits preserved cart and one concurrent winner"
        )
        start_cart = await snapshot()
        assert (
            await change(client, start_cart["revision"], dish_id="D0005", quantity=3)
        )["ok"]
        saved_cart = await snapshot()
        swap_context = {
            "session_key": secrets.token_bytes(32),
            "chat": "demo",
            "turn": "replace",
        }
        offer, alternatives = await offer_swap(
            client,
            "R001",
            SearchFilters(dish="Idli", min_spice=2),
            "swap the idli for something less spicy",
            **swap_context,
        )
        assert offer and alternatives
        assert all(
            row["spice_level"] < 2 and row["price_paise"] <= 28600
            for row in alternatives
        )
        assert (await choose_swap(client, offer, "yes", **swap_context)).endswith("?")
        assert await snapshot() == saved_cart
        assert await choose_swap(client, offer, "first", **swap_context) == "swapped"
        changed_cart = await snapshot()
        assert changed_cart["quantities"] == {alternatives[0]["id"]: 3}
        assert changed_cart["revision"] == saved_cart["revision"] + 1
        assert await choose_swap(client, offer, "first", **swap_context) == "refresh"
        assert await snapshot() == changed_cart
        assert (await change(client, changed_cart["revision"], action="clear"))["ok"]
        print("PASS: Genie milder swap, quantity preserved and replay rejected")
        start_swap = await snapshot()
        assert (
            await change(client, start_swap["revision"], dish_id="D0005", quantity=2)
        )["ok"]
        swap_scope = {"session_key": secrets.token_bytes(32), "chat": "resume"}
        shopping = Shopping(client, **swap_scope)
        current_cart = await shopping.review_cart("R001", SearchFilters())
        suggestions = await shopping.follow(
            "kuch kam spicy dikhao", turn=current_cart.turn, **swap_scope
        )
        assert suggestions.options and await snapshot() == current_cart.cart
        replacement = await shopping.follow(
            "first", turn=suggestions.turn, **swap_scope
        )
        assert replacement.cart["quantities"] == {suggestions.options[0]["id"]: 2}
        repeated = await shopping.follow("first", turn=suggestions.turn, **swap_scope)
        assert not repeated.turn and await snapshot() == replacement.cart
        assert (await change(client, replacement.cart["revision"], action="clear"))[
            "ok"
        ]
        print("PASS: Shopping conversation swap and replay through MCP")
        untouched = await http.get(
            "/api/cart", headers={"Authorization": "Bearer " + other}
        )
        assert untouched.status_code == 200 and untouched.json() == before
        print(
            "PASS: MCP concurrent adds, revision checks, quantity limits, set, remove, clear and isolation"
        )


async def catalogue(http, token):
    options = {"max_unit_paise": 35000, "max_eta_minutes": 60, "avoid": ["tree_nut"]}
    expected = []
    while True:
        page = await http.post(
            "/api/commerce/search",
            headers={"Authorization": "Bearer " + token},
            json={**options, "limit": 100, "offset": len(expected)},
        )
        assert page.status_code == 200
        body = page.json()
        expected.extend(body["items"])
        if len(expected) >= body["total"]:
            break
        assert body["items"]
    assert expected and all(
        d["jain_friendly"]
        and d["veg_type"] == "veg"
        and not {"peanut", "tree_nut"}.intersection(d["allergens"])
        and d["price_paise"] <= 35000
        and d["eta_minutes"] <= 60
        for d in expected
    )
    async with Client(BASE + "/mcp", auth=Bearer(token)) as client:

        async def call(name, **params):
            result = await client.call_tool(name, params)
            assert result.structured_content is not None, name
            return result.structured_content

        found = await call("search_restaurants", **options, limit=100)
        # Exercise the planner with synthetic model output and a real MCP client.
        required = SearchFilters(**options)

        def model_response(request):
            assert token.encode() not in request.content
            assert request.headers["authorization"] == "Bearer synthetic"
            function = {"name": "search_restaurants", "arguments": json.dumps(options)}
            call_data = {"type": "function", "function": function}
            return httpx.Response(
                200,
                json={
                    "model": MODEL,
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {"tool_calls": [call_data]},
                        }
                    ],
                },
            )

        before = await call("view_cart")
        proposal, actual = await search(
            client,
            "No tree nuts, at most 350 rupees per dish, within 60 minutes",
            required,
            api_key="synthetic",
            transport=httpx.MockTransport(model_response),
        )
        assert proposal.arguments == options and actual == found and found["items"]
        assert await call("view_cart") == before
        print("PASS: Genie authenticated MCP search, profile parity and unchanged cart")
        ids = {d["restaurant_id"] for d in expected}
        assert found["total"] == len(ids) == len(found["items"])
        assert {r["restaurant_id"] for r in found["items"]} == ids
        for r in found["items"]:
            dishes = [d for d in expected if d["restaurant_id"] == r["restaurant_id"]]
            assert r["matching_dishes"] == len(dishes)
            assert r["min_price_paise"] == min(d["price_paise"] for d in dishes)
            assert r["fastest_eta_minutes"] == min(d["eta_minutes"] for d in dishes)
        first = await call("search_restaurants", **options, limit=1, offset=1)
        assert first["items"] == found["items"][1:2]
        rid = found["items"][0]["restaurant_id"]
        menu = await call("get_menu", restaurant_id=rid, **options, limit=100)
        assert menu["items"] == [d for d in expected if d["restaurant_id"] == rid]
        assert menu["total"] == len(menu["items"])
        assert (
            await call("get_menu", restaurant_id=rid, **options, limit=2, offset=1)
        )["items"] == menu["items"][1:3]
        assert (await call("get_menu", restaurant_id="R999"))["total"] == 0
        assert (await call("search_restaurants", max_unit_paise=0))["total"] == 0
        print(
            "PASS: MCP restaurant grouping, menu parity, dietary filters and pagination"
        )


async def main():
    assert version("mcp") == "2.4.1"
    server = uvicorn.Server(
        uvicorn.Config(
            app, host="127.0.0.1", port=8765, access_log=False, log_level="warning"
        )
    )
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(90):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Startup failed")
                await asyncio.sleep(0.05)
            async with httpx.AsyncClient(base_url=BASE, trust_env=False) as http:
                home = await http.get("/")
                assert home.status_code == 200 and "/ui/app.js" in home.text
                assert (
                    "frame-ancestors 'none'" in home.headers["content-security-policy"]
                )
                for asset, mime in (
                    ("app.js", "text/javascript"),
                    ("style.css", "text/css"),
                    ("bowl.svg", "image/svg+xml"),
                ):
                    resource = await http.get("/ui/" + asset)
                    assert resource.status_code == 200 and resource.content
                    assert resource.headers["content-type"].startswith(mime)
                for private in (".env", "web.py", "unknown.js"):
                    assert (await http.get("/ui/" + private)).status_code == 404
                print("PASS: Genie frontend assets and route boundaries")
                await verify(http)
                await wire_checkout(http)
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 10)


if __name__ == "__main__":
    asyncio.run(main())
