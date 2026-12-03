"""Maintained password/OAuth authentication with database-revocable cookies."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi_users import BaseUserManager, FastAPIUsers, UUIDIDMixin
from fastapi_users.authentication import AuthenticationBackend, CookieTransport
from fastapi_users.authentication.strategy.db import DatabaseStrategy
from fastapi_users.db import SQLAlchemyUserDatabase
from fastapi_users.exceptions import InvalidPasswordException
from fastapi_users_db_sqlalchemy.access_token import SQLAlchemyAccessTokenDatabase
from httpx_oauth.clients.google import GoogleOAuth2
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import RedirectResponse

from app.core.config import get_settings
from app.core.database import get_session
from app.models.core import AccessToken, OAuthAccount, User
from app.schemas.core import UserCreate, UserRead, UserUpdate

settings = get_settings()


async def get_user_db(session: AsyncSession = Depends(get_session)):
    yield SQLAlchemyUserDatabase(session, User, OAuthAccount)


class UserManager(UUIDIDMixin, BaseUserManager[User, UUID]):
    reset_password_token_secret = settings.auth_secret.get_secret_value()
    verification_token_secret = settings.auth_secret.get_secret_value()

    async def validate_password(self, password: str, user):
        if not 12 <= len(password) <= 128:
            raise InvalidPasswordException(reason="Use a password between 12 and 128 characters.")
        if user.email.lower() in password.lower():
            raise InvalidPasswordException(
                reason="Do not include your email address in your password."
            )

    async def on_after_update(self, user: User, update_dict: dict, request: Request | None = None):
        if "password" in update_dict:
            await self.user_db.session.execute(
                delete(AccessToken).where(AccessToken.user_id == user.id)
            )
            await self.user_db.session.commit()


async def get_user_manager(user_db=Depends(get_user_db)):
    yield UserManager(user_db)


async def get_token_db(session: AsyncSession = Depends(get_session)):
    yield SQLAlchemyAccessTokenDatabase(session, AccessToken)


def get_database_strategy(token_db=Depends(get_token_db)):
    return DatabaseStrategy(token_db, lifetime_seconds=settings.session_lifetime_seconds)


cookie_options = {
    "cookie_name": "dailyhub_session",
    "cookie_max_age": settings.session_lifetime_seconds,
    "cookie_secure": settings.cookie_secure,
    "cookie_httponly": True,
    "cookie_samesite": "lax",
}
auth_backend = AuthenticationBackend(
    name="session", transport=CookieTransport(**cookie_options), get_strategy=get_database_strategy
)
fastapi_users = FastAPIUsers[User, UUID](get_user_manager, [auth_backend])
current_user = fastapi_users.current_user(active=True)


class GoogleCookieTransport(CookieTransport):
    async def get_login_response(self, token: str):
        return self._set_login_cookie(
            RedirectResponse(settings.frontend_url + "/dashboard", status_code=303), token
        )


router = APIRouter()
router.include_router(fastapi_users.get_auth_router(auth_backend), prefix="/auth", tags=["auth"])
router.include_router(
    fastapi_users.get_register_router(UserRead, UserCreate), prefix="/auth", tags=["auth"]
)
# Only self-service user routes are exposed; administrative user-ID routes are excluded.
user_router = fastapi_users.get_users_router(UserRead, UserUpdate)
user_router.routes[:] = [
    route for route in user_router.routes if getattr(route, "path", None) == "/me"
]
router.include_router(user_router, prefix="/users", tags=["users"])
if settings.google_client_id:
    google_client = GoogleOAuth2(
        settings.google_client_id, settings.google_client_secret.get_secret_value()
    )
    google_backend = AuthenticationBackend(
        name="google_session",
        transport=GoogleCookieTransport(**cookie_options),
        get_strategy=get_database_strategy,
    )
    router.include_router(
        fastapi_users.get_oauth_router(
            google_client,
            google_backend,
            settings.auth_secret,
            redirect_url=settings.google_redirect_url,
            associate_by_email=False,
            is_verified_by_default=True,
            csrf_token_cookie_secure=settings.cookie_secure,
            csrf_token_cookie_name="dailyhub_oauth_csrf",
        ),
        prefix="/auth/google",
        tags=["auth"],
    )
