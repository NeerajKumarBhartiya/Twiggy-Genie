"""Read-only service checks by default. --evaluator creates one test profile."""

import argparse
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class Direct(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def require(ok, label):
    if not ok:
        raise SystemExit("FAIL: " + label)


def simulated_order(rpc, search, cart):
    """One bounded evaluator-only order. Never retry a write."""
    seq = 4

    def call(name, **arguments):
        nonlocal seq
        seq += 1
        result = rpc(seq, "tools/call", {"name": name, "arguments": arguments})
        require(not result.get("isError") and "structuredContent" in result, name)
        return result["structuredContent"]

    rid = search["items"][0]["restaurant_id"]
    menu = call("get_menu", restaurant_id=rid, max_unit_paise=35000)
    require(menu["items"], "no affordable menu item")
    dish = menu["items"][0]
    require(dish["restaurant_id"] == rid and dish["veg_type"] == "veg"
            and dish["jain_friendly"] and "peanut" not in dish["allergens"], "profile mismatch")
    edit = call("add_to_cart", dish_id=dish["id"], quantity=1, expected_revision=cart["revision"])
    require(edit["ok"] and edit["cart"]["quantities"] == {dish["id"]: 1}, "cart edit")
    preview = call("preview_order", max_total_paise=50000)
    require(preview["status"] == "PREVIEW", "preview")
    quote = preview["quote"]
    lines = [line for delivery in quote["deliveries"] for line in delivery["items"]]
    require(len(lines) == 1 and lines[0]["dish_id"] == dish["id"]
            and lines[0]["quantity"] == 1 and lines[0]["unit_paise"] == dish["price_paise"]
            and quote["totals"]["total_paise"] <= 50000, "unexpected quote")
    order = call("place_order", confirmation_id=preview["confirmation_id"], confirmed=True)
    require(order["status"] == "PLACED" and order["quote"] == quote, "simulated placement")
    oid = order["order_id"]
    status = call("track_order", order_id=oid)
    require(status["ok"] and status["order"]["cancellable"], "cancellation window")
    cancelled = call("cancel_order", order_id=oid)
    require(cancelled["ok"] and cancelled["order"]["status"] == "CANCELLED", "cancellation")
    require(call("track_order", order_id=oid)["order"]["status"] == "CANCELLED", "final state")
    require(not call("view_cart")["quantities"], "cart cleared")
    print("PASS: all eight MCP tools, reviewed synthetic quote, tracking and cancellation")


def verify(url, evaluator=False, simulate=False):
    base = url.rstrip("/")
    require(
        re.fullmatch(r"https://[a-z0-9-]+\.onrender\.com|http://127\.0\.0\.1:[0-9]+", base),
        "Use the assigned Render HTTPS origin or a loopback port",
    )
    if simulate:
        require(evaluator and (base == "https://twiggy-genie-04an.onrender.com"
                or base.startswith("http://127.0.0.1:")), "Expected Twiggy demo and --evaluator")
    opener = build_opener(Direct())

    def request(path, body=None, headers=None, expected=200):
        data = None if body is None else json.dumps(body).encode()
        req = Request(base + path, data=data, headers=headers or {})
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for attempt in range(3):
            try:
                response = opener.open(req, timeout=90)
            except HTTPError as exc:
                response = exc
            with response:
                if data is None and response.status in (502, 503, 504) and attempt < 2:
                    print(f"Temporary HTTP {response.status} on {path}. Retrying read.")
                else:
                    require(response.status == expected, f"{path} HTTP {response.status}")
                    return response.read()
            time.sleep(2 ** attempt)

    for attempt in range(30):
        try:
            health = request("/healthz")
        except URLError:
            if attempt == 29 or base.startswith("https"):
                raise SystemExit("Health endpoint unreachable") from None
            time.sleep(0.5)
        else:
            require(json.loads(health)["status"] == "ok", "health response")
            break
    require(b"/ui/app.js" in request("/"), "homepage")
    for asset in ("app.js", "style.css", "bowl.svg"):
        require(request("/ui/" + asset), asset)
    request("/mcp", {}, expected=401)
    print("PASS: health, homepage, three assets and MCP authentication boundary")
    if not evaluator:
        return

    profile = {"city": "Bengaluru", "diet": "jain", "allergens": ["peanut"], "budget": 500}
    token = json.loads(request("/api/eval/token", profile))["token"]
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}
    protocol = "2025-11-25"

    def rpc(seq, method, params):
        data = {"jsonrpc": "2.0", "id": seq, "method": method, "params": params}
        result = json.loads(request("/mcp", data, headers))
        require(result.get("id") == seq and "result" in result, method)
        return result["result"]

    try:
        hello = rpc(1, "initialize", {
            "protocolVersion": protocol, "capabilities": {},
            "clientInfo": {"name": "twiggy-check", "version": "1"},
        })
        require(hello["protocolVersion"] == protocol, "protocol")
        headers["MCP-Protocol-Version"] = protocol
        request("/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}, headers, 202)
        tools = rpc(2, "tools/list", {})["tools"]
        names = {"search_restaurants", "get_menu", "add_to_cart", "view_cart",
                 "preview_order", "place_order", "track_order", "cancel_order"}
        require(len(tools) == 8 and {t["name"] for t in tools} == names, "tool list")
        require(all(t.get("inputSchema") and t.get("outputSchema") for t in tools), "MCP schemas")
        cart = rpc(3, "tools/call", {"name": "view_cart", "arguments": {}})
        require(cart["structuredContent"]["quantities"] == {}, "new cart")
        search = rpc(4, "tools/call", {"name": "search_restaurants", "arguments": {"max_unit_paise": 35000}})
        require(search["structuredContent"]["items"], "catalogue search")
        if simulate:
            simulated_order(rpc, search["structuredContent"], cart["structuredContent"])
    finally:
        request("/api/auth/logout", {}, headers, 204)
    request("/mcp", {}, headers, 401)
    print("PASS: fresh evaluator, eight MCP tools listed, empty cart, search and logout")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--evaluator", action="store_true", help="Create a synthetic evaluator account")
    parser.add_argument("--simulate-order", action="store_true",
                        help="Check a demo order and cancel it using a fresh evaluator account")
    args = parser.parse_args()
    verify(args.url, args.evaluator, args.simulate_order)
