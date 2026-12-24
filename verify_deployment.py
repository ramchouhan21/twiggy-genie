"""Verify a Twiggy origin and an optional separate web frontend. Creates a fresh eval user."""
import argparse
import asyncio
import logging
import re
from urllib.parse import urlsplit

import httpx2
from mcp import Client

TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart",
         "preview_order", "place_order", "track_order", "cancel_order"}


class Bearer(httpx2.Auth):
    def __init__(self, token, host):
        self.token, self.host = token, host

    def auth_flow(self, request):
        if str(request.url).split("/mcp")[0] != self.host:
            raise ValueError("Unexpected endpoint")
        request.headers["Authorization"] = f"Bearer {self.token}"
        yield request


def origin(value):
    u = urlsplit(value)
    if (u.scheme != "https" and not (u.scheme == "http" and u.hostname in {"localhost", "127.0.0.1"})):
        raise ValueError("Use HTTPS or a local test server")
    if not u.hostname or u.username or u.password or u.path not in ("", "/") or u.query or u.fragment:
        raise ValueError("Pass an origin without credentials or paths")
    return value.rstrip("/")


def require(condition, description):
    if not condition:
        raise RuntimeError(description)
    print("PASS", description)


async def verify(api, frontend):
    async with httpx2.AsyncClient(timeout=100) as http:
        health = await http.get(api + "/health")
        require(health.status_code == 200 and health.json()["database"] == "connected", "database health")
        html = await http.get(frontend + "/")
        script = re.search(r'src="(/assets/[^"]+\.js)"', html.text)
        require(html.status_code == 200 and "Twiggy Genie" in html.text and script, "frontend shell")
        bundle = await http.get(frontend + script.group(1))
        require(bundle.status_code == 200 and "javascript" in bundle.headers.get("content-type", ""), "frontend JS")
        if api != frontend:
            require(api in bundle.text, "frontend targets selected API")
            cors = await http.options(api + "/api/chat", headers={
                "Origin": frontend, "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type"})
            require(cors.headers.get("access-control-allow-origin") == frontend, "CORS allowlist")
        require((await http.get(api + "/mcp")).status_code == 401, "anonymous MCP rejected")
        token = await http.post(api + "/api/eval/token", json={
            "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500})
        require(token.status_code == 200 and set(token.json()) == {"token"}, "isolated eval token contract")
        auth = Bearer(token.json()["token"], api)
    async with Client(api + "/mcp", auth=auth) as client:
        tools = (await client.list_tools()).tools
        require({t.name for t in tools} == TOOLS and all(t.output_schema for t in tools), "eight typed tools")
        cart = await client.call_tool("view_cart", {})
        require(not cart.is_error and cart.structured_content["items"] == [], "fresh authenticated cart")
        menu = await client.call_tool("get_menu", {"restaurant_id": "R001"})
        require(not menu.is_error and any(x["id"] == "D0001" for x in menu.structured_content["dishes"]), "seeded menu")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("api", type=origin)
    parser.add_argument("--frontend", type=origin)
    args = parser.parse_args()
    logging.disable(logging.ERROR)
    try:
        asyncio.run(verify(args.api, args.frontend or args.api))
    except Exception as exc:
        raise SystemExit(f"Verification stopped ({type(exc).__name__}). Inspect the last passed step.")
