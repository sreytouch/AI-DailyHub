"""Each worker task gets its own async engine, avoiding cross-process/event-loop pools."""
import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.rag.ingestion import ingest_document
from app.workers.celery_app import celery_app


@celery_app.task(name="dailyhub.ingest_document")
def process_document(identifier: str):
    async def run():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session:
                await ingest_document(session, UUID(identifier))
        finally:
            await engine.dispose()
    asyncio.run(run())
