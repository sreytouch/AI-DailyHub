"""Isolated offline API fixtures: real sessions, real SQL, explicit mock AI."""

import os
import secrets
import tempfile

os.environ.update(
    {
        "ENVIRONMENT": "test",
        "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
        "AUTH_SECRET": secrets.token_urlsafe(48),
        "AI_MODE": "mock",
        "COOKIE_SECURE": "false",
        "CELERY_TASK_ALWAYS_EAGER": "true",
        "FRONTEND_URL": "http://localhost:3000",
        "ALLOWED_ORIGINS": '["http://localhost:3000"]',
        "TRUSTED_HOSTS": '["testserver","localhost","127.0.0.1"]',
        "GOOGLE_CLIENT_ID": "",
        "GOOGLE_CLIENT_SECRET": "",
        "OPENAI_API_KEY": "",
        "STORAGE_DIR": tempfile.mkdtemp(prefix="dailyhub-tests-"),
        "AUTH_RATE_LIMIT_PER_MINUTE": "100",
        "EMBEDDING_DIMENSIONS": "1536",
    }
)

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import event  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.database import Base, get_session  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)

    @event.listens_for(engine.sync_engine, "connect")
    def foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
async def session(session_factory):
    async with session_factory() as value:
        yield value


@pytest.fixture
def app(session_factory, monkeypatch):
    application = create_app()

    async def override_session():
        async with session_factory() as value:
            try:
                yield value
            except Exception:
                await value.rollback()
                raise

    application.dependency_overrides[get_session] = override_session
    monkeypatch.setattr("app.core.database.async_session_factory", session_factory)
    monkeypatch.setattr("app.main.async_session_factory", session_factory)
    # Streaming finalization opens its own session after the request disconnects.
    import importlib.util

    if importlib.util.find_spec("app.services.chat"):
        monkeypatch.setattr("app.services.chat.async_session_factory", session_factory)
    return application


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Origin": "http://localhost:3000"},
    ) as value:
        yield value


async def sign_in(client, email="first@example.com"):
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Correct horse battery 42!", "name": "Test Person"},
    )
    assert response.status_code == 201, response.text
    response = await client.post(
        "/api/v1/auth/login", data={"username": email, "password": "Correct horse battery 42!"}
    )
    assert response.status_code == 204, response.text
    return client


@pytest.fixture
async def auth_client(client):
    return await sign_in(client)


@pytest.fixture
async def other_client(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Origin": "http://localhost:3000"},
    ) as value:
        await sign_in(value, "second@example.com")
        yield value
