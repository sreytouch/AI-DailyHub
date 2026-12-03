"""Authenticated productivity CRUD, server-timed focus sessions, and real insights."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user
from app.core.config import get_settings
from app.core.database import get_session, utcnow
from app.models.core import ActivityLog, AIMemory, FocusSession, Goal, Note, Task, User
from app.repositories.common import owned
from app.schemas.core import (
    FocusCreate,
    FocusRead,
    FocusUpdate,
    GoalCreate,
    GoalRead,
    GoalUpdate,
    MemoryCreate,
    MemoryRead,
    MemoryUpdate,
    NoteCreate,
    NoteRead,
    NoteUpdate,
    TaskCreate,
    TaskRead,
    TaskUpdate,
)
from app.services.activity import log_activity

router = APIRouter()
Session = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[User, Depends(current_user)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


def aware(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def patch_values(payload, nullable=()):
    values = payload.model_dump(exclude_unset=True)
    if any(value is None and key not in nullable for key, value in values.items()):
        raise HTTPException(
            422, "Only optional date and relationship fields may be cleared with null."
        )
    return values


async def page(session, model, user_id, schema, limit, offset, conditions=(), order=None):
    where = (model.user_id == user_id, *conditions)
    total = await session.scalar(select(func.count()).select_from(model).where(*where))
    statement = (
        select(model)
        .where(*where)
        .order_by(*(order or [model.created_at.desc(), model.id]))
        .offset(offset)
        .limit(limit)
    )
    rows = (await session.scalars(statement)).all()
    return {
        "items": [schema.model_validate(row).model_dump(mode="json") for row in rows],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


async def goal_progress(session, goal: Goal) -> GoalRead:
    total, completed = (
        await session.execute(
            select(
                func.count(Task.id), func.sum(case((Task.status == "completed", 1), else_=0))
            ).where(Task.user_id == goal.user_id, Task.goal_id == goal.id)
        )
    ).one()
    return GoalRead.model_validate(goal).model_copy(
        update={"progress": round(100 * (completed or 0) / total, 2) if total else 0.0}
    )


async def related_notes(session, user_id, identifiers, self_id=None):
    ids = list(dict.fromkeys(identifiers))
    if self_id in ids:
        raise HTTPException(422, "A note cannot link to itself.")
    if ids:
        found = (
            await session.scalars(select(Note.id).where(Note.user_id == user_id, Note.id.in_(ids)))
        ).all()
        if set(found) != set(ids):
            raise HTTPException(404, "One or more related notes were not found.")
    return [str(identifier) for identifier in ids]


@router.get("/config", tags=["configuration"])
async def public_config():
    settings = get_settings()
    return {
        "ai_mode": settings.ai_mode,
        "models": settings.allowed_models,
        "google_enabled": bool(settings.google_client_id),
    }


@router.get("/tasks", tags=["tasks"])
async def list_tasks(
    user: CurrentUser,
    session: Session,
    limit: Limit = 50,
    offset: Offset = 0,
    q: str = Query(default="", max_length=200),
    status: str | None = None,
    priority: str | None = None,
    category: str | None = None,
    goal_id: UUID | None = None,
):
    conditions = []
    if q:
        conditions.append(
            or_(
                Task.title.icontains(q, autoescape=True),
                Task.description.icontains(q, autoescape=True),
            )
        )
    for column, value in (
        (Task.status, status),
        (Task.priority, priority),
        (Task.category, category),
        (Task.goal_id, goal_id),
    ):
        if value is not None:
            conditions.append(column == value)
    return await page(session, Task, user.id, TaskRead, limit, offset, conditions)


@router.post("/tasks", response_model=TaskRead, status_code=201, tags=["tasks"])
async def create_task(payload: TaskCreate, user: CurrentUser, session: Session):
    if payload.goal_id:
        await owned(session, Goal, payload.goal_id, user.id)
    row = Task(user_id=user.id, **payload.model_dump())
    if row.status == "completed":
        row.completed_at = utcnow()
    session.add(row)
    await log_activity(session, user.id, "task_created")
    if row.status == "completed":
        await log_activity(session, user.id, "task_completed")
    await session.commit()
    await session.refresh(row)
    return row


@router.get("/tasks/{identifier}", response_model=TaskRead, tags=["tasks"])
async def get_task(identifier: UUID, user: CurrentUser, session: Session):
    return await owned(session, Task, identifier, user.id)


@router.patch("/tasks/{identifier}", response_model=TaskRead, tags=["tasks"])
async def update_task(identifier: UUID, payload: TaskUpdate, user: CurrentUser, session: Session):
    row = await owned(session, Task, identifier, user.id)
    changes = patch_values(payload, ("goal_id", "due_date"))
    if changes.get("goal_id"):
        await owned(session, Goal, changes["goal_id"], user.id)
    if "status" in changes and changes["status"] != row.status:
        row.completed_at = utcnow() if changes["status"] == "completed" else None
        if changes["status"] == "completed":
            await log_activity(session, user.id, "task_completed")
    for key, value in changes.items():
        setattr(row, key, value)
    await log_activity(session, user.id, "task_updated")
    await session.commit()
    await session.refresh(row)
    return row


@router.delete("/tasks/{identifier}", status_code=204, tags=["tasks"])
async def delete_task(identifier: UUID, user: CurrentUser, session: Session):
    await session.delete(await owned(session, Task, identifier, user.id))
    await log_activity(session, user.id, "task_deleted")
    await session.commit()
    return Response(status_code=204)


@router.get("/goals", tags=["goals"])
async def list_goals(user: CurrentUser, session: Session, limit: Limit = 50, offset: Offset = 0):
    result = await page(session, Goal, user.id, GoalRead, limit, offset)
    rows = (
        await session.scalars(
            select(Goal)
            .where(Goal.user_id == user.id)
            .order_by(Goal.created_at.desc(), Goal.id)
            .offset(offset)
            .limit(limit)
        )
    ).all()
    result["items"] = [(await goal_progress(session, row)).model_dump(mode="json") for row in rows]
    return result


@router.post("/goals", response_model=GoalRead, status_code=201, tags=["goals"])
async def create_goal(payload: GoalCreate, user: CurrentUser, session: Session):
    row = Goal(user_id=user.id, **payload.model_dump())
    session.add(row)
    await log_activity(session, user.id, "goal_created")
    await session.commit()
    await session.refresh(row)
    return await goal_progress(session, row)


@router.get("/goals/{identifier}", response_model=GoalRead, tags=["goals"])
async def get_goal(identifier: UUID, user: CurrentUser, session: Session):
    return await goal_progress(session, await owned(session, Goal, identifier, user.id))


@router.patch("/goals/{identifier}", response_model=GoalRead, tags=["goals"])
async def update_goal(identifier: UUID, payload: GoalUpdate, user: CurrentUser, session: Session):
    row = await owned(session, Goal, identifier, user.id)
    for key, value in patch_values(payload, ("target_date",)).items():
        setattr(row, key, value)
    await log_activity(session, user.id, "goal_updated")
    await session.commit()
    await session.refresh(row)
    return await goal_progress(session, row)


@router.delete("/goals/{identifier}", status_code=204, tags=["goals"])
async def delete_goal(identifier: UUID, user: CurrentUser, session: Session):
    await session.delete(await owned(session, Goal, identifier, user.id))
    await log_activity(session, user.id, "goal_deleted")
    await session.commit()
    return Response(status_code=204)


@router.get("/notes", tags=["notes"])
async def list_notes(
    user: CurrentUser,
    session: Session,
    limit: Limit = 50,
    offset: Offset = 0,
    q: str = Query(default="", max_length=200),
    category: str | None = None,
    pinned: bool | None = None,
):
    conditions = []
    if q:
        conditions.append(
            or_(
                Note.title.icontains(q, autoescape=True), Note.content.icontains(q, autoescape=True)
            )
        )
    if category is not None:
        conditions.append(Note.category == category)
    if pinned is not None:
        conditions.append(Note.pinned == pinned)
    return await page(
        session,
        Note,
        user.id,
        NoteRead,
        limit,
        offset,
        conditions,
        [Note.pinned.desc(), Note.updated_at.desc(), Note.id],
    )


@router.post("/notes", response_model=NoteRead, status_code=201, tags=["notes"])
async def create_note(payload: NoteCreate, user: CurrentUser, session: Session):
    values = payload.model_dump()
    values["related_ids"] = await related_notes(session, user.id, payload.related_ids)
    values["tags"] = list(dict.fromkeys(payload.tags))
    row = Note(user_id=user.id, **values)
    session.add(row)
    await log_activity(session, user.id, "note_created")
    await session.commit()
    await session.refresh(row)
    return row


@router.get("/notes/{identifier}", response_model=NoteRead, tags=["notes"])
async def get_note(identifier: UUID, user: CurrentUser, session: Session):
    return await owned(session, Note, identifier, user.id)


@router.patch("/notes/{identifier}", response_model=NoteRead, tags=["notes"])
async def update_note(identifier: UUID, payload: NoteUpdate, user: CurrentUser, session: Session):
    row = await owned(session, Note, identifier, user.id)
    changes = patch_values(payload)
    if "related_ids" in changes:
        changes["related_ids"] = await related_notes(
            session, user.id, changes["related_ids"], identifier
        )
    if "tags" in changes:
        changes["tags"] = list(dict.fromkeys(changes["tags"]))
    for key, value in changes.items():
        setattr(row, key, value)
    await log_activity(session, user.id, "note_updated")
    await session.commit()
    await session.refresh(row)
    return row


@router.delete("/notes/{identifier}", status_code=204, tags=["notes"])
async def delete_note(identifier: UUID, user: CurrentUser, session: Session):
    row = await owned(session, Note, identifier, user.id)
    linked = (await session.scalars(select(Note).where(Note.user_id == user.id))).all()
    for note in linked:
        if str(identifier) in note.related_ids:
            note.related_ids = [value for value in note.related_ids if value != str(identifier)]
    await session.delete(row)
    await log_activity(session, user.id, "note_deleted")
    await session.commit()
    return Response(status_code=204)


@router.get("/memories", tags=["memories"])
async def list_memories(user: CurrentUser, session: Session, limit: Limit = 50, offset: Offset = 0):
    return await page(session, AIMemory, user.id, MemoryRead, limit, offset)


@router.post("/memories", response_model=MemoryRead, status_code=201, tags=["memories"])
async def create_memory(payload: MemoryCreate, user: CurrentUser, session: Session):
    row = AIMemory(user_id=user.id, **payload.model_dump())
    session.add(row)
    await log_activity(session, user.id, "memory_created")
    await session.commit()
    await session.refresh(row)
    return row


@router.get("/memories/{identifier}", response_model=MemoryRead, tags=["memories"])
async def get_memory(identifier: UUID, user: CurrentUser, session: Session):
    return await owned(session, AIMemory, identifier, user.id)


@router.patch("/memories/{identifier}", response_model=MemoryRead, tags=["memories"])
async def update_memory(
    identifier: UUID, payload: MemoryUpdate, user: CurrentUser, session: Session
):
    row = await owned(session, AIMemory, identifier, user.id)
    for key, value in patch_values(payload).items():
        setattr(row, key, value)
    await log_activity(session, user.id, "memory_updated")
    await session.commit()
    await session.refresh(row)
    return row


@router.delete("/memories/{identifier}", status_code=204, tags=["memories"])
async def delete_memory(identifier: UUID, user: CurrentUser, session: Session):
    await session.delete(await owned(session, AIMemory, identifier, user.id))
    await log_activity(session, user.id, "memory_deleted")
    await session.commit()
    return Response(status_code=204)


def focus_elapsed(row, now=None):
    elapsed = row.elapsed_seconds
    if row.status == "running" and row.last_resumed_at:
        elapsed += max(0, int(((now or utcnow()) - aware(row.last_resumed_at)).total_seconds()))
    return min(elapsed, row.planned_duration)


def focus_read(row):
    return FocusRead.model_validate(row).model_copy(update={"elapsed_seconds": focus_elapsed(row)})


@router.get("/focus/sessions", tags=["focus"])
async def list_focus(user: CurrentUser, session: Session, limit: Limit = 50, offset: Offset = 0):
    result = await page(session, FocusSession, user.id, FocusRead, limit, offset)
    rows = (
        await session.scalars(
            select(FocusSession)
            .where(FocusSession.user_id == user.id)
            .order_by(FocusSession.created_at.desc(), FocusSession.id)
            .offset(offset)
            .limit(limit)
        )
    ).all()
    result["items"] = [focus_read(row).model_dump(mode="json") for row in rows]
    return result


@router.post("/focus/sessions", response_model=FocusRead, status_code=201, tags=["focus"])
async def create_focus(payload: FocusCreate, user: CurrentUser, session: Session):
    active = await session.scalar(
        select(FocusSession.id).where(
            FocusSession.user_id == user.id, FocusSession.status.in_(["running", "paused"])
        )
    )
    if active:
        raise HTTPException(409, "Complete or cancel your active timer before starting another.")
    row = FocusSession(
        user_id=user.id,
        mode=payload.mode,
        planned_duration={"focus": 1500, "short_break": 300, "long_break": 900}[payload.mode],
    )
    session.add(row)
    await log_activity(session, user.id, "focus_started", {"mode": payload.mode})
    await session.commit()
    await session.refresh(row)
    return focus_read(row)


@router.patch("/focus/sessions/{identifier}", response_model=FocusRead, tags=["focus"])
async def update_focus(identifier: UUID, payload: FocusUpdate, user: CurrentUser, session: Session):
    row = await session.scalar(
        select(FocusSession)
        .where(FocusSession.id == identifier, FocusSession.user_id == user.id)
        .with_for_update()
    )
    if row is None:
        raise HTTPException(404, "Resource not found.")
    action = payload.action
    if row.status in ("completed", "cancelled"):
        if (action == "complete" and row.status == "completed") or (
            action == "cancel" and row.status == "cancelled"
        ):
            return focus_read(row)
        raise HTTPException(409, "This timer is already finished.")
    now = utcnow()
    elapsed = focus_elapsed(row, now)
    if action == "complete":
        if elapsed < row.planned_duration:
            raise HTTPException(409, "The planned duration has not elapsed yet.")
        row.status, row.completed_at = "completed", now
        await log_activity(
            session, user.id, "focus_completed", {"mode": row.mode, "seconds": row.planned_duration}
        )
    elif action == "cancel":
        row.status = "cancelled"
    elif action == "pause":
        if row.status != "running":
            raise HTTPException(409, "Only a running timer can be paused.")
        row.status = "paused"
    elif action == "resume":
        if row.status != "paused":
            raise HTTPException(409, "Only a paused timer can be resumed.")
        row.status = "running"
    row.elapsed_seconds = elapsed
    row.last_resumed_at = now if row.status == "running" else None
    await session.commit()
    await session.refresh(row)
    return focus_read(row)


@router.get("/insights/overview", tags=["insights"])
async def insights(
    user: CurrentUser, session: Session, timezone_offset: int = Query(default=0, ge=-840, le=840)
):
    from app.models.ai import Conversation, Document, LearningSession, Quiz

    tasks = (await session.scalars(select(Task).where(Task.user_id == user.id))).all()
    goals = (await session.scalars(select(Goal).where(Goal.user_id == user.id))).all()
    now = utcnow()
    local_today = (now + timedelta(minutes=timezone_offset)).date()
    recent_start = now - timedelta(days=8)
    activities = (
        await session.scalars(
            select(ActivityLog)
            .where(ActivityLog.user_id == user.id, ActivityLog.created_at >= recent_start)
            .order_by(ActivityLog.created_at.desc())
        )
    ).all()
    week = Counter(
        (aware(row.created_at) + timedelta(minutes=timezone_offset)).date().isoformat()
        for row in activities
    )
    completed = [row for row in tasks if row.status == "completed"]
    months = Counter(
        (aware(row.completed_at) + timedelta(minutes=timezone_offset)).strftime("%Y-%m")
        for row in completed
        if row.completed_at
    )
    usage_rows = (
        await session.execute(
            select(ActivityLog.activity_type, func.count())
            .where(ActivityLog.user_id == user.id)
            .group_by(ActivityLog.activity_type)
        )
    ).all()
    feature_usage = [{"feature": name, "count": count} for name, count in usage_rows]
    counts = dict(usage_rows)

    async def count(model, *where):
        return (
            await session.scalar(
                select(func.count()).select_from(model).where(model.user_id == user.id, *where)
            )
            or 0
        )

    lessons = (
        await session.scalars(select(LearningSession).where(LearningSession.user_id == user.id))
    ).all()
    quizzes = (
        await session.scalars(
            select(Quiz).where(Quiz.user_id == user.id, Quiz.submitted_at.is_not(None))
        )
    ).all()
    topic_counts = Counter(row.topic for row in lessons)
    topic_scores = defaultdict(list)
    for quiz in quizzes:
        if quiz.score is not None:
            topic_scores[quiz.topic].append(quiz.score)
    upcoming, today = [], []
    for task in sorted(
        tasks,
        key=lambda row: (
            aware(row.due_date) if row.due_date else datetime.max.replace(tzinfo=timezone.utc)
        ),
    ):
        if task.status != "completed" and task.due_date:
            date = (aware(task.due_date) + timedelta(minutes=timezone_offset)).date()
            if date == local_today:
                today.append(TaskRead.model_validate(task).model_dump(mode="json"))
            if local_today < date <= local_today + timedelta(days=7):
                upcoming.append(TaskRead.model_validate(task).model_dump(mode="json"))
    return {
        "tasks_created": len(tasks),
        "tasks_completed": len(completed),
        "tasks_total": len(tasks),
        "completion_percentage": round(len(completed) / len(tasks) * 100, 2) if tasks else 0,
        "goals_active": sum(goal.status == "active" for goal in goals),
        "focus_sessions": await count(
            FocusSession, FocusSession.status == "completed", FocusSession.mode == "focus"
        ),
        "learning_sessions": len(lessons),
        "writing_activities": sum(
            counts.get(name, 0)
            for name in ("writing_generated", "writing_improved", "writing_evaluated")
        ),
        "documents_analyzed": await count(Document, Document.processing_status == "ready"),
        "conversations": await count(Conversation),
        "weekly_activity": [
            {
                "date": (local_today - timedelta(days=day)).isoformat(),
                "count": week[(local_today - timedelta(days=day)).isoformat()],
            }
            for day in reversed(range(7))
        ],
        "monthly_completion": [
            {"month": month, "count": value} for month, value in sorted(months.items())
        ],
        "feature_usage": feature_usage,
        "goal_progress": [
            {
                "id": str(goal.id),
                "title": goal.title,
                "progress": (await goal_progress(session, goal)).progress,
            }
            for goal in goals
        ],
        "recent_activity": [
            {
                "id": str(row.id),
                "activity_type": row.activity_type,
                "created_at": aware(row.created_at).isoformat(),
            }
            for row in activities[:8]
        ],
        "upcoming_tasks": upcoming[:20],
        "today_tasks": today[:20],
        "learning_progress": [
            {
                "topic": topic,
                "sessions": total,
                "average_score": sum(topic_scores[topic]) / len(topic_scores[topic])
                if topic_scores[topic]
                else None,
            }
            for topic, total in topic_counts.items()
        ],
    }
