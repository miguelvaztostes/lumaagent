"""Model provider selection by configuration.

``LUMA_MODEL_PROVIDER`` picks ``fake`` (default, CI), ``openai`` (default real provider) or
``anthropic``. Credentials are never read here: the official SDKs resolve them from their own
standard environment (``OPENAI_API_KEY`` / ``ANTHROPIC_API_KEY`` or an ``ant auth login``
profile), so no key passes through Luma code, logs or traces.
"""

import os
from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated

from pydantic import Field

from luma.domain.base import DomainModel
from luma.models.contracts import ModelClient


class ModelProvider(StrEnum):
    FAKE = "fake"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"


class ModelSettings(DomainModel):
    provider: ModelProvider = ModelProvider.FAKE
    model: Annotated[str, Field(max_length=128, pattern=r"^[A-Za-z0-9._:/-]*$")] = ""
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = 120.0
    effort: Annotated[str, Field(pattern=r"^(low|medium|high|xhigh|max)$")] = "high"

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "ModelSettings":
        source = os.environ if environ is None else environ
        values: dict[str, object] = {
            "provider": ModelProvider(
                source.get("LUMA_MODEL_PROVIDER", "fake").strip().lower() or "fake"
            ),
            "model": source.get("LUMA_MODEL_NAME", "").strip(),
        }
        if timeout := source.get("LUMA_MODEL_TIMEOUT_SECONDS", "").strip():
            values["timeout_seconds"] = float(timeout)
        if effort := source.get("LUMA_MODEL_EFFORT", "").strip():
            values["effort"] = effort
        return cls.model_validate(values)


def build_model_client(settings: ModelSettings) -> ModelClient:
    """Fail closed: a real provider without a model name is a configuration error.

    SDK retries are disabled; the guard owns retry, timeout and budget policy.
    """
    if settings.provider is ModelProvider.FAKE:
        raise ValueError("the fake provider is built by tests with a script, not from config")
    if settings.provider is ModelProvider.OPENAI:
        import openai

        from luma.models.openai_adapter import OpenAIModelClient

        if not settings.model:
            raise ValueError("LUMA_MODEL_NAME is required for the openai provider")
        return OpenAIModelClient(
            openai.OpenAI(timeout=settings.timeout_seconds, max_retries=0), settings.model
        )
    import anthropic

    from luma.models.anthropic_adapter import DEFAULT_ANTHROPIC_MODEL, AnthropicModelClient

    return AnthropicModelClient(
        anthropic.Anthropic(timeout=settings.timeout_seconds, max_retries=0),
        settings.model or DEFAULT_ANTHROPIC_MODEL,
        effort=settings.effort,  # type: ignore[arg-type]
    )
