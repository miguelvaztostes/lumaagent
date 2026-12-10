"""Shared validation primitives for domain contracts."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict


def require_aware_datetime(value: datetime) -> datetime:
    """Reject timestamps that cannot be unambiguously converted to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")
    return value


AwareDateTime = Annotated[datetime, AfterValidator(require_aware_datetime)]


class DomainModel(BaseModel):
    """Strict, immutable base for persisted domain values."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        str_strip_whitespace=True,
    )


class TenantScopedModel(DomainModel):
    """Base for records that must never cross a tenant boundary."""

    tenant_id: UUID

