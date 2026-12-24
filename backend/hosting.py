"""Optional one-worker safeguards for the public demo."""
import os
import time
from collections import deque
from threading import Lock
from urllib.parse import urlsplit

from fastapi import HTTPException
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse


class Window:
    def __init__(self, maximum, seconds=60):
        self.maximum = maximum
        self.seconds = seconds
        self.times = deque()
        self.lock = Lock()

    def allow(self):
        if not self.maximum:
            return True
        now = time.monotonic()
        with self.lock:
            while self.times and now - self.times[0] >= self.seconds:
                self.times.popleft()
            if len(self.times) >= self.maximum:
                return False
            self.times.append(now)
            return True


def limit(name):
    value = int(os.getenv(name, "0"))
    if value < 0:
        raise RuntimeError(f"{name} must be nonnegative")
    return value


minute = Window(limit("LLM_CALLS_PER_MINUTE"))
daily = Window(limit("LLM_CALLS_PER_DAY"), 86400)


def guard_model_call():
    if not minute.allow() or not daily.allow():
        raise HTTPException(status_code=429, detail="Demo model quota reached. Try later.")


class AccountLimit:
    def __init__(self, app, maximum):
        self.app = app
        self.window = Window(maximum)

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and scope["method"] == "POST"
                and scope["path"].rstrip("/") in {"/api/auth/login", "/api/auth/signup", "/api/eval/token"}
                and not self.window.allow()):
            return await JSONResponse({"detail": "Too many account requests. Try later."},
                                      status_code=429, headers={"Retry-After": "60"})(scope, receive, send)
        await self.app(scope, receive, send)


def configure(app):
    maximum = limit("ACCOUNT_REQUESTS_PER_MINUTE")
    if maximum:
        app.add_middleware(AccountLimit, maximum=maximum)
    origin = os.getenv("FRONTEND_ORIGIN", "").strip()
    if not origin:
        return
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or "*" in origin
            or origin != "https://" + parsed.hostname):
        raise RuntimeError("FRONTEND_ORIGIN must be one exact HTTPS origin with no path")
    app.add_middleware(CORSMiddleware, allow_origins=[origin],
                       allow_headers=["Authorization", "Content-Type"],
                       allow_methods=["GET", "POST", "PATCH", "DELETE"])


def mcp_security():
    """Preserve SDK rebinding protection and admit the deployed service by exact name."""
    import re
    from mcp.server.transport_security import TransportSecuritySettings

    host = (os.getenv("MCP_PUBLIC_HOST") or os.getenv("RENDER_EXTERNAL_HOSTNAME") or "").strip().lower()
    if not host:
        return None  # SDK localhost defaults
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:[.][a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+", host):
        raise RuntimeError("MCP_PUBLIC_HOST must be a single hostname without scheme, port or path")
    local = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    return TransportSecuritySettings(
        allowed_hosts=[*local, host, host + ":443"],
        allowed_origins=["http://" + entry for entry in local] + ["https://" + host],
    )
