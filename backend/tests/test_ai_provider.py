"""No-network provider tests: request integrity, structured parsing and daily caps."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from openai import APIConnectionError, AuthenticationError, BadRequestError, RateLimitError
from pydantic import SecretStr
from redis.exceptions import RedisError
from sqlalchemy import select

from app.models.ai import AIUsage
from app.models.core import User
from app.schemas.ai import TextOutput
from app.services import provider


class Context:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, *args):
        return False


@pytest.fixture(autouse=True)
def forbid_actual_sdk(monkeypatch):
    constructor = MagicMock(side_effect=AssertionError("Live OpenAI requests are forbidden in these tests"))
    monkeypatch.setattr(provider, "AsyncOpenAI", constructor)
    return constructor


@pytest.fixture
async def user(session):
    row = User(email=f"provider-{uuid4()}@example.com", hashed_password="not-a-real-login", name="Test")
    session.add(row)
    await session.commit()
    return row


@pytest.fixture
def configured(monkeypatch):
    settings = provider.get_settings().model_copy(update={"ai_mode": "openai", "openai_api_key": SecretStr("fake-private-test-key")})
    monkeypatch.setattr(provider, "get_settings", lambda: settings)
    return settings


def output(*, text="Useful answer", status="completed", refusal=False):
    return SimpleNamespace(status=status, output_text=text, output_parsed=TextOutput(content=text) if text else None,
        output=[SimpleNamespace(content=[SimpleNamespace(type="refusal" if refusal else "output_text")])],
        usage=SimpleNamespace(input_tokens=25, output_tokens=7))


@pytest.fixture
def fake_api(monkeypatch):
    api = SimpleNamespace(responses=SimpleNamespace(parse=AsyncMock(return_value=output()), create=AsyncMock(return_value=output()), stream=MagicMock()),
                          embeddings=SimpleNamespace(create=AsyncMock()))
    monkeypatch.setattr(provider, "client", lambda: Context(api))
    return api


async def generate(session, user, **kwargs):
    return await provider.structured(session, user.id, "Preserve the user's facts.", {"content": "user source"}, TextOutput,
                                     mock={"content": "Mock only"}, **kwargs)


async def test_real_request_uses_responses_schema_no_storage_and_records_actual_usage(session, user, configured, fake_api):
    result = await generate(session, user)
    assert result.content == "Useful answer"
    request = fake_api.responses.parse.call_args.kwargs
    assert request["store"] is False
    assert request["text_format"] is TextOutput
    assert request["model"] == configured.openai_model
    assert request["max_output_tokens"] == configured.ai_max_output_tokens
    assert "user source" in request["input"]
    assert "fake-private-test-key" not in str(request)
    rows = (await session.scalars(select(AIUsage))).all()
    assert len(rows) == 1
    assert rows[0].input_tokens == 25 and rows[0].output_tokens == 7
    assert rows[0].status == "completed"
    assert rows[0].estimated_cost_usd == pytest.approx(provider.price(25, 7))


@pytest.mark.parametrize("variant", ["incomplete", "refusal", "empty", "unparsed"])
async def test_invalid_provider_outputs_fail_without_pretending_success(session, user, configured, fake_api, variant):
    response = output(status="incomplete" if variant == "incomplete" else "completed", refusal=variant == "refusal", text="" if variant == "empty" else "Some text")
    if variant == "unparsed":
        response.output_parsed = None
    fake_api.responses.parse.return_value = response
    with pytest.raises(provider.AIError):
        await generate(session, user)
    record = await session.scalar(select(AIUsage))
    assert record.input_tokens == 25  # Actual known usage still counts for invalid answers.


@pytest.mark.parametrize("error_type", [AuthenticationError, RateLimitError, BadRequestError, APIConnectionError])
async def test_provider_errors_are_sanitized_and_reservation_retained(session, user, configured, fake_api, error_type):
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    private = "PRIVATE DETAIL fake-private-test-key"
    if error_type is APIConnectionError:
        error = error_type(message=private, request=request)
    else:
        error = error_type(private, response=httpx.Response(400, request=request), body={"private": private})
    fake_api.responses.parse.side_effect = error
    with pytest.raises(provider.AIError) as caught:
        await generate(session, user)
    assert private not in str(caught.value.detail)
    assert "fake-private-test-key" not in str(caught.value.detail)
    record = await session.scalar(select(AIUsage))
    assert record.status == "reserved"
    assert record.input_tokens > 0 and record.output_tokens == configured.ai_max_output_tokens


@pytest.mark.parametrize("setting", ["ai_daily_token_limit", "ai_daily_budget_usd"])
async def test_daily_cap_blocks_before_provider_call(session, user, configured, fake_api, setting):
    setattr(configured, setting, 1 if setting.endswith("limit") else 0.0000001)
    with pytest.raises(provider.AIError) as error:
        await generate(session, user)
    assert error.value.status_code == 429
    fake_api.responses.parse.assert_not_called()
    assert (await session.scalars(select(AIUsage))).all() == []


async def test_reserved_requests_count_toward_subsequent_calls(session, user, configured, fake_api):
    configured.ai_daily_token_limit = 2500
    fake_api.responses.parse.side_effect = APIConnectionError(request=httpx.Request("POST", "https://api.openai.com"))
    with pytest.raises(provider.AIError):
        await generate(session, user)
    fake_api.responses.parse.side_effect = None
    with pytest.raises(provider.AIError) as error:
        await generate(session, user)
    assert error.value.status_code == 429
    assert fake_api.responses.parse.call_count == 1


async def test_mock_generation_is_free_and_never_uses_sdk(session, user, forbid_actual_sdk):
    result = await generate(session, user)
    assert result.content == "Mock only"
    forbid_actual_sdk.assert_not_called()
    assert (await provider.usage_summary(session, user.id))["tokens_used"] == 0


@pytest.mark.parametrize("case", ["missing_key", "disabled", "unapproved_model"])
async def test_configuration_errors_precede_sdk(session, user, configured, fake_api, case):
    kwargs = {}
    if case == "missing_key":
        configured.openai_api_key = SecretStr("")
    elif case == "disabled":
        configured.ai_mode = "disabled"
    else:
        kwargs["model"] = "not-approved-model"
    with pytest.raises(provider.AIError):
        await generate(session, user, **kwargs)
    fake_api.responses.parse.assert_not_called()


class FakeStream:
    def __init__(self, final, events=None):
        self.final = final
        self.events = events or [SimpleNamespace(type="response.output_text.delta", delta="Hello "), SimpleNamespace(type="response.output_text.delta", delta="world")]

    async def __aiter__(self):
        for item in self.events:
            yield item

    async def get_final_response(self):
        return self.final


async def test_real_sse_stream_handles_deltas_and_settles_usage(session, user, configured, fake_api):
    fake_api.responses.stream.return_value = Context(FakeStream(output(text="Hello world")))
    pieces = [part async for part in provider.text_stream(session, user.id, "Be helpful", [{"role": "user", "content": "Hello"}], mock="mock")]
    assert pieces == ["Hello ", "world"]
    assert fake_api.responses.stream.call_args.kwargs["store"] is False
    assert (await session.scalar(select(AIUsage))).status == "completed"


@pytest.mark.parametrize("final", [output(text=""), output(status="incomplete"), output(refusal=True)])
async def test_stream_final_validation_rejects_empty_refused_incomplete(session, user, configured, fake_api, final):
    fake_api.responses.stream.return_value = Context(FakeStream(final))
    with pytest.raises(provider.AIError):
        _ = [part async for part in provider.text_stream(session, user.id, "Answer", [], mock="mock")]


async def test_embeddings_use_real_usage_and_correct_dimensions(session, user, configured, fake_api):
    fake_api.embeddings.create.return_value = SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.0] * 1536)], usage=SimpleNamespace(prompt_tokens=9))
    vectors = await provider.embeddings(session, user.id, ["source passage"])
    assert len(vectors[0]) == 1536
    assert fake_api.embeddings.create.call_args.kwargs["model"] == configured.embedding_model
    assert (await session.scalar(select(AIUsage))).input_tokens == 9


async def test_rate_limit_production_fails_closed_and_dev_fallback_is_bounded(monkeypatch, configured):
    redis = SimpleNamespace(eval=AsyncMock(side_effect=RedisError("offline")))
    monkeypatch.setattr(provider.Redis, "from_url", lambda *args, **kwargs: Context(redis))
    configured.environment = "production"
    with pytest.raises(provider.AIError) as error:
        await provider.rate_limit(uuid4())
    assert error.value.status_code == 503
    configured.environment = "test"
    user = uuid4()
    for _ in range(30):
        await provider.rate_limit(user)
    with pytest.raises(provider.AIError) as error:
        await provider.rate_limit(user)
    assert error.value.status_code == 429


def test_call_budget_limits_nested_work():
    budget = provider.CallBudget(remaining=1)
    budget.take()
    with pytest.raises(provider.AIError):
        budget.take()
    with pytest.raises(provider.AIError):
        provider.CallBudget(deadline=0.001).take()
