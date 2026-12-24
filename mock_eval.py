"""Local evaluation only. Never imported by the production app."""
import json
import os
import socket
import sys
import threading
import time
import uuid
from pathlib import Path


class ScriptedProvider:
    """Rule-based tool selection. No access to expected results or database."""

    async def complete(self, messages, tools):
        def call(name, **kwargs):
            return {"tool_calls": [{"id": uuid.uuid4().hex, "type": "function",
                                    "function": {"name": name, "arguments": json.dumps(kwargs)}}]}, {}

        def say(text):
            return {"content": text}, {}

        text = next(m["content"].lower() for m in reversed(messages) if m["role"] == "user")
        if messages[-1]["role"] == "user":
            if text in {"something nice", "make it two"}:
                return say("Which dish would you like?")
            filters = {}
            for name in ("chicken biryani", "paneer biryani", "egg fried rice", "prawn curry"):
                if name in text:
                    filters["dish_name"] = name
            if "spicy" in text:
                filters.update(spice_level=4, max_eta_minutes=30, max_price=299)
            if "dessert" in text:
                filters.update(max_price=149, dish_name="gulab jamun")
            if "dinner" in text:
                filters.update(max_price=349)
            if "chinese" in text:
                filters.update(cuisine="Chinese")
            return call("search_restaurants", **filters)

        last = messages[-1]
        result = json.loads(last["content"].split(": ", 1)[1])
        if result["is_error"]:
            return say("Unable to add that quantity. Check the budget or choose an alternative.")
        if last["name"] == "add_to_cart":
            return call("preview_order")
        restaurants = result["structured_content"]["results"]
        if "spice house" in text:
            restaurants = [r for r in restaurants if r["name"].lower() == "spice house 7"]
            if not restaurants:
                return say("Spice House 7 not found in these results. Which restaurant did you mean?")
        choices = [d for r in restaurants for d in r["dishes"]]
        if not choices:
            return say("No safe match. Would you like an alternative?")
        choice = min(choices, key=lambda d: d["price"])
        if "chinese" in text:
            return say("One available alternative is " + choice["name"])
        quantity = 10 if "10 paneer" in text else 2 if "for two" in text else 1
        return call("add_to_cart", dish_id=choice["id"], quantity=quantity)


def run_mock(run):
    import uvicorn
    import logging
    logging.disable(logging.ERROR)
    sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))
    from main import app
    from genie import get_llm_provider

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        os.environ["MCP_SERVER_URL"] = f"http://127.0.0.1:{port}/mcp"
        app.dependency_overrides[get_llm_provider] = ScriptedProvider
        server = uvicorn.Server(uvicorn.Config(app, log_level="critical", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    return run(port)
                time.sleep(.1)
            raise RuntimeError("Local mock evaluation server failed to start")
        finally:
            server.should_exit = True
            thread.join(10)
            app.dependency_overrides.pop(get_llm_provider, None)
