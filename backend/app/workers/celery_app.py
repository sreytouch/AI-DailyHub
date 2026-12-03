"""Redis-backed ingestion worker. Eager execution is restricted to local tests/dev."""
from celery import Celery

from app.core.config import get_settings

settings = get_settings()
celery_app = Celery("dailyhub", broker=settings.redis_url, backend=settings.redis_url,
                    include=["app.workers.tasks"])
celery_app.conf.update(task_always_eager=settings.celery_task_always_eager,
                       task_serializer="json", result_serializer="json", accept_content=["json"],
                       task_soft_time_limit=100, task_time_limit=120, worker_prefetch_multiplier=1,
                       task_ignore_result=True, broker_connection_retry_on_startup=True)
