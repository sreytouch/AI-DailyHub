"""Responses/embeddings gateway with bounded calls and atomic per-user spending caps.

Reservation uses an actual UPDATE on the user's row (row lock in PostgreSQL and
write lock in SQLite), then records a conservative byte-based upper estimate.
Unknown usage after cancellation/network errors retains that reservation. Prices
are operator estimates; this is an application guard, not an OpenAI billing cap.
"""
import asyncio
import hashlib
import json
import math
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from openai import APIError, AsyncOpenAI, AuthenticationError, RateLimitError
from pydantic import BaseModel, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.ai import AIUsage
from app.models.core import User


class AIError(HTTPException):
    def __init__(self, message: str, status_code: int = 503):
        super().__init__(status_code, detail=message)


@dataclass
class CallBudget:
    remaining: int = 6
    deadline: float = 0

    def __post_init__(self):
        self.deadline = self.deadline or time.monotonic() + 90

    def take(self):
        if self.remaining <= 0 or time.monotonic() > self.deadline:
            raise AIError("This request reached its tool or time limit. Try a narrower request.", 429)
        self.remaining -= 1


_local_requests: dict[str, deque] = defaultdict(deque)


async def rate_limit(user_id: UUID):
    settings = get_settings()
    key = f"dailyhub:ai-rate:{user_id}"
    try:
        async with Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2) as redis:
            # One atomic operation; an existing key's window is never extended.
            count = await redis.eval("local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],60) end; return n", 1, key)
        if count > 30:
            raise AIError("AI request limit reached. Try again in a minute.", 429)
    except RedisError:
        if settings.environment == "production":
            raise AIError("AI request protection is temporarily unavailable. Try again later.") from None
        window = _local_requests[key]
        now = time.monotonic()
        while window and window[0] < now - 60:
            window.popleft()
        if len(window) >= 30:
            raise AIError("AI request limit reached. Try again in a minute.", 429)
        window.append(now)


def checked_model(model: str | None = None):
    settings = get_settings()
    selected = model or settings.openai_model
    if selected not in settings.allowed_models:
        raise AIError("Choose a server-approved model.", 422)
    if settings.ai_mode == "disabled":
        raise AIError("AI is disabled. Your saved tasks, notes, and other records remain available.")
    if settings.ai_mode == "openai" and not settings.openai_api_key.get_secret_value():
        raise AIError("The server has no OpenAI API key configured. Ask the administrator to configure AI.")
    return selected


def price(input_tokens: int, output_tokens: int) -> float:
    s = get_settings()
    return (input_tokens * s.ai_input_cost_per_million + output_tokens * s.ai_output_cost_per_million) / 1_000_000


async def usage_summary(session: AsyncSession, user_id: UUID):
    s = get_settings()
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    tokens, cost = (await session.execute(select(
        func.coalesce(func.sum(AIUsage.input_tokens + AIUsage.output_tokens), 0),
        func.coalesce(func.sum(AIUsage.estimated_cost_usd), 0),
    ).where(AIUsage.user_id == user_id, AIUsage.created_at >= start))).one()
    return {"tokens_used": int(tokens), "token_limit": s.ai_daily_token_limit,
            "estimated_cost_usd": float(cost), "budget_usd": s.ai_daily_budget_usd, "ai_mode": s.ai_mode}


async def reserve(session: AsyncSession, user_id: UUID, feature: str, model: str, payload, output_tokens: int):
    s = get_settings()
    if s.ai_mode == "mock":
        return None
    # UTF-8 bytes conservatively bound typical model tokens; extra allowance for message framing.
    input_tokens = len(json.dumps(payload, default=str, ensure_ascii=False).encode("utf-8")) + 512
    await session.execute(update(User).where(User.id == user_id).values(id=user_id))
    totals = await usage_summary(session, user_id)
    estimate = price(input_tokens, output_tokens)
    if totals["tokens_used"] + input_tokens + output_tokens > s.ai_daily_token_limit or totals["estimated_cost_usd"] + estimate > s.ai_daily_budget_usd:
        await session.rollback()
        raise AIError("Your daily AI allowance is reached or this request exceeds the remaining allowance. Try a shorter request or wait until the next UTC day.", 429)
    record = AIUsage(user_id=user_id, feature=feature, model=model, input_tokens=input_tokens,
                     output_tokens=output_tokens, estimated_cost_usd=estimate, status="reserved")
    session.add(record)
    await session.commit()
    return record.id


async def settle(session: AsyncSession, reservation_id, usage):
    if reservation_id is None or usage is None:
        return
    incoming, outgoing = int(usage.input_tokens), int(getattr(usage, "output_tokens", 0))
    await session.execute(update(AIUsage).where(AIUsage.id == reservation_id).values(
        input_tokens=incoming, output_tokens=outgoing, estimated_cost_usd=price(incoming, outgoing), status="completed"))
    await session.commit()


def safe_error(error):
    if isinstance(error, AuthenticationError):
        return AIError("The AI provider rejected the server credential. Contact the administrator.")
    if isinstance(error, RateLimitError):
        return AIError("The AI provider's usage limit was reached. Try again later.", 429)
    return AIError("The AI provider could not complete this request. Try again or choose another approved model.")


def validate_response(response):
    if response.status != "completed":
        raise AIError("The AI response was incomplete. Shorten the request or increase the server output limit.")
    if any(getattr(part, "type", "") == "refusal" for item in response.output for part in getattr(item, "content", [])):
        raise AIError("The AI provider declined this request. Try different input.", 422)


def client():
    s = get_settings()
    return AsyncOpenAI(api_key=s.openai_api_key.get_secret_value(), timeout=s.ai_timeout_seconds, max_retries=0)


async def structured(session, user_id, instructions: str, payload, schema: type[BaseModel], *, mock: dict,
                     feature="assistant", model=None, budget: CallBudget | None = None):
    selected = checked_model(model)
    (budget or CallBudget()).take()
    s = get_settings()
    if s.ai_mode == "mock":
        return schema.model_validate(mock)
    request = {"model": selected, "instructions": instructions, "input": json.dumps(payload, default=str),
               "text_format": schema, "max_output_tokens": s.ai_max_output_tokens, "store": False}
    charge_payload = {**request, "text_format": schema.model_json_schema()}
    reservation = await reserve(session, user_id, feature, selected, charge_payload, s.ai_max_output_tokens)
    try:
        async with client() as api:
            response = await api.responses.parse(**request)
        await settle(session, reservation, response.usage)
        validate_response(response)
        if response.output_parsed is None:
            raise AIError("The model returned no usable structured answer. Try again.")
        return response.output_parsed
    except (APIError, ValidationError) as exc:
        raise safe_error(exc) from None


async def text_stream(session, user_id, instructions, messages, *, mock: str, model=None, budget=None):
    selected = checked_model(model)
    (budget or CallBudget()).take()
    s = get_settings()
    if s.ai_mode == "mock":
        for piece in re.findall(r"\S+\s*", mock):
            await asyncio.sleep(0)
            yield piece
        return
    request = {"model": selected, "instructions": instructions, "input": messages,
               "max_output_tokens": s.ai_max_output_tokens, "store": False}
    reservation = await reserve(session, user_id, "chat", selected, request, s.ai_max_output_tokens)
    try:
        completed = False
        async with client() as api:
            async with api.responses.stream(**request) as stream:
                async for event in stream:
                    if event.type == "response.output_text.delta":
                        yield event.delta
                    elif event.type in ("response.failed", "response.incomplete"):
                        await settle(session, reservation, event.response.usage)
                        raise AIError("The AI response did not finish. You can retry this message.")
                final = await stream.get_final_response()
                await settle(session, reservation, final.usage)
                validate_response(final)
                completed = bool(final.output_text.strip())
        if not completed:
            raise AIError("The AI returned no answer text. Try again.")
    except APIError as exc:
        raise safe_error(exc) from None


async def tool_response(session, user_id, instructions, messages, tools, budget: CallBudget, model=None):
    selected = checked_model(model)
    budget.take()
    s = get_settings()
    request = {"model": selected, "instructions": instructions, "input": messages, "tools": tools,
               "parallel_tool_calls": False, "max_output_tokens": s.ai_max_output_tokens, "store": False}
    reservation = await reserve(session, user_id, "agent", selected, request, s.ai_max_output_tokens)
    try:
        async with client() as api:
            response = await api.responses.create(**request)
        await settle(session, reservation, response.usage)
        validate_response(response)
        return response
    except APIError as exc:
        raise safe_error(exc) from None


def hash_embedding(text: str, dimensions: int = 1536) -> list[float]:
    """Deterministic lexical hash vectors for explicit mock mode, not semantic AI."""
    vector = [0.0] * dimensions
    for word in re.findall(r"\w+", text.casefold()):
        digest = hashlib.sha256(word.encode()).digest()
        vector[int.from_bytes(digest[:4], "big") % dimensions] += 1
    length = math.sqrt(sum(value * value for value in vector)) or 1
    return [value / length for value in vector]


async def embeddings(session, user_id, texts: list[str], budget: CallBudget | None = None):
    checked_model()
    (budget or CallBudget()).take()
    s = get_settings()
    if s.embedding_dimensions != 1536:
        raise AIError("This database schema requires 1536-dimensional embeddings. Check server configuration.")
    if s.ai_mode == "mock":
        return [hash_embedding(text) for text in texts]
    if not texts or len(texts) > 128 or sum(len(text.encode()) for text in texts) > 250_000:
        raise AIError("Embedding batch is too large. Split the document into smaller files.", 422)
    request = {"model": s.embedding_model, "input": texts, "dimensions": 1536}
    reservation = await reserve(session, user_id, "embeddings", s.embedding_model, request, 0)
    try:
        async with client() as api:
            result = await api.embeddings.create(**request)
        # Embedding usage uses prompt_tokens rather than Responses' input_tokens.
        from types import SimpleNamespace
        await settle(session, reservation, SimpleNamespace(input_tokens=result.usage.prompt_tokens, output_tokens=0))
        vectors = [item.embedding for item in sorted(result.data, key=lambda item: item.index)]
        if len(vectors) != len(texts) or any(len(vector) != 1536 for vector in vectors):
            raise AIError("The embedding provider returned an unexpected result.")
        return vectors
    except APIError as exc:
        raise safe_error(exc) from None


def embedding_identity():
    s = get_settings()
    return "mock-hash-v1" if s.ai_mode == "mock" else s.embedding_model
