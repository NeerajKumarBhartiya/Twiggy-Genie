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


def verify(url, evaluator=False):
    base = url.rstrip("/")
    require(
        re.fullmatch(r"https://[a-z0-9-]+\.onrender\.com|http://127\.0\.0\.1:[0-9]+", base),
        "Use the assigned Render HTTPS origin or a loopback port",
    )
    opener = build_opener(Direct())

    def request(path, body=None, headers=None, expected=200):
        data = None if body is None else json.dumps(body).encode()
        req = Request(base + path, data=data, headers=headers or {})
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            response = opener.open(req, timeout=90)
        except HTTPError as exc:
            response = exc
        with response:
            require(response.status == expected, f"{path} HTTP {response.status}")
            return response.read()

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
        cart = rpc(3, "tools/call", {"name": "view_cart", "arguments": {}})
        require(cart["structuredContent"]["quantities"] == {}, "new cart")
        search = rpc(4, "tools/call", {"name": "search_restaurants", "arguments": {}})
        require(search["structuredContent"]["items"], "catalogue search")
    finally:
        request("/api/auth/logout", {}, headers, 204)
    request("/mcp", {}, headers, 401)
    print("PASS: fresh evaluator, eight MCP tools listed, empty cart, search and logout")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--evaluator", action="store_true", help="Create a synthetic evaluator account")
    args = parser.parse_args()
    verify(args.url, args.evaluator)
