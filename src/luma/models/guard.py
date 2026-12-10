"""Guards every model call: redaction, token budget, bounded retries, timeout and sanitized
tracing. The guard, not the model, enforces limits."""

import hashlib
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel

from luma.evidence.redaction import redact
from luma.models.contracts import (
    Message,
    ModelBudgetExceeded,
    ModelClient,
    ModelError,
    ModelOutputInvalid,
    ModelRefused,
    ModelRequest,
    ModelResult,
    ModelTimeout,
    ModelUnavailable,
    UntrustedBlock,
)


@dataclass(frozen=True, slots=True)
class ModelTrace:
    """What may be traced: no prompt or output content, only hashes and counters."""

    tenant_id: UUID
    investigation_id: UUID
    model: str
    instructions_id: str
    request_sha256: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    attempts: int
    outcome: str
    at: datetime


class TraceSink(Protocol):
    def record(self, trace: ModelTrace) -> None: ...


class InMemoryTraceSink:
    def __init__(self) -> None:
        self.traces: list[ModelTrace] = []

    def record(self, trace: ModelTrace) -> None:
        self.traces.append(trace)


def _redact_message(message: Message) -> Message:
    return message.model_copy(
        update={
            "text": redact(message.text).text,
            "untrusted": tuple(
                UntrustedBlock(source=block.source, content=redact(block.content).text)
                for block in message.untrusted
            ),
        }
    )


def _fingerprint(request: ModelRequest) -> str:
    return hashlib.sha256(request.model_dump_json().encode()).hexdigest()


class GuardedModelClient:
    def __init__(
        self,
        inner: ModelClient,
        *,
        traces: TraceSink,
        timeout_seconds: float = 60.0,
        max_attempts: int = 2,
        backoff_seconds: float = 0.5,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._inner = inner
        self._traces = traces
        self._timeout = timeout_seconds
        self._attempts = max_attempts
        self._backoff = backoff_seconds
        self._clock = clock
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="luma-model")
        self._spent: dict[tuple[UUID, UUID], int] = {}
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return self._inner.model

    def tokens_used(self, tenant_id: UUID, investigation_id: UUID) -> int:
        with self._lock:
            return self._spent.get((tenant_id, investigation_id), 0)

    def complete[OutputT: BaseModel](
        self,
        request: ModelRequest,
        output_type: type[OutputT],
        *,
        token_budget: int,
    ) -> ModelResult[OutputT]:
        key = (request.tenant_id, request.investigation_id)
        spent = self.tokens_used(*key)
        if spent + request.max_output_tokens > token_budget:
            self._trace(request, None, 0, 0, "budget_exceeded")
            raise ModelBudgetExceeded("token budget exhausted for this investigation")

        safe = request.model_copy(
            update={"messages": tuple(_redact_message(m) for m in request.messages)}
        )
        attempts = 0
        started = time.monotonic()
        while True:
            attempts += 1
            future = self._executor.submit(self._inner.complete, safe, output_type)
            try:
                result = future.result(timeout=self._timeout)
            except FutureTimeout:
                future.cancel()
                self._trace(request, None, attempts, started, "timeout")
                raise ModelTimeout("model call timed out") from None
            except ModelUnavailable:
                if attempts < self._attempts:
                    time.sleep(self._backoff * attempts)
                    continue
                self._trace(request, None, attempts, started, "unavailable")
                raise
            except ModelOutputInvalid:
                self._trace(request, None, attempts, started, "invalid_output")
                raise
            except ModelRefused:
                self._trace(request, None, attempts, started, "refused")
                raise
            except ModelError:
                self._trace(request, None, attempts, started, "error")
                raise
            except Exception as error:
                self._trace(request, None, attempts, started, "error")
                raise ModelUnavailable("model provider failed") from error
            break

        if not isinstance(result.output, output_type):
            self._trace(request, None, attempts, started, "invalid_output")
            raise ModelOutputInvalid("model output does not match the schema")
        with self._lock:
            self._spent[key] = self._spent.get(key, 0) + result.usage.total
        self._trace(request, result, attempts, started, "ok")
        return result

    def _trace(
        self,
        request: ModelRequest,
        result: ModelResult[BaseModel] | ModelResult[Any] | None,
        attempts: int,
        started: float,
        outcome: str,
    ) -> None:
        self._traces.record(
            ModelTrace(
                tenant_id=request.tenant_id,
                investigation_id=request.investigation_id,
                model=self._inner.model,
                instructions_id=request.instructions_id,
                request_sha256=_fingerprint(request),
                input_tokens=result.usage.input_tokens if result else 0,
                output_tokens=result.usage.output_tokens if result else 0,
                latency_ms=int((time.monotonic() - started) * 1000) if started else 0,
                attempts=attempts,
                outcome=outcome,
                at=self._clock(),
            )
        )
