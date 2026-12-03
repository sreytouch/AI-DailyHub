"""FastAPI application. Migrations run explicitly before startup, never implicitly."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse

from app.api.ai import router as ai_router
from app.api.core import router as core_router
from app.core.auth import router as auth_router
from app.core.config import get_settings
from app.core.database import async_session_factory, engine
from app.core.security import SecurityMiddleware

settings = get_settings()
logger = logging.getLogger("dailyhub.errors")
request_logger = logging.getLogger("dailyhub.requests")
if not request_logger.handlers:
    request_logger.addHandler(logging.StreamHandler())
request_logger.setLevel(logging.INFO)
request_logger.propagate = False


@asynccontextmanager
async def lifespan(_app):
    yield
    await engine.dispose()


def error_response(request, status, code, message, details=None, headers=None):
    error = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return JSONResponse(
        {"error": error, "request_id": getattr(request.state, "request_id", None)},
        status_code=status,
        headers=headers,
    )


def create_app() -> FastAPI:
    application = FastAPI(
        title="AI DailyHub API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    application.add_middleware(SecurityMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
        expose_headers=["X-Request-ID"],
    )

    @application.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, error):
        code = {
            401: "unauthorized",
            403: "forbidden",
            404: "not_found",
            409: "conflict",
            422: "validation_error",
            429: "rate_limited",
        }.get(error.status_code, "request_failed")
        detail = error.detail
        if isinstance(detail, dict):
            message = str(
                detail.get("reason")
                or detail.get("message")
                or detail.get("code")
                or "Request failed."
            )
        else:
            message = str(detail)
        return error_response(request, error.status_code, code, message, headers=error.headers)

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error):
        # Do not echo request inputs: they may contain passwords or private text.
        details = [
            {"field": ".".join(map(str, item["loc"])), "message": item["msg"], "type": item["type"]}
            for item in error.errors()
        ]
        return error_response(
            request, 422, "validation_error", "Check the submitted fields.", details
        )

    @application.exception_handler(IntegrityError)
    async def integrity_error(request: Request, _error):
        return error_response(
            request,
            409,
            "conflict",
            "This change conflicts with an existing record. Refresh and try again.",
        )

    @application.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, _error):
        return error_response(
            request,
            503,
            "database_unavailable",
            "Storage is temporarily unavailable. Please try again.",
        )

    @application.exception_handler(Exception)
    async def unexpected_error(request: Request, error):
        logger.error(
            "unhandled_error request_id=%s type=%s",
            getattr(request.state, "request_id", "unknown"),
            type(error).__name__,
        )
        return error_response(
            request, 500, "internal_error", "The request could not be completed. Please try again."
        )

    @application.get("/health/live", tags=["health"])
    async def live():
        return {"status": "ok"}

    @application.get("/health/ready", tags=["health"])
    async def ready():
        redis = Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            async with async_session_factory() as session:
                await session.execute(text("SELECT 1"))
            await redis.ping()
        except Exception:
            raise HTTPException(503, "A required storage service is unavailable.") from None
        finally:
            await redis.aclose()
        return {"status": "ready", "database": "ok", "redis": "ok"}

    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(ai_router, prefix="/api/v1")
    application.include_router(core_router, prefix="/api/v1")
    return application


app = create_app()
