"""Shared ownership checks. Cross-user IDs deliberately look like missing IDs."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def owned(session: AsyncSession, model, resource_id: UUID, user_id: UUID):
    record = await session.scalar(
        select(model).where(model.id == resource_id, model.user_id == user_id)
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Resource not found.")
    return record
