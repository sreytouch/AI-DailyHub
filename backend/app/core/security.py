"""Origin checks, bounded request bodies, auth throttling, and safe request logs."""

import asyncio
import hashlib
import json
import logging
import time
from uuid import uuid4

from fastapi import HTTPException
from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from app.core.config import get_settings

logger = logging.getLogger("dailyhub.requests")


class AuthLimiter:
    def __init__(self):
        self.settings = get_settings()
        self.redis = Redis.from_url(
            self.settings.redis_url, socket_connect_timeout=1, socket_timeout=1
        )
        self.local: dict[str, tuple[int, int]] = {}
        self.lock = asyncio.Lock()

    async def allow(self, identity: str) -> bool:
        minute = int(time.time() // 60)
        key = f"dailyhub:auth:{hashlib.sha256(identity.encode()).hexdigest()}:{minute}"
        if self.settings.environment != "test":
            try:
                async with self.redis.pipeline(transaction=True) as pipeline:
                    pipeline.incr(key)
                    pipeline.expire(key, 120)
                    count, _ = await pipeline.execute()
                return count <= self.settings.auth_rate_limit_per_minute
            except RedisError:
                if self.settings.environment == "production":
                    raise HTTPException(
                        503, "Authentication throttling is temporarily unavailable."
                    ) from None
        async with self.lock:
            self.local = {name: value for name, value in self.local.items() if value[0] == minute}
            count = self.local.get(key, (minute, 0))[1] + 1
            self.local[key] = (minute, count)
        return count <= self.settings.auth_rate_limit_per_minute


class SecurityMiddleware:
    def __init__(self, app):
        self.app = app
        self.settings = get_settings()
        self.limiter = AuthLimiter()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        headers = Headers(scope=scope)
        started = time.monotonic()
        response_status = 500

        async def safe_send(message):
            nonlocal response_status
            if message["type"] == "http.response.start":
                response_status = message["status"]
                extra = [
                    (b"x-request-id", request_id.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"cache-control", b"no-store"),
                ]
                if self.settings.environment == "production":
                    extra.append(
                        (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
                    )
                message["headers"] = list(message.get("headers", [])) + extra
            await send(message)

        async def fail(status, code, message):
            await JSONResponse(
                {"error": {"code": code, "message": message}, "request_id": request_id},
                status_code=status,
            )(scope, receive, safe_send)

        host = headers.get("host", "").split(":", 1)[0]
        if host not in self.settings.trusted_hosts:
            return await fail(400, "invalid_host", "This host is not allowed.")
        if scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            if headers.get("origin") not in self.settings.allowed_origins:
                return await fail(
                    403, "invalid_origin", "A permitted Origin header is required for changes."
                )
        maximum = self.settings.max_upload_mb * 1024 * 1024 + 128 * 1024
        try:
            length = int(headers.get("content-length", "0"))
        except ValueError:
            return await fail(400, "invalid_length", "Invalid Content-Length header.")
        if length < 0 or length > maximum:
            return await fail(
                413, "request_too_large", "The request exceeds the configured size limit."
            )
        if scope["path"].startswith("/api/v1/auth/"):
            try:
                allowed = await self.limiter.allow(
                    f"{scope.get('client', ('unknown',))[0]}:{scope['path']}"
                )
            except HTTPException as error:
                return await fail(error.status_code, "auth_unavailable", error.detail)
            if not allowed:
                return await fail(
                    429, "rate_limited", "Too many authentication attempts. Try again in a minute."
                )
        received = 0

        async def bounded_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > maximum:
                    raise HTTPException(413, "The request exceeds the configured size limit.")
            return message

        try:
            await self.app(scope, bounded_receive, safe_send)
        finally:
            logger.info(
                json.dumps(
                    {
                        "event": "request",
                        "request_id": request_id,
                        "method": scope["method"],
                        "path": scope["path"],
                        "status": response_status,
                        "duration_ms": round((time.monotonic() - started) * 1000, 1),
                    }
                )
            )
