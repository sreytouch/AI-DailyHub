"""Strict request schemas and explicit public response fields."""

from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi_users import schemas
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Category = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Priority = Literal["low", "medium", "high", "urgent"]
TaskStatus = Literal["todo", "in_progress", "completed"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("due_date", "target_date", mode="before", check_fields=False)
    @classmethod
    def dates_have_timezone(cls, value):
        if isinstance(value, str) and len(value) == 10:
            value += "T00:00:00+00:00"
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if isinstance(value, datetime):
            if value.tzinfo is None:
                raise ValueError("Datetime values must include a timezone; dates use UTC midnight.")
            return value.astimezone(timezone.utc)
        return value


class Output(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @field_validator(
        "created_at",
        "updated_at",
        "due_date",
        "target_date",
        "started_at",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def utc_dates(cls, value):
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class UserRead(schemas.BaseUser[UUID]):
    name: str
    created_at: datetime
    updated_at: datetime


class UserCreate(schemas.BaseUserCreate):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    password: str = Field(min_length=12, max_length=128)
    is_active: None = None
    is_superuser: None = None
    is_verified: None = None


class UserUpdate(schemas.BaseUserUpdate):
    model_config = ConfigDict(extra="forbid")
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
        | None
    ) = None
    password: str | None = Field(default=None, min_length=12, max_length=128)
    is_active: None = None
    is_superuser: None = None
    is_verified: None = None

    @field_validator("name", "email", "password", mode="before")
    @classmethod
    def no_null_profile_fields(cls, value):
        if value is None:
            raise ValueError("Omit unchanged profile fields instead of sending null.")
        return value


class TaskCreate(Input):
    title: Title
    description: str = Field(default="", max_length=20000)
    priority: Priority = "medium"
    status: TaskStatus = "todo"
    due_date: datetime | None = None
    category: Category = "General"
    goal_id: UUID | None = None


class TaskUpdate(Input):
    title: Title | None = None
    description: str | None = Field(default=None, max_length=20000)
    priority: Priority | None = None
    status: TaskStatus | None = None
    due_date: datetime | None = None
    category: Category | None = None
    goal_id: UUID | None = None


class TaskRead(Output):
    id: UUID
    title: str
    description: str
    priority: Priority
    status: TaskStatus
    due_date: datetime | None
    category: str
    goal_id: UUID | None
    created_at: datetime
    updated_at: datetime


class GoalCreate(Input):
    title: Title
    description: str = Field(default="", max_length=20000)
    target_date: datetime | None = None
    status: Literal["active", "completed"] = "active"


class GoalUpdate(Input):
    title: Title | None = None
    description: str | None = Field(default=None, max_length=20000)
    target_date: datetime | None = None
    status: Literal["active", "completed"] | None = None


class GoalRead(Output):
    id: UUID
    title: str
    description: str
    target_date: datetime | None
    status: str
    progress: float = 0
    created_at: datetime
    updated_at: datetime


class NoteCreate(Input):
    title: Title
    content: str = Field(default="", max_length=100000)
    category: Category = "General"
    tags: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    ] = Field(default_factory=list, max_length=30)
    pinned: bool = False
    related_ids: list[UUID] = Field(default_factory=list, max_length=50)


class NoteUpdate(Input):
    title: Title | None = None
    content: str | None = Field(default=None, max_length=100000)
    category: Category | None = None
    tags: (
        list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]]
        | None
    ) = Field(default=None, max_length=30)
    pinned: bool | None = None
    related_ids: list[UUID] | None = Field(default=None, max_length=50)


class NoteRead(Output):
    id: UUID
    title: str
    content: str
    category: str
    tags: list[str]
    pinned: bool
    related_ids: list[str]
    created_at: datetime
    updated_at: datetime


class MemoryCreate(Input):
    content: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)
    ]
    category: Category = "Preference"


class MemoryUpdate(Input):
    content: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)]
        | None
    ) = None
    category: Category | None = None


class MemoryRead(Output):
    id: UUID
    content: str
    category: str
    created_at: datetime
    updated_at: datetime


class FocusCreate(Input):
    mode: Literal["focus", "short_break", "long_break"] = "focus"


class FocusUpdate(Input):
    action: Literal["pause", "resume", "complete", "cancel"]


class FocusRead(Output):
    id: UUID
    mode: str
    planned_duration: int
    elapsed_seconds: int
    status: str
    started_at: datetime
