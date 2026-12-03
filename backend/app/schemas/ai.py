"""Validated client requests and model outputs; extra fields are rejected."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ConversationCreate(Strict):
    title: str = Field(default="New conversation", min_length=1, max_length=200)


class ChatRequest(Strict):
    content: str = Field(default="", max_length=12000)
    model: str | None = None
    retry_message_id: UUID | None = None

    @model_validator(mode="after")
    def has_content(self):
        if not self.content and not self.retry_message_id:
            raise ValueError("Enter a message or select a failed response to retry.")
        return self


class TextOutput(Strict):
    content: str = Field(min_length=1, max_length=20000)


class LessonRequest(Strict):
    topic: str = Field(min_length=1, max_length=200)
    difficulty: Literal["beginner", "intermediate", "advanced"] = "beginner"
    feedback: str = Field(default="", max_length=2000)


class Flashcard(Strict):
    front: str
    back: str


class LessonOutput(Strict):
    explanation: str
    examples: list[str]
    follow_up: str
    flashcards: list[Flashcard]


class QuizRequest(LessonRequest):
    kind: Literal["multiple_choice", "short_answer"] = "multiple_choice"


class QuizQuestion(Strict):
    id: str
    prompt: str
    options: list[str]
    kind: Literal["multiple_choice", "short_answer"]
    correct_answer: str
    explanation: str


class QuizOutput(Strict):
    questions: list[QuizQuestion] = Field(min_length=1, max_length=10)


class QuizSubmit(Strict):
    answers: dict[str, str] = Field(max_length=10)


class ShortFeedback(Strict):
    feedback: list[str]


class WritingRequest(Strict):
    content: str = Field(min_length=1, max_length=20000)
    tool: Literal["email", "message", "grammar", "tone", "summary", "outline", "resume", "cover_letter", "documentation", "caption"] = "grammar"
    tone: Literal["professional", "friendly", "formal", "concise", "academic", "creative"] = "professional"
    audience: str = Field(default="General audience", min_length=1, max_length=200)
    max_words: int | None = Field(default=None, ge=1, le=5000)
    keywords: list[str] = Field(default_factory=list, max_length=20)
    preserve_meaning: bool = True


class WritingOutput(Strict):
    content: str
    evaluation: str


class ArtifactCreate(Strict):
    title: str = Field(min_length=1, max_length=200)
    original: str = Field(default="", max_length=20000)
    content: str = Field(min_length=1, max_length=30000)
    tool: str = Field(max_length=100)
    tone: str = Field(max_length=50)


class DocumentAsk(Strict):
    question: str = Field(default="", max_length=4000)
    mode: Literal["question", "summary", "study_notes", "action_items"] = "question"


class SearchRequest(Strict):
    query: str = Field(min_length=1, max_length=2000)
    document_id: UUID | None = None


class GroundedOutput(Strict):
    answer: str
    citation_ids: list[str]
    sufficient_evidence: bool


class AnalysisFilter(Strict):
    column: str = Field(min_length=1, max_length=200)
    operator: Literal["eq", "ne", "gt", "gte", "lt", "lte", "contains"]
    value: str | float | int | bool | None


class AnalysisPlan(Strict):
    operation: Literal["count", "sum", "mean", "min", "max", "median", "describe", "missing", "duplicates"]
    column: str | None = None
    group_by: str | None = None
    filter: AnalysisFilter | None = None
    sort: Literal["asc", "desc"] = "desc"
    limit: int = Field(default=50, ge=1, le=100)
    time_grain: Literal["month", "day"] | None = None


class ChartSpec(Strict):
    type: Literal["bar", "line", "pie", "area"] = "bar"
    x: str
    y: str


class AnalysisRequest(Strict):
    dataset_id: UUID
    question: str = Field(default="", max_length=2000)
    plan: AnalysisPlan | None = None


class NoteAssist(Strict):
    note_ids: list[UUID] = Field(min_length=1, max_length=10)
    operation: Literal["summary", "compare", "outline", "themes", "study_guide"]


class PlannerRequest(Strict):
    request: str = Field(min_length=1, max_length=4000)


class ScheduleItem(Strict):
    task_id: UUID
    reason: str
    proposed_due_date: datetime | None


class PlannerOutput(Strict):
    summary: str
    schedule: list[ScheduleItem]


class AgentRequest(Strict):
    agent: Literal["productivity", "learning", "writing", "research", "data"]
    message: str = Field(min_length=1, max_length=8000)
    document_id: UUID | None = None
    dataset_id: UUID | None = None


class ConfirmAction(Strict):
    confirm: Literal[True]


class TaskProposal(Strict):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    due_date: datetime | None = None
    category: str = Field(default="General", max_length=80)


class TaskUpdateProposal(Strict):
    task_id: UUID
    expected_updated_at: datetime | None = None
    clear_due_date: bool = Field(default=False, description="Explicitly clear the deadline; null due_date otherwise leaves it unchanged.")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    priority: Literal["low", "medium", "high", "urgent"] | None = None
    status: Literal["todo", "in_progress", "completed"] | None = None
    due_date: datetime | None = None
