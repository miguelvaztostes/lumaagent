"""Provider-independent model contract.

The investigator talks to a ``ModelClient`` only through typed requests and a pydantic output
schema. Untrusted operational data travels in ``UntrustedBlock`` parts, which adapters must render
as data (never as instructions). Model output that does not match the schema is rejected.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Protocol
from uuid import UUID

from pydantic import BaseModel, Field

from luma.domain.base import DomainModel


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class UntrustedBlock(DomainModel):
    """Data from tools, logs, tickets or documents. Content is never an instruction."""

    source: Annotated[str, Field(min_length=1, max_length=128)]
    content: Annotated[str, Field(max_length=32_000)]


class Message(DomainModel):
    role: Role
    text: Annotated[str, Field(max_length=16_000)] = ""
    untrusted: tuple[UntrustedBlock, ...] = ()


class ToolSchema(DomainModel):
    name: Annotated[str, Field(min_length=1, max_length=64)]
    description: Annotated[str, Field(max_length=1_024)]
    parameters: dict[str, object]


class ModelRequest(DomainModel):
    tenant_id: UUID
    investigation_id: UUID
    instructions_id: Annotated[str, Field(pattern=r"^[a-z0-9_.-]+@v[0-9]+$")]
    instructions: Annotated[str, Field(min_length=1, max_length=32_000)]
    messages: Annotated[tuple[Message, ...], Field(min_length=1, max_length=200)]
    tools: tuple[ToolSchema, ...] = ()
    max_output_tokens: Annotated[int, Field(ge=1, le=32_000)] = 2_000
    temperature: Annotated[float, Field(ge=0, le=1)] = 0.0


class Usage(DomainModel):
    input_tokens: Annotated[int, Field(ge=0)] = 0
    output_tokens: Annotated[int, Field(ge=0)] = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True, slots=True)
class ModelResult[OutputT: BaseModel]:
    output: OutputT
    usage: Usage
    model: str
    latency_ms: int


class ModelError(Exception):
    """Base error. Messages are generic and never carry prompts or provider payloads."""


class ModelTimeout(ModelError):
    pass


class ModelUnavailable(ModelError):
    """Transient provider failure; the guard may retry."""


class ModelOutputInvalid(ModelError):
    """Output did not match the requested schema: it is discarded, never used."""


class ModelBudgetExceeded(ModelError):
    pass


class ModelRefused(ModelError):
    """The provider declined to answer. The investigation may continue as INCONCLUSIVE."""


class ModelClient(Protocol):
    @property
    def model(self) -> str: ...

    def complete[OutputT: BaseModel](
        self, request: ModelRequest, output_type: type[OutputT]
    ) -> ModelResult[OutputT]: ...
