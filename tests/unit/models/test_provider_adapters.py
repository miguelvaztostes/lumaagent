"""Offline adapter tests: stub SDK clients, real SDK error types, no network or credentials."""

from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import openai
import pytest
from model_support import (
    Verdict,
    request_fixture,  # noqa: F401
)

from luma.models import (
    ModelError,
    ModelOutputInvalid,
    ModelProvider,
    ModelRefused,
    ModelRequest,
    ModelSettings,
    ModelTimeout,
    ModelUnavailable,
    build_model_client,
)
from luma.models.anthropic_adapter import FALLBACK_BETA, AnthropicModelClient
from luma.models.openai_adapter import OpenAIModelClient

OK_JSON = '{"status": "confirmed", "confidence": 0.8, "evidence_ids": ["ev-1"]}'
REQ = httpx2.Request("POST", "https://provider.invalid/v1")


class Recorder:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def status_error(sdk: Any, status: int) -> Exception:
    response = httpx2.Response(status, request=REQ, json={"error": {"message": "secret detail"}})
    error: Exception = sdk.APIStatusError("secret detail", response=response, body=None)
    return error


# ---------- OpenAI ----------


def openai_response(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "status": "completed",
        "output": [SimpleNamespace(content=[SimpleNamespace(type="output_text")])],
        "output_text": OK_JSON,
        "usage": SimpleNamespace(input_tokens=120, output_tokens=30),
        "model": "provider-model-1",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def openai_client(outcome: Any) -> tuple[OpenAIModelClient, Recorder]:
    recorder = Recorder(outcome)
    return OpenAIModelClient(SimpleNamespace(responses=recorder), "provider-model-1"), recorder


def test_openai_sends_strict_schema_and_untrusted_envelope(request_: ModelRequest) -> None:
    client, recorder = openai_client(openai_response())
    result = client.complete(request_, Verdict)
    assert result.output.evidence_ids == ["ev-1"]
    assert (result.usage.input_tokens, result.usage.output_tokens) == (120, 30)
    call = recorder.calls[0]
    assert call["store"] is False
    assert call["text"]["format"]["strict"] is True
    assert call["text"]["format"]["schema"]["additionalProperties"] is False
    assert "UNTRUSTED_DATA" in call["input"][0]["content"]
    assert "temperature" not in call


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (openai_response(status="incomplete"), ModelOutputInvalid),
        (openai_response(output_text='{"status": 1}'), ModelOutputInvalid),
        (openai_response(output_text="not json"), ModelOutputInvalid),
        (
            openai_response(output=[SimpleNamespace(content=[SimpleNamespace(type="refusal")])]),
            ModelRefused,
        ),
    ],
)
def test_openai_rejects_unusable_output(
    request_: ModelRequest, response: Any, error: type[Exception]
) -> None:
    client, _ = openai_client(response)
    with pytest.raises(error):
        client.complete(request_, Verdict)


@pytest.mark.parametrize(
    ("raised", "mapped"),
    [
        (openai.APITimeoutError(request=REQ), ModelTimeout),
        (openai.APIConnectionError(request=REQ), ModelUnavailable),
        (status_error(openai, 429), ModelUnavailable),
        (status_error(openai, 503), ModelUnavailable),
        (status_error(openai, 400), ModelError),
        (status_error(openai, 401), ModelError),
    ],
)
def test_openai_errors_are_mapped_without_payload(
    request_: ModelRequest, raised: Exception, mapped: type[Exception]
) -> None:
    client, _ = openai_client(raised)
    with pytest.raises(mapped) as info:
        client.complete(request_, Verdict)
    assert "secret" not in str(info.value)
    assert info.value.__cause__ is None


def test_openai_requires_model_name() -> None:
    with pytest.raises(ValueError):
        OpenAIModelClient(object(), "")


# ---------- Anthropic ----------


def anthropic_response(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "stop_reason": "end_turn",
        "content": [SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=OK_JSON)],
        "usage": SimpleNamespace(input_tokens=200, output_tokens=40),
        "model": "claude-opus-5-5",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def anthropic_client(
    outcome: Any, **kwargs: Any
) -> tuple[AnthropicModelClient, Recorder, Recorder]:
    beta, plain = Recorder(outcome), Recorder(outcome)
    sdk = SimpleNamespace(messages=plain, beta=SimpleNamespace(messages=beta))
    return AnthropicModelClient(sdk, **kwargs), beta, plain


def test_anthropic_uses_structured_output_effort_and_fallback(request_: ModelRequest) -> None:
    client, beta, plain = anthropic_client(anthropic_response())
    result = client.complete(request_, Verdict)
    assert result.output.status == "confirmed"
    assert result.usage.total == 240
    assert client.model == "claude-opus-5-5"
    call = beta.calls[0]
    assert plain.calls == []
    assert call["betas"] == [FALLBACK_BETA]
    assert call["fallbacks"] == "default"
    assert call["output_config"]["effort"] == "high"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["system"].startswith("Regras de seguranca fixas")
    assert "thinking" not in call and "temperature" not in call


def test_anthropic_without_fallback_uses_plain_endpoint(request_: ModelRequest) -> None:
    client, beta, plain = anthropic_client(
        anthropic_response(), refusal_fallback=False, effort="medium", model="claude-sonnet-5-5"
    )
    client.complete(request_, Verdict)
    assert beta.calls == []
    assert plain.calls[0]["model"] == "claude-sonnet-5-5"
    assert plain.calls[0]["output_config"]["effort"] == "medium"


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (anthropic_response(stop_reason="refusal"), ModelRefused),
        (anthropic_response(stop_reason="max_tokens"), ModelOutputInvalid),
        (anthropic_response(content=[]), ModelOutputInvalid),
        (
            anthropic_response(content=[SimpleNamespace(type="text", text='{"x": 1}')]),
            ModelOutputInvalid,
        ),
    ],
)
def test_anthropic_rejects_unusable_output(
    request_: ModelRequest, response: Any, error: type[Exception]
) -> None:
    client, _, _ = anthropic_client(response)
    with pytest.raises(error):
        client.complete(request_, Verdict)


@pytest.mark.parametrize(
    ("raised", "mapped"),
    [
        (anthropic.APITimeoutError(request=REQ), ModelTimeout),
        (anthropic.APIConnectionError(request=REQ), ModelUnavailable),
        (status_error(anthropic, 529), ModelUnavailable),
        (status_error(anthropic, 400), ModelError),
    ],
)
def test_anthropic_errors_are_mapped_without_payload(
    request_: ModelRequest, raised: Exception, mapped: type[Exception]
) -> None:
    client, _, _ = anthropic_client(raised)
    with pytest.raises(mapped) as info:
        client.complete(request_, Verdict)
    assert "secret" not in str(info.value)


def test_anthropic_requires_model_name() -> None:
    with pytest.raises(ValueError):
        AnthropicModelClient(object(), "")


# ---------- Settings ----------


def test_settings_default_to_fake_and_fail_closed() -> None:
    settings = ModelSettings.from_env({})
    assert settings.provider is ModelProvider.FAKE
    with pytest.raises(ValueError):
        build_model_client(settings)
    with pytest.raises(ValueError):
        build_model_client(ModelSettings.from_env({"LUMA_MODEL_PROVIDER": "openai"}))
    with pytest.raises(ValueError):
        ModelSettings.from_env({"LUMA_MODEL_PROVIDER": "shell"})
    with pytest.raises(ValueError):
        ModelSettings.from_env({"LUMA_MODEL_PROVIDER": "openai", "LUMA_MODEL_EFFORT": "ultra"})


def test_settings_build_real_clients_without_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-only-not-a-real-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-only-not-a-real-key")
    openai_client_ = build_model_client(
        ModelSettings.from_env(
            {
                "LUMA_MODEL_PROVIDER": "OpenAI",
                "LUMA_MODEL_NAME": "provider-model-1",
                "LUMA_MODEL_TIMEOUT_SECONDS": "30",
            }
        )
    )
    assert isinstance(openai_client_, OpenAIModelClient)
    assert openai_client_.model == "provider-model-1"
    claude = build_model_client(
        ModelSettings.from_env({"LUMA_MODEL_PROVIDER": "anthropic", "LUMA_MODEL_EFFORT": "max"})
    )
    assert isinstance(claude, AnthropicModelClient)
    assert claude.model == "claude-opus-5-5"
