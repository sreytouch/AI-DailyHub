"""Authentication, ownership, real CRUD/insights, and server-enforced focus time."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, update

from app.core.config import Settings, get_settings
from app.core.database import utcnow
from app.models.core import AccessToken, ActivityLog, FocusSession, Task, User


async def test_registration_login_logout_and_revocation(client, session):
    assert (await client.get("/api/v1/users/me")).status_code == 401
    bad = await client.post(
        "/api/v1/auth/register",
        json={"email": "person@example.com", "password": "X!q", "name": "Person"},
    )
    assert bad.status_code == 422
    assert "X!q" not in bad.text
    created = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "person@example.com",
            "password": "A long unique passphrase!",
            "name": "Person",
        },
    )
    assert created.status_code == 201, created.text
    assert "hashed_password" not in created.json()
    stored = await session.scalar(select(User).where(User.email == "person@example.com"))
    assert stored.hashed_password.startswith("$argon2")
    wrong = await client.post(
        "/api/v1/auth/login", data={"username": "person@example.com", "password": "wrong"}
    )
    assert wrong.status_code == 400
    login = await client.post(
        "/api/v1/auth/login",
        data={"username": "person@example.com", "password": "A long unique passphrase!"},
    )
    assert login.status_code == 204
    assert "HttpOnly" in login.headers["set-cookie"]
    assert "SameSite=lax" in login.headers["set-cookie"]
    token = client.cookies.get("dailyhub_session")
    assert (await client.get("/api/v1/users/me")).json()["email"] == "person@example.com"
    assert await session.scalar(select(func.count()).select_from(AccessToken)) == 1
    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    client.cookies.set("dailyhub_session", token)
    assert (await client.get("/api/v1/users/me")).status_code == 401
    assert await session.scalar(select(func.count()).select_from(AccessToken)) == 0


async def test_password_change_revokes_sessions_and_profile_cannot_escalate(auth_client):
    response = await auth_client.patch("/api/v1/users/me", json={"is_superuser": True})
    assert response.status_code == 422
    assert (await auth_client.patch("/api/v1/users/me", json={"name": "Updated Name"})).json()[
        "name"
    ] == "Updated Name"
    response = await auth_client.patch(
        "/api/v1/users/me", json={"password": "A different long password!"}
    )
    assert response.status_code == 200
    assert (await auth_client.get("/api/v1/users/me")).status_code == 401


@pytest.mark.parametrize("field", ["name", "email", "password"])
async def test_profile_null_fields_are_rejected_without_corrupting_account(auth_client, field):
    response = await auth_client.patch("/api/v1/users/me", json={field: None})
    assert response.status_code == 422
    current = await auth_client.get("/api/v1/users/me")
    assert current.status_code == 200
    assert current.json()["name"] == "Test Person"
    assert current.json()["email"] == "first@example.com"


async def test_insights_scope_and_months_use_the_requested_local_timezone(
    auth_client, other_client, session
):
    await other_client.post("/api/v1/tasks", json={"title": "Private", "status": "completed"})
    created = await auth_client.post(
        "/api/v1/tasks", json={"title": "Last evening", "status": "completed"}
    )
    identifier = created.json()["id"]
    from uuid import UUID

    await session.execute(
        update(Task)
        .where(Task.id == UUID(identifier))
        .values(completed_at=datetime(2026, 2, 1, 1, tzinfo=timezone.utc))
    )
    await session.commit()
    local = (await auth_client.get("/api/v1/insights/overview?timezone_offset=-480")).json()
    assert local["tasks_total"] == local["tasks_completed"] == 1
    assert local["monthly_completion"] == [{"month": "2026-01", "count": 1}]
    utc = (await auth_client.get("/api/v1/insights/overview")).json()
    assert utc["monthly_completion"] == [{"month": "2026-02", "count": 1}]


async def test_mutations_require_allowed_origin_and_errors_do_not_echo_secrets(client):
    payload = {"email": "new@example.com", "password": "Never echo this password!", "name": "User"}
    response = await client.post(
        "/api/v1/auth/register", json=payload, headers={"Origin": "https://attacker.invalid"}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "invalid_origin"
    assert payload["password"] not in response.text
    assert response.headers["x-request-id"]
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_api_client_without_origin_cannot_change_records(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as no_origin:
        assert (await no_origin.post("/api/v1/auth/logout")).status_code == 403


@pytest.mark.parametrize(
    "resource,payload",
    [
        ("tasks", {"title": "My task"}),
        ("goals", {"title": "My goal"}),
        ("notes", {"title": "My note", "content": "Private note"}),
        ("memories", {"content": "My explicitly approved preference"}),
    ],
)
async def test_user_owned_resources_are_inaccessible_cross_account(
    auth_client, other_client, resource, payload
):
    created = await auth_client.post(f"/api/v1/{resource}", json=payload)
    assert created.status_code == 201, created.text
    identifier = created.json()["id"]
    assert (await other_client.get(f"/api/v1/{resource}")).json()["total"] == 0
    assert (await other_client.get(f"/api/v1/{resource}/{identifier}")).status_code == 404
    patch = {"content": "stolen"} if resource == "memories" else {"title": "stolen"}
    assert (
        await other_client.patch(f"/api/v1/{resource}/{identifier}", json=patch)
    ).status_code == 404
    assert (await other_client.delete(f"/api/v1/{resource}/{identifier}")).status_code == 404
    assert (await auth_client.get(f"/api/v1/{resource}/{identifier}")).status_code == 200
    assert (await auth_client.delete(f"/api/v1/{resource}/{identifier}")).status_code == 204


async def test_task_crud_filters_progress_and_real_insights(auth_client):
    empty = await auth_client.get("/api/v1/insights/overview")
    assert empty.status_code == 200, empty.text
    assert empty.json()["tasks_total"] == 0
    goal = (await auth_client.post("/api/v1/goals", json={"title": "Study"})).json()
    first = (
        await auth_client.post(
            "/api/v1/tasks",
            json={
                "title": "Read paper",
                "priority": "high",
                "goal_id": goal["id"],
                "due_date": utcnow().isoformat(),
            },
        )
    ).json()
    second = (
        await auth_client.post(
            "/api/v1/tasks", json={"title": "Write notes", "goal_id": goal["id"]}
        )
    ).json()
    assert (
        await auth_client.get("/api/v1/tasks", params={"q": "paper", "priority": "high"})
    ).json()["total"] == 1
    updated = await auth_client.patch(f"/api/v1/tasks/{first['id']}", json={"status": "completed"})
    assert updated.status_code == 200
    assert (await auth_client.get(f"/api/v1/goals/{goal['id']}")).json()["progress"] == 50
    insights = (await auth_client.get("/api/v1/insights/overview")).json()
    assert insights["tasks_created"] == insights["tasks_total"] == 2
    assert insights["tasks_completed"] == 1
    assert insights["completion_percentage"] == 50
    assert insights["goal_progress"][0]["progress"] == 50
    assert sum(day["count"] for day in insights["weekly_activity"]) > 0
    assert (await auth_client.delete(f"/api/v1/goals/{goal['id']}")).status_code == 204
    assert (await auth_client.get(f"/api/v1/tasks/{second['id']}")).json()["goal_id"] is None
    assert (await auth_client.get("/api/v1/tasks", params={"limit": 1, "offset": 1})).json()[
        "total"
    ] == 2
    assert (await auth_client.get("/api/v1/tasks", params={"limit": 101})).status_code == 422


async def test_cross_user_goal_and_related_note_references_are_rejected(auth_client, other_client):
    goal = (await other_client.post("/api/v1/goals", json={"title": "Private goal"})).json()
    assert (
        await auth_client.post(
            "/api/v1/tasks", json={"title": "Bad relation", "goal_id": goal["id"]}
        )
    ).status_code == 404
    note = (await other_client.post("/api/v1/notes", json={"title": "Private note"})).json()
    assert (
        await auth_client.post(
            "/api/v1/notes", json={"title": "Bad relation", "related_ids": [note["id"]]}
        )
    ).status_code == 404


async def test_notes_tags_pinning_links_and_deletion_cleanup(auth_client):
    first = (
        await auth_client.post("/api/v1/notes", json={"title": "First", "tags": ["study", "study"]})
    ).json()
    second = (
        await auth_client.post(
            "/api/v1/notes", json={"title": "Second", "related_ids": [first["id"]], "pinned": True}
        )
    ).json()
    assert first["tags"] == ["study"]
    assert (await auth_client.get("/api/v1/notes")).json()["items"][0]["id"] == second["id"]
    assert (
        await auth_client.patch(f"/api/v1/notes/{first['id']}", json={"related_ids": [first["id"]]})
    ).status_code == 422
    assert (await auth_client.delete(f"/api/v1/notes/{first['id']}")).status_code == 204
    assert (await auth_client.get(f"/api/v1/notes/{second['id']}")).json()["related_ids"] == []


async def test_focus_requires_elapsed_time_and_completion_is_idempotent(
    auth_client, other_client, session
):
    created = await auth_client.post("/api/v1/focus/sessions", json={"mode": "focus"})
    assert created.status_code == 201, created.text
    identifier = created.json()["id"]
    assert created.json()["planned_duration"] == 1500
    assert (
        await auth_client.post("/api/v1/focus/sessions", json={"mode": "short_break"})
    ).status_code == 409
    assert (
        await other_client.patch(
            f"/api/v1/focus/sessions/{identifier}", json={"action": "complete"}
        )
    ).status_code == 404
    assert (
        await auth_client.patch(f"/api/v1/focus/sessions/{identifier}", json={"action": "complete"})
    ).status_code == 409
    assert (
        await auth_client.patch(f"/api/v1/focus/sessions/{identifier}", json={"action": "pause"})
    ).json()["status"] == "paused"
    assert (
        await auth_client.patch(f"/api/v1/focus/sessions/{identifier}", json={"action": "resume"})
    ).json()["status"] == "running"
    await session.execute(
        update(FocusSession).values(last_resumed_at=utcnow() - timedelta(seconds=1501))
    )
    await session.commit()
    completed = await auth_client.patch(
        f"/api/v1/focus/sessions/{identifier}", json={"action": "complete"}
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert (
        await auth_client.patch(f"/api/v1/focus/sessions/{identifier}", json={"action": "complete"})
    ).status_code == 200
    assert (
        await session.scalar(
            select(func.count())
            .select_from(ActivityLog)
            .where(ActivityLog.activity_type == "focus_completed")
        )
        == 1
    )
    assert (await auth_client.get("/api/v1/insights/overview")).json()["focus_sessions"] == 1


async def test_public_configuration_and_liveness_do_not_expose_secrets(client):
    assert (await client.get("/health/live")).json() == {"status": "ok"}
    response = await client.get("/api/v1/config")
    assert set(response.json()) == {"ai_mode", "models", "google_enabled"}
    assert get_settings().auth_secret.get_secret_value() not in response.text
    assert (await client.get("/api/openapi.json")).status_code == 200


async def test_auth_throttling_and_request_size_limits(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_rate_limit_per_minute", 2)
    for _ in range(2):
        assert (
            await client.post(
                "/api/v1/auth/login", data={"username": "missing@example.com", "password": "wrong"}
            )
        ).status_code == 400
    limited = await client.post(
        "/api/v1/auth/login", data={"username": "missing@example.com", "password": "wrong"}
    )
    assert limited.status_code == 429
    oversized = await client.post(
        "/api/v1/tasks", content=b"{}", headers={"Content-Length": str(200 * 1024 * 1024)}
    )
    assert oversized.status_code == 413


async def test_google_oauth_csrf_and_session_redirect_without_network(app, client, monkeypatch):
    from urllib.parse import parse_qs, urlparse

    from fastapi_users.authentication import AuthenticationBackend
    from httpx_oauth.clients.google import GoogleOAuth2
    from httpx_oauth.oauth2 import OAuth2Token

    from app.core.auth import (
        GoogleCookieTransport,
        cookie_options,
        fastapi_users,
        get_database_strategy,
    )

    google = GoogleOAuth2("test-client", "test-provider-secret")

    async def token_exchange(*_args, **_kwargs):
        return OAuth2Token({"access_token": "offline-google-token", "token_type": "Bearer"})

    async def identity(*_args, **_kwargs):
        return ("offline-google-id", "google-person@example.com")

    monkeypatch.setattr(google, "get_access_token", token_exchange)
    monkeypatch.setattr(google, "get_id_email", identity)
    backend = AuthenticationBackend(
        name="test_google",
        transport=GoogleCookieTransport(**cookie_options),
        get_strategy=get_database_strategy,
    )
    app.include_router(
        fastapi_users.get_oauth_router(
            google,
            backend,
            get_settings().auth_secret,
            redirect_url="http://localhost:3000/api/v1/auth/test-google/callback",
            associate_by_email=False,
            is_verified_by_default=True,
            csrf_token_cookie_secure=False,
        ),
        prefix="/api/v1/auth/test-google",
    )
    authorized = await client.get("/api/v1/auth/test-google/authorize")
    assert authorized.status_code == 200
    assert "HttpOnly" in authorized.headers["set-cookie"]
    state = parse_qs(urlparse(authorized.json()["authorization_url"]).query)["state"][0]
    csrf = client.cookies.get("fastapiusersoauthcsrf")
    client.cookies.clear()
    refused = await client.get(
        "/api/v1/auth/test-google/callback", params={"code": "offline", "state": state}
    )
    assert refused.status_code == 400
    client.cookies.set("fastapiusersoauthcsrf", csrf)
    callback = await client.get(
        "/api/v1/auth/test-google/callback", params={"code": "offline", "state": state}
    )
    assert callback.status_code == 303, callback.text
    assert callback.headers["location"] == "http://localhost:3000/dashboard"
    assert (await client.get("/api/v1/users/me")).json()["email"] == "google-person@example.com"


def test_migrations_upgrade_and_downgrade_a_clean_database(tmp_path, monkeypatch):
    import sqlite3

    from alembic.config import Config

    from alembic import command
    from app.core.database import Base

    path = tmp_path / "migration.db"
    configuration = get_settings().model_copy(
        update={"database_url": "sqlite+aiosqlite:///" + str(path)}
    )
    monkeypatch.setattr("app.core.config.get_settings", lambda: configuration)
    config = Config("alembic.ini")
    command.upgrade(config, "head")
    with sqlite3.connect(path) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert set(Base.metadata.tables).issubset(tables)
    command.check(config)
    command.downgrade(config, "base")
    with sqlite3.connect(path) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert not set(Base.metadata.tables).intersection(tables)


@pytest.mark.parametrize(
    "changes",
    [
        {"cookie_secure": False},
        {"ai_mode": "mock"},
        {"allowed_origins": ["*"]},
        {"database_url": "sqlite+aiosqlite:///bad.db"},
        {"celery_task_always_eager": True},
        {"auth_secret": "short"},
        {"trusted_hosts": ["*"]},
        {"embedding_dimensions": 768},
    ],
)
def test_unsafe_production_settings_fail_closed(changes):
    values = dict(
        environment="production",
        database_url="postgresql+asyncpg://dailyhub@db/dailyhub",
        auth_secret="a-test-only-secret-used-by-this-validation-case-123456",
        frontend_url="https://example.com",
        allowed_origins=["https://example.com"],
        cookie_secure=True,
        ai_mode="disabled",
        celery_task_always_eager=False,
        google_client_id="",
        google_client_secret="",
    )
    values.update(changes)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)
