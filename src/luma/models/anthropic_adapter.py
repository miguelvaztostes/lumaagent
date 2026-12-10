"""Anthropic Claude adapter (alternative provider), using structured JSON output."""

import time
from typing import Any, Literal

import anthropic
from pydantic import BaseModel

from luma.models.contracts import (
    ModelOutputInvalid,
    ModelRefused,
    ModelRequest,
    ModelResult,
    Usage,
)
from luma.models.providers import parse_output, raise_mapped
from luma.models.render import render_message_text, render_system, strict_json_schema

DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
Effort = Literal["low", "medium", "high", "xhigh", "max"]


class AnthropicModelClient:
    """Thinking stays adaptive (the model default); depth is set via effort.

    With ``refusal_fallback`` the API re-runs a declined request on a fallback model chosen by
    the server. A refusal that survives the fallback becomes ``ModelRefused``.
    """

    def __init__(
        self,
        client: Any,
        model: str = DEFAULT_ANTHROPIC_MODEL,
        *,
        effort: Effort = "high",
        refusal_fallback: bool = True,
    ) -> None:
        if not model:
            raise ValueError("an Anthropic model name is required")
        self._client = client
        self._model = model
        self._effort = effort
        self._refusal_fallback = refusal_fallback

    @property
    def model(self) -> str:
        return self._model

    def complete[OutputT: BaseModel](
        self, request: ModelRequest, output_type: type[OutputT]
    ) -> ModelResult[OutputT]:
        started = time.monotonic()
        params: dict[str, Any] = {
            "model": self._model,
            "max_tokens": request.max_output_tokens,
            "system": render_system(request),
            "messages": [
                {"role": message.role.value, "content": render_message_text(message)}
                for message in request.messages
            ],
            "output_config": {
                "effort": self._effort,
                "format": {"type": "json_schema", "schema": strict_json_schema(output_type)},
            },
        }
        try:
            if self._refusal_fallback:
                response = self._client.beta.messages.create(
                    betas=[FALLBACK_BETA], fallbacks="default", **params
                )
            else:
                response = self._client.messages.create(**params)
        except anthropic.AnthropicError as error:
            raise_mapped(anthropic, error)

        if response.stop_reason == "refusal":
            raise ModelRefused("model provider declined the request")
        if response.stop_reason == "max_tokens":
            raise ModelOutputInvalid("model output was truncated")
        text = next(
            (block.text for block in response.content if getattr(block, "type", None) == "text"),
            "",
        )
        output = parse_output(text, output_type)
        usage = response.usage
        return ModelResult(
            output=output,
            usage=Usage(
                input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
                output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            ),
            model=str(getattr(response, "model", None) or self._model),
            latency_ms=int((time.monotonic() - started) * 1000),
        )
