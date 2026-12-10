"""Replaceable model clients with structured inputs and outputs."""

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
    Role,
    ToolSchema,
    UntrustedBlock,
    Usage,
)
from luma.models.fake import FakeModelClient
from luma.models.guard import GuardedModelClient, InMemoryTraceSink, ModelTrace, TraceSink
from luma.models.settings import ModelProvider, ModelSettings, build_model_client

__all__ = [
    "FakeModelClient",
    "GuardedModelClient",
    "InMemoryTraceSink",
    "Message",
    "ModelBudgetExceeded",
    "ModelClient",
    "ModelError",
    "ModelOutputInvalid",
    "ModelProvider",
    "ModelRefused",
    "ModelRequest",
    "ModelResult",
    "ModelSettings",
    "ModelTimeout",
    "ModelTrace",
    "ModelUnavailable",
    "Role",
    "ToolSchema",
    "TraceSink",
    "UntrustedBlock",
    "Usage",
    "build_model_client",
]
