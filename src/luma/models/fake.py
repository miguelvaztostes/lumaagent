"""Deterministic model for CI and offline development. No network, no credentials."""

import json
import threading
from collections.abc import Callable, Sequence
from typing import Any

from pydantic import BaseModel, ValidationError

from luma.models.contracts import (
    ModelOutputInvalid,
    ModelRequest,
    ModelResult,
    Usage,
)

Script = Callable[[ModelRequest], Any]


class FakeModelClient:
    """Replays scripted outputs (dicts, JSON strings, models, exceptions or callables)."""

    def __init__(self, script: Sequence[Any | Script], *, model: str = "fake-model@v1") -> None:
        self._script = list(script)
        self._model = model
        self._lock = threading.Lock()
        self.requests: list[ModelRequest] = []

    @property
    def model(self) -> str:
        return self._model

    def complete[OutputT: BaseModel](
        self, request: ModelRequest, output_type: type[OutputT]
    ) -> ModelResult[OutputT]:
        with self._lock:
            self.requests.append(request)
            if not self._script:
                raise ModelOutputInvalid("fake model script exhausted")
            step = self._script.pop(0)
        if callable(step) and not isinstance(step, type):
            step = step(request)
        if isinstance(step, BaseException):
            raise step
        try:
            if isinstance(step, BaseModel):
                output = output_type.model_validate(step.model_dump())
            elif isinstance(step, str):
                output = output_type.model_validate_json(step)
            else:
                output = output_type.model_validate(step)
        except ValidationError as error:
            raise ModelOutputInvalid("model output does not match the schema") from error
        text = json.dumps(output.model_dump(mode="json"))
        usage = Usage(
            input_tokens=sum(
                len(m.text) + sum(len(b.content) for b in m.untrusted) for m in request.messages
            )
            // 4
            + len(request.instructions) // 4,
            output_tokens=len(text) // 4,
        )
        return ModelResult(output=output, usage=usage, model=self._model, latency_ms=0)
