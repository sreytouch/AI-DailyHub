"""All model-requested writes stop at an immutable pending proposal."""
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from app.models.ai import AgentAction
from app.models.core import Task
from app.repositories.common import owned
from app.schemas.ai import TaskProposal, TaskUpdateProposal
from app.services.activity import log_activity


def public_action(action):
    return {"id": str(action.id), "kind": action.kind, "payload": action.payload, "status": action.status, "result": action.result}


async def propose(session, user_id, kind, payload):
    if kind == "create_task":
        parsed = TaskProposal.model_validate(payload)
    elif kind == "update_task":
        parsed = TaskUpdateProposal.model_validate(payload)
        task = await owned(session, Task, parsed.task_id, user_id)
        parsed.expected_updated_at = task.updated_at
    else:
        raise HTTPException(422, "Unsupported action.")
    action = AgentAction(user_id=user_id, kind=kind, payload=parsed.model_dump(mode="json", exclude_unset=True))
    session.add(action)
    await session.commit()
    return public_action(action)


async def resolve_action(session, user_id, identifier, confirm: bool):
    action = (await session.scalars(select(AgentAction).where(AgentAction.id == identifier, AgentAction.user_id == user_id).with_for_update())).one_or_none()
    if not action:
        raise HTTPException(404, "Action not found.")
    if action.status != "pending":
        return public_action(action)
    if not confirm:
        action.status = "cancelled"
    elif action.kind == "create_task":
        payload = TaskProposal.model_validate(action.payload)
        task = Task(user_id=user_id, **payload.model_dump())
        session.add(task)
        await session.flush()
        action.status, action.result = "confirmed", {"task_id": str(task.id)}
        await log_activity(session, user_id, "task_created", {"task_id": str(task.id), "source": "confirmed_agent_action"})
    elif action.kind == "update_task":
        payload = TaskUpdateProposal.model_validate(action.payload)
        task = (await session.scalars(select(Task).where(Task.id == payload.task_id, Task.user_id == user_id)
                    .with_for_update().execution_options(populate_existing=True))).one_or_none()
        if task is None:
            raise HTTPException(404, "Task not found.")
        if payload.expected_updated_at and payload.expected_updated_at.replace(tzinfo=None) != task.updated_at.replace(tzinfo=None):
            raise HTTPException(409, "This task changed after the proposal. Cancel it and request an updated proposal.")
        old_status = task.status
        for key, value in payload.model_dump(exclude_unset=True, exclude={"task_id", "expected_updated_at", "clear_due_date"}).items():
            if value is None:
                continue
            setattr(task, key, value)
        if payload.clear_due_date:
            task.due_date = None
        if payload.status is not None:
            task.completed_at = datetime.now(timezone.utc) if task.status == "completed" else None
        action.status, action.result = "confirmed", {"task_id": str(task.id)}
        await log_activity(session, user_id, "task_completed" if task.status == "completed" and old_status != "completed" else "task_updated", {"task_id": str(task.id), "source": "confirmed_agent_action"})
    await session.commit()
    return public_action(action)
