"""Offline AI vertical slices use real authentication, persistence and computations."""
import json
from uuid import UUID

import pytest
from sqlalchemy import select

from app.models.ai import DocumentChunk, Quiz
from app.schemas.ai import GroundedOutput
from app.services import provider


@pytest.fixture(autouse=True)
def no_external_rate_service(monkeypatch):
    async def allow(_):
        return None
    monkeypatch.setattr("app.api.ai.rate_limit", allow)


async def test_chat_stream_persists_and_is_owned(auth_client, other_client):
    created = await auth_client.post("/api/v1/chat/conversations", json={"title": "First discussion"})
    assert created.status_code == 201, created.text
    identifier = created.json()["id"]
    response = await auth_client.post(f"/api/v1/chat/conversations/{identifier}/messages", json={"content": "Explain a loop"})
    assert response.status_code == 200, response.text
    assert "event: delta" in response.text and "event: done" in response.text
    rows = (await auth_client.get(f"/api/v1/chat/conversations/{identifier}/messages")).json()["items"]
    assert [row["role"] for row in rows] == ["user", "assistant"]
    assert rows[1]["status"] == "completed"
    assert "Explain a loop" in rows[1]["content"]
    assert (await other_client.get(f"/api/v1/chat/conversations/{identifier}/messages")).status_code == 404
    assert (await auth_client.post(f"/api/v1/chat/conversations/{identifier}/messages", json={"retry_message_id": rows[1]["id"]})).status_code == 422


async def test_stream_failure_retry_reuses_original_user_turn(auth_client, monkeypatch):
    identifier = (await auth_client.post("/api/v1/chat/conversations", json={})).json()["id"]
    async def broken(*args, **kwargs):
        yield "Partial output"
        raise provider.AIError("Provider unavailable. Try again.")
    with monkeypatch.context() as patch:
        patch.setattr("app.services.chat.text_stream", broken)
        response = await auth_client.post(f"/api/v1/chat/conversations/{identifier}/messages", json={"content": "Explain iteration"})
        assert "event: error" in response.text
    rows = (await auth_client.get(f"/api/v1/chat/conversations/{identifier}/messages")).json()["items"]
    assert rows[1]["status"] == "failed"
    assert rows[1]["content"] == "Partial output"
    response = await auth_client.post(f"/api/v1/chat/conversations/{identifier}/messages", json={"retry_message_id": rows[1]["id"]})
    assert "event: done" in response.text
    final = (await auth_client.get(f"/api/v1/chat/conversations/{identifier}/messages")).json()
    assert final["total"] == 2
    assert final["items"][1]["status"] == "completed"


async def test_lesson_and_quiz_history_hide_answers_until_submission(auth_client, session):
    lesson = await auth_client.post("/api/v1/learn/explain", json={"topic": "recursion", "difficulty": "beginner", "feedback": "Use a simple example"})
    assert lesson.status_code == 200, lesson.text
    assert lesson.json()["flashcards"]
    assert (await auth_client.get("/api/v1/learn/history")).json()["total"] == 1
    response = await auth_client.post("/api/v1/learn/quiz", json={"topic": "recursion", "difficulty": "beginner", "kind": "multiple_choice"})
    assert response.status_code == 200, response.text
    quiz = response.json()
    assert "correct_answer" not in json.dumps(quiz)
    assert "correct_answer" not in (await auth_client.get("/api/v1/learn/quizzes")).text
    stored = await session.get(Quiz, UUID(quiz["id"]))
    answers = {q["id"]: q["correct_answer"] for q in stored.questions}
    submitted = await auth_client.post(f"/api/v1/learn/quiz/{quiz['id']}/submit", json={"answers": answers})
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["score"] == 100
    assert submitted.json()["grading"] == "deterministic"
    repeated = await auth_client.post(f"/api/v1/learn/quiz/{quiz['id']}/submit", json={"answers": answers})
    assert repeated.json() == submitted.json()
    progress = (await auth_client.get("/api/v1/learn/progress")).json()
    assert progress["quizzes_completed"] == 1 and progress["average_score"] == 100


async def test_short_answer_feedback_has_no_fabricated_score(auth_client):
    quiz = (await auth_client.post("/api/v1/learn/quiz", json={"topic": "graphs", "kind": "short_answer"})).json()
    response = await auth_client.post(f"/api/v1/learn/quiz/{quiz['id']}/submit", json={"answers": {q["id"]: "My explanation" for q in quiz["questions"]}})
    assert response.status_code == 200, response.text
    assert response.json()["score"] is None
    assert response.json()["grading"] == "ai_feedback"
    assert all(item["is_correct"] is None for item in response.json()["feedback"])


async def test_writing_checks_and_explicit_artifact_save(auth_client, other_client):
    response = await auth_client.post("/api/v1/write/improve", json={"content": "Hello team, the report is ready.", "max_words": 3, "keywords": ["report", "deadline"]})
    assert response.status_code == 200, response.text
    assert response.json()["checks"] == {"word_count": 6, "word_limit_pass": False, "missing_keywords": ["deadline"]}
    assert (await auth_client.get("/api/v1/write/artifacts")).json()["total"] == 0
    row = (await auth_client.post("/api/v1/write/artifacts", json={"title": "Report", "content": response.json()["content"], "tool": "grammar", "tone": "professional"})).json()
    assert (await other_client.delete(f"/api/v1/write/artifacts/{row['id']}")).status_code == 404
    assert (await auth_client.delete(f"/api/v1/write/artifacts/{row['id']}")).status_code == 204


async def test_document_pipeline_citations_and_cross_user_isolation(auth_client, other_client, session):
    response = await auth_client.post("/api/v1/documents/upload", files={"file": ("../../policy.txt", b"The blue archive opens at 09:30 on Tuesdays.\n\nNo animals are permitted inside.", "text/plain")})
    assert response.status_code == 201, response.text
    document = response.json()
    assert document["filename"] == "policy.txt"
    assert document["processing_status"] == "ready", document
    assert "storage_path" not in document
    answer = await auth_client.post(f"/api/v1/documents/{document['id']}/ask", json={"question": "When does the archive open?"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["citations"]
    for source in answer.json()["citations"]:
        chunk = await session.get(DocumentChunk, UUID(source["chunk_id"]))
        assert chunk.content == source["excerpt"] and source["document_id"] == document["id"]
    assert (await other_client.post(f"/api/v1/documents/{document['id']}/ask", json={"question": "archive"})).status_code == 404
    assert (await other_client.post("/api/v1/documents/search", json={"query": "archive"})).json()["items"] == []
    absent = await auth_client.post(f"/api/v1/documents/{document['id']}/ask", json={"question": "How much are monthly tickets?"})
    assert absent.json()["citations"] == []
    assert "couldn’t find enough information" in absent.json()["answer"]
    deleted = await auth_client.delete(f"/api/v1/documents/{document['id']}")
    assert deleted.status_code == 204
    assert not (await session.scalars(select(DocumentChunk))).all()


async def test_invalid_citation_ids_fail_closed(auth_client, monkeypatch):
    document = (await auth_client.post("/api/v1/documents/upload", files={"file": ("facts.txt", b"Aster is a red bicycle.", "text/plain")})).json()
    async def invented(*args, **kwargs):
        return GroundedOutput(answer="Unfounded claim", citation_ids=["foreign-source-id"], sufficient_evidence=True)
    monkeypatch.setattr("app.rag.retrieval.structured", invented)
    result = (await auth_client.post(f"/api/v1/documents/{document['id']}/ask", json={"question": "What is Aster?"})).json()
    assert result["citations"] == [] and "Unfounded claim" not in result["answer"]


@pytest.mark.parametrize(("filename", "data"), [("bad.exe", b"bad"), ("fake.pdf", b"not a PDF"), ("binary.txt", b"a\x00b"), ("bad.docx", b"PKfake")])
async def test_upload_rejects_unsupported_or_mismatched_files(auth_client, filename, data):
    response = await auth_client.post("/api/v1/documents/upload", files={"file": (filename, data)})
    assert response.status_code == 422, response.text


async def test_dataset_computation_and_ownership(auth_client, other_client):
    upload = await auth_client.post("/api/v1/analysis/upload", files={"file": ("sales.csv", b"category,sales\nA,3\nB,2\nA,5\n", "text/csv")})
    assert upload.status_code == 201, upload.text
    dataset = upload.json()
    result = await auth_client.post("/api/v1/analysis/query", json={"dataset_id": dataset["id"], "plan": {"operation": "sum", "column": "sales", "group_by": "category"}})
    assert result.status_code == 200, result.text
    assert result.json()["computed"] is True
    assert result.json()["result"] == [{"category": "A", "sum": 8}, {"category": "B", "sum": 2}]
    assert (await other_client.get(f"/api/v1/analysis/datasets/{dataset['id']}")).status_code == 404
    assert (await other_client.post("/api/v1/analysis/query", json={"dataset_id": dataset["id"], "plan": {"operation": "count"}})).status_code == 404


async def test_semantic_notes_and_assist_restrict_ownership(auth_client, other_client):
    note = (await auth_client.post("/api/v1/notes", json={"title": "Model evaluation", "content": "Use a held-out test set for final evaluation."})).json()
    result = await auth_client.post("/api/v1/notes/search", json={"query": "model evaluation"})
    assert result.status_code == 200, result.text
    assert result.json()["items"][0]["source_id"] == note["id"]
    assert (await other_client.post("/api/v1/notes/search", json={"query": "evaluation"})).json()["items"] == []
    assert (await other_client.post("/api/v1/notes/assist", json={"note_ids": [note["id"]], "operation": "summary"})).status_code == 404
    summary = await auth_client.post("/api/v1/notes/assist", json={"note_ids": [note["id"]], "operation": "summary"})
    assert summary.json()["sources"] == [{"id": note["id"], "title": note["title"]}]


async def test_agent_writes_require_review_confirm_and_are_idempotent(auth_client, other_client):
    result = await auth_client.post("/api/v1/agents/run", json={"agent": "productivity", "message": "Create task Review the report"})
    assert result.status_code == 200, result.text
    proposal = result.json()["actions"][0]
    assert proposal["status"] == "pending"
    assert (await auth_client.get("/api/v1/tasks")).json()["total"] == 0
    assert (await other_client.post(f"/api/v1/agents/actions/{proposal['id']}/confirm", json={"confirm": True})).status_code == 404
    assert (await auth_client.post(f"/api/v1/agents/actions/{proposal['id']}/confirm", json={"confirm": False})).status_code == 422
    first = await auth_client.post(f"/api/v1/agents/actions/{proposal['id']}/confirm", json={"confirm": True})
    second = await auth_client.post(f"/api/v1/agents/actions/{proposal['id']}/confirm", json={"confirm": True})
    assert first.json() == second.json()
    assert (await auth_client.get("/api/v1/tasks")).json()["total"] == 1


async def test_cancelled_action_cannot_be_executed(auth_client):
    action = (await auth_client.post("/api/v1/agents/run", json={"agent": "productivity", "message": "Add task Never apply"})).json()["actions"][0]
    await auth_client.post(f"/api/v1/agents/actions/{action['id']}/cancel")
    result = await auth_client.post(f"/api/v1/agents/actions/{action['id']}/confirm", json={"confirm": True})
    assert result.json()["status"] == "cancelled"
    assert (await auth_client.get("/api/v1/tasks")).json()["total"] == 0


async def test_planner_only_uses_real_tasks_and_mock_is_free(auth_client):
    await auth_client.post("/api/v1/tasks", json={"title": "Actual report"})
    response = await auth_client.post("/api/v1/planner/suggest", json={"request": "Plan my day"})
    assert response.status_code == 200, response.text
    assert response.json()["schedule"][0]["title"] == "Actual report"
    assert response.json()["actions"] == []
    usage = (await auth_client.get("/api/v1/usage")).json()
    assert usage["tokens_used"] == 0 and usage["estimated_cost_usd"] == 0
