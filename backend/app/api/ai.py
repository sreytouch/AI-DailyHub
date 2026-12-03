"""Authenticated AI APIs; ordinary saved records remain usable with AI disabled."""
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import run_agent
from app.core.auth import current_user
from app.core.config import get_settings
from app.core.database import get_session
from app.models.ai import (
    AgentAction,
    Conversation,
    Dataset,
    Document,
    LearningSession,
    Message,
    Quiz,
    WritingArtifact,
)
from app.models.core import User
from app.rag.ingestion import ingest_document
from app.rag.retrieval import grounded_answer, retrieve
from app.repositories.common import owned
from app.schemas.ai import (
    AgentRequest,
    AnalysisPlan,
    AnalysisRequest,
    ArtifactCreate,
    ChatRequest,
    ConfirmAction,
    ConversationCreate,
    DocumentAsk,
    LessonRequest,
    NoteAssist,
    PlannerRequest,
    QuizRequest,
    QuizSubmit,
    SearchRequest,
    WritingRequest,
)
from app.services import learning, planning, writing
from app.services.activity import log_activity
from app.services.analysis import execute_plan, parse_dataset, profile, safe_zip
from app.services.chat import begin_message, stream_message
from app.services.files import read_upload, storage_path, store_bytes
from app.services.knowledge import assist_notes, search_notes
from app.services.provider import rate_limit, structured, usage_summary
from app.tools.actions import public_action, resolve_action

router = APIRouter(tags=["AI workspace"])
Session = Annotated[AsyncSession, Depends(get_session)]
Account = Annotated[User, Depends(current_user)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


def public(row, exclude=()):
    blocked = {"user_id", "storage_path", *exclude}
    return jsonable_encoder({column.name: getattr(row, column.name) for column in row.__table__.columns if column.name not in blocked})


async def page(session, model, user_id, offset, limit, conditions=(), serializer=public, order=None):
    filters = [model.user_id == user_id, *conditions]
    count = await session.scalar(select(func.count()).select_from(model).where(*filters))
    rows = (await session.scalars(select(model).where(*filters).order_by(order if order is not None else model.created_at.desc()).offset(offset).limit(limit))).all()
    return {"items": [serializer(row) for row in rows], "total": count, "offset": offset, "limit": limit}


@router.get("/usage")
async def usage(session: Session, user: Account):
    return await usage_summary(session, user.id)


@router.get("/chat/conversations")
async def conversations(session: Session, user: Account, q: str = Query(default="", max_length=200), limit: Limit = 50, offset: Offset = 0):
    conditions = [Conversation.title.ilike("%" + q.replace("%", "\\%").replace("_", "\\_") + "%", escape="\\")] if q else []
    return await page(session, Conversation, user.id, offset, limit, conditions, lambda row: public(row, {"summary", "summary_count", "busy_until"}), Conversation.updated_at.desc())


@router.post("/chat/conversations", status_code=201)
async def new_conversation(request: ConversationCreate, session: Session, user: Account):
    row = Conversation(user_id=user.id, title=request.title)
    session.add(row)
    await log_activity(session, user.id, "conversation_created")
    await session.commit()
    return public(row, {"summary", "summary_count", "busy_until"})


@router.patch("/chat/conversations/{identifier}")
async def rename_conversation(identifier: UUID, request: ConversationCreate, session: Session, user: Account):
    row = await owned(session, Conversation, identifier, user.id)
    row.title = request.title
    await session.commit()
    return public(row, {"summary", "summary_count", "busy_until"})


@router.delete("/chat/conversations/{identifier}", status_code=204)
async def delete_conversation(identifier: UUID, session: Session, user: Account):
    row = await owned(session, Conversation, identifier, user.id)
    await session.delete(row)
    await session.commit()


@router.get("/chat/conversations/{identifier}/messages")
async def messages(identifier: UUID, session: Session, user: Account, limit: Limit = 50, offset: Offset = 0):
    await owned(session, Conversation, identifier, user.id)
    count = await session.scalar(select(func.count()).select_from(Message).where(Message.conversation_id == identifier))
    rows = (await session.scalars(select(Message).where(Message.conversation_id == identifier).order_by(Message.created_at.asc()).offset(offset).limit(limit))).all()
    return {"items": [public(row) for row in rows], "total": count, "offset": offset, "limit": limit}


@router.post("/chat/conversations/{identifier}/messages")
async def send_message(identifier: UUID, request: ChatRequest, session: Session, user: Account):
    await rate_limit(user.id)
    message_id, content = await begin_message(session, user.id, identifier, request)
    return StreamingResponse(stream_message(session, user.id, identifier, message_id, content, request.model),
                             media_type="text/event-stream", headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


@router.post("/planner/suggest")
async def planner_suggest(request: PlannerRequest, session: Session, user: Account):
    await rate_limit(user.id)
    return await planning.suggest(session, user.id, request.request)


@router.post("/dashboard/brief")
async def dashboard_brief(session: Session, user: Account):
    await rate_limit(user.id)
    return await planning.daily_brief(session, user.id)


@router.post("/learn/explain")
async def lesson(request: LessonRequest, session: Session, user: Account):
    await rate_limit(user.id)
    return await learning.explain(session, user.id, request)


@router.post("/learn/quiz")
async def quiz(request: QuizRequest, session: Session, user: Account):
    await rate_limit(user.id)
    return await learning.create_quiz(session, user.id, request)


@router.post("/learn/quiz/{identifier}/submit")
async def quiz_submit(identifier: UUID, request: QuizSubmit, session: Session, user: Account):
    await rate_limit(user.id)
    return await learning.submit_quiz(session, user.id, identifier, request.answers)


@router.get("/learn/history")
async def lesson_history(session: Session, user: Account, limit: Limit = 50, offset: Offset = 0):
    return await page(session, LearningSession, user.id, offset, limit)


@router.get("/learn/quizzes")
async def quizzes(session: Session, user: Account, limit: Limit = 50, offset: Offset = 0):
    return await page(session, Quiz, user.id, offset, limit, serializer=learning.quiz_public)


@router.get("/learn/progress")
async def learn_progress(session: Session, user: Account):
    return await learning.progress(session, user.id)


@router.post("/write/generate")
async def write_generate(request: WritingRequest, session: Session, user: Account):
    await rate_limit(user.id)
    return await writing.write(session, user.id, request, "generate")


@router.post("/write/improve")
async def write_improve(request: WritingRequest, session: Session, user: Account):
    await rate_limit(user.id)
    return await writing.write(session, user.id, request, "improve")


@router.post("/write/evaluate")
async def write_evaluate(request: WritingRequest, session: Session, user: Account):
    await rate_limit(user.id)
    return await writing.write(session, user.id, request, "evaluate")


@router.get("/write/artifacts")
async def artifacts(session: Session, user: Account, limit: Limit = 50, offset: Offset = 0):
    return await page(session, WritingArtifact, user.id, offset, limit)


@router.post("/write/artifacts", status_code=201)
async def save_artifact(request: ArtifactCreate, session: Session, user: Account):
    row = WritingArtifact(user_id=user.id, **request.model_dump())
    session.add(row)
    await session.commit()
    return public(row)


@router.delete("/write/artifacts/{identifier}", status_code=204)
async def delete_artifact(identifier: UUID, session: Session, user: Account):
    row = await owned(session, WritingArtifact, identifier, user.id)
    await session.delete(row)
    await session.commit()


async def dispatch_document(session, row):
    if get_settings().celery_task_always_eager:
        await ingest_document(session, row.id)
        await session.refresh(row)
    else:
        from app.workers.tasks import process_document
        try:
            await asyncio.to_thread(process_document.delay, str(row.id))
        except Exception:
            row.processing_status, row.error = "failed", "The document queue is unavailable. Retry when the worker service is running."
            await session.commit()


@router.post("/documents/upload", status_code=201)
async def upload_document(session: Session, user: Account, file: UploadFile = File(...)):
    await rate_limit(user.id)
    filename, data = await read_upload(file, {".pdf", ".docx", ".txt", ".md"})
    extension = Path(filename).suffix.lower()
    try:
        if extension == ".pdf" and not data.lstrip().startswith(b"%PDF-"):
            raise ValueError("The file is not a PDF.")
        if extension == ".docx" and "word/document.xml" not in safe_zip(data):
            raise ValueError("The file is not a DOCX document.")
        if extension in {".txt", ".md"}:
            data.decode("utf-8-sig")
            if b"\x00" in data:
                raise ValueError("Text documents cannot contain binary NUL characters.")
    except (ValueError, UnicodeError):
        raise HTTPException(422, "The document contents do not match a supported file format.") from None
    path = store_bytes(data, extension)
    row = Document(user_id=user.id, filename=filename, storage_path=path)
    session.add(row)
    try:
        await session.commit()
    except Exception:
        storage_path(path).unlink(missing_ok=True)
        raise
    await dispatch_document(session, row)
    return public(row)


@router.get("/documents")
async def documents(session: Session, user: Account, limit: Limit = 50, offset: Offset = 0):
    return await page(session, Document, user.id, offset, limit)


@router.post("/documents/search")
async def search_documents(request: SearchRequest, session: Session, user: Account):
    await rate_limit(user.id)
    return {"items": await retrieve(session, user.id, request.query, request.document_id)}


@router.get("/documents/{identifier}")
async def document_detail(identifier: UUID, session: Session, user: Account):
    row = await owned(session, Document, identifier, user.id)
    if row.processing_status == "processing" and row.processing_started_at and row.processing_started_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc) - timedelta(minutes=5):
        row.processing_status, row.error = "failed", "Processing timed out. Retry this document."
        await session.commit()
    return public(row)


@router.post("/documents/{identifier}/retry")
async def retry_document(identifier: UUID, session: Session, user: Account):
    await rate_limit(user.id)
    row = await owned(session, Document, identifier, user.id)
    if row.processing_status == "processing" and row.processing_started_at and row.processing_started_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc) - timedelta(minutes=5):
        row.processing_status = "failed"
    if row.processing_status != "failed":
        raise HTTPException(409, "Only failed or timed-out documents can be retried.")
    row.processing_status, row.error = "pending", None
    await session.commit()
    await dispatch_document(session, row)
    return public(row)


@router.delete("/documents/{identifier}", status_code=204)
async def delete_document(identifier: UUID, session: Session, user: Account):
    row = await owned(session, Document, identifier, user.id)
    path = storage_path(row.storage_path)
    await session.delete(row)
    await session.commit()
    path.unlink(missing_ok=True)


@router.post("/documents/{identifier}/ask")
async def ask_document(identifier: UUID, request: DocumentAsk, session: Session, user: Account):
    await rate_limit(user.id)
    result = await grounded_answer(session, user.id, identifier, request.question, request.mode)
    await log_activity(session, user.id, "document_asked", {"document_id": str(identifier)})
    await session.commit()
    return result


@router.post("/analysis/upload", status_code=201)
async def upload_dataset(session: Session, user: Account, file: UploadFile = File(...)):
    await rate_limit(user.id)
    filename, data = await read_upload(file, {".csv", ".xlsx", ".json"})
    frame = await asyncio.to_thread(parse_dataset, data, filename)
    details = profile(frame)
    path = store_bytes(data, Path(filename).suffix.lower())
    row = Dataset(user_id=user.id, filename=filename, storage_path=path, row_count=len(frame), columns=list(frame.columns), profile=details)
    session.add(row)
    try:
        await session.commit()
    except Exception:
        storage_path(path).unlink(missing_ok=True)
        raise
    return {"id": str(row.id), "filename": filename, **details}


@router.get("/analysis/datasets")
async def datasets(session: Session, user: Account, limit: Limit = 50, offset: Offset = 0):
    return await page(session, Dataset, user.id, offset, limit, serializer=lambda row: {"id": str(row.id), "filename": row.filename, **row.profile})


@router.get("/analysis/datasets/{identifier}")
async def dataset_detail(identifier: UUID, session: Session, user: Account):
    row = await owned(session, Dataset, identifier, user.id)
    return {"id": str(row.id), "filename": row.filename, **row.profile}


@router.delete("/analysis/datasets/{identifier}", status_code=204)
async def delete_dataset(identifier: UUID, session: Session, user: Account):
    row = await owned(session, Dataset, identifier, user.id)
    path = storage_path(row.storage_path)
    await session.delete(row)
    await session.commit()
    path.unlink(missing_ok=True)


@router.post("/analysis/query")
async def analyze(request: AnalysisRequest, session: Session, user: Account):
    await rate_limit(user.id)
    row = await owned(session, Dataset, request.dataset_id, user.id)
    frame = await asyncio.to_thread(parse_dataset, storage_path(row.storage_path).read_bytes(), row.filename)
    plan = request.plan
    if plan is None:
        if not request.question:
            raise HTTPException(422, "Provide a question or a validated analysis plan.")
        plan = await structured(session, user.id,
            "Translate the question into an allowed statistical plan. Use only listed exact column names. "
            "Never generate executable code. Choose appropriate aggregation, grouping, filter and chronological time grouping. "
            "If no supported interpretation exists, use describe to expose available statistics; do not invent columns.",
            {"question": request.question, "columns": list(frame.columns), "dtypes": {name: str(dtype) for name, dtype in frame.dtypes.items()}},
            AnalysisPlan, mock={"operation": "count"}, feature="analysis_plan")
    result = await asyncio.to_thread(execute_plan, frame, plan)
    if request.plan is None and get_settings().ai_mode == "mock":
        result["summary"] = "Mock mode uses a deterministic row-count plan. Edit the plan for other calculations. " + result["summary"]
    await log_activity(session, user.id, "data_analysis", {"dataset_id": str(row.id), "operation": plan.operation})
    await session.commit()
    return result


@router.post("/notes/search")
async def semantic_notes(request: SearchRequest, session: Session, user: Account):
    await rate_limit(user.id)
    return {"items": await search_notes(session, user.id, request.query)}


@router.post("/notes/assist")
async def notes_assist(request: NoteAssist, session: Session, user: Account):
    await rate_limit(user.id)
    return await assist_notes(session, user.id, request.note_ids, request.operation)


@router.post("/agents/run")
async def agents_run(request: AgentRequest, session: Session, user: Account):
    await rate_limit(user.id)
    if request.document_id:
        await owned(session, Document, request.document_id, user.id)
    if request.dataset_id:
        await owned(session, Dataset, request.dataset_id, user.id)
    result = await run_agent(session, user.id, request.agent, request.message, request.document_id, request.dataset_id)
    await log_activity(session, user.id, "agent_run", {"agent": request.agent})
    await session.commit()
    return result


@router.get("/agents/actions")
async def pending_actions(session: Session, user: Account, limit: Limit = 50, offset: Offset = 0):
    return await page(session, AgentAction, user.id, offset, limit, conditions=[AgentAction.status == "pending"], serializer=public_action)


@router.post("/agents/actions/{identifier}/confirm")
async def confirm_action(identifier: UUID, request: ConfirmAction, session: Session, user: Account):
    return await resolve_action(session, user.id, identifier, request.confirm)


@router.post("/agents/actions/{identifier}/cancel")
async def cancel_action(identifier: UUID, session: Session, user: Account):
    return await resolve_action(session, user.id, identifier, False)
