"""Shared plumbing for real provider adapters: error mapping and output validation."""

import json
from types import ModuleType
from typing import NoReturn

from pydantic import BaseModel, ValidationError

from luma.models.contracts import (
    ModelError,
    ModelOutputInvalid,
    ModelTimeout,
    ModelUnavailable,
)

TRANSIENT_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504, 529})


def raise_mapped(sdk: ModuleType, error: Exception) -> NoReturn:
    """Translate SDK errors into generic model errors without leaking provider payloads."""
    if isinstance(error, sdk.APITimeoutError):
        raise ModelTimeout("model provider timed out") from None
    if isinstance(error, sdk.APIConnectionError):
        raise ModelUnavailable("model provider unreachable") from None
    if isinstance(error, sdk.APIStatusError):
        status = int(error.status_code)
        if status in TRANSIENT_STATUS:
            raise ModelUnavailable(f"model provider transient status {status}") from None
        raise ModelError(f"model provider rejected request with status {status}") from None
    raise error


def parse_output[OutputT: BaseModel](text: str, output_type: type[OutputT]) -> OutputT:
    try:
        return output_type.model_validate(json.loads(text))
    except (ValueError, ValidationError):
        raise ModelOutputInvalid("model output did not match the schema") from None
