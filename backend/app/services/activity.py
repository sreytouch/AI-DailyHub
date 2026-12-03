"""Append minimal activity facts in the caller's transaction, without user content."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.core import ActivityLog


async def log_activity(
    session: AsyncSession, user_id: UUID, activity_type: str, data: dict | None = None
):
    row = ActivityLog(user_id=user_id, activity_type=activity_type, data=data or {})
    session.add(row)
    return row
