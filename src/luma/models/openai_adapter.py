"""OpenAI adapter (default provider), using the Responses API with strict JSON-schema output."""

import time
from typing import Any

import openai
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


class OpenAIModelClient:
    def __init__(self, client: Any, model: str) -> None:
        if not model:
            raise ValueError("an OpenAI model name is required")
        self._client = client
        self._model = model

    @property
    def model(self) -> str:
        return self._model

    def complete[OutputT: BaseModel](
        self, request: ModelRequest, output_type: type[OutputT]
    ) -> ModelResult[OutputT]:
        started = time.monotonic()
        try:
            response = self._client.responses.create(
                model=self._model,
                instructions=render_system(request),
                input=[
                    {"role": message.role.value, "content": render_message_text(message)}
                    for message in request.messages
                ],
                max_output_tokens=request.max_output_tokens,
                store=False,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": output_type.__name__[:64],
                        "schema": strict_json_schema(output_type),
                        "strict": True,
                    }
                },
            )
        except openai.OpenAIError as error:
            raise_mapped(openai, error)

        if getattr(response, "status", "completed") != "completed":
            raise ModelOutputInvalid("model output was incomplete")
        for item in getattr(response, "output", None) or ():
            for part in getattr(item, "content", None) or ():
                if getattr(part, "type", None) == "refusal":
                    raise ModelRefused("model provider declined the request")

        output = parse_output(response.output_text or "", output_type)
        usage = getattr(response, "usage", None)
        return ModelResult(
            output=output,
            usage=Usage(
                input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
                output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            ),
            model=str(getattr(response, "model", None) or self._model),
            latency_ms=int((time.monotonic() - started) * 1000),
        )
