"""Core, provider-independent Luma entities."""

from decimal import Decimal
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, model_validator

from luma.domain.base import AwareDateTime, DomainModel, TenantScopedModel
from luma.domain.enums import (
    ConfidenceLevel,
    Criticality,
    Environment,
    EventSeverity,
    EventState,
    EvidenceQuality,
    HypothesisStatus,
    IngestionSource,
    IntegrationStatus,
    InvestigationState,
    RedactionLevel,
    Sensitivity,
    TenantStatus,
)

Name = Annotated[str, Field(min_length=1, max_length=160)]
ShortText = Annotated[str, Field(min_length=1, max_length=512)]
LongText = Annotated[str, Field(min_length=1, max_length=4_000)]
TenantSlug = Annotated[
    str,
    Field(
        min_length=1,
        max_length=63,
        pattern=r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$",
    ),
]
ProviderName = Annotated[
    str,
    Field(min_length=2, max_length=32, pattern=r"^[a-z][a-z0-9_-]+$"),
]
Fingerprint = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
TagKey = Annotated[
    str,
    Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/-]*$"),
]
TagValue = Annotated[str, Field(max_length=256)]
Tags = Annotated[dict[TagKey, TagValue], Field(max_length=64)]
SecretRef = Annotated[
    str,
    Field(min_length=1, max_length=128, pattern=r"^env:LUMA_INGEST_SECRET_[A-Z0-9_]{1,64}$"),
]


class Tenant(TenantScopedModel):
    """Customer isolation and policy root."""

    slug: TenantSlug
    name: Name
    policy_version: Annotated[int, Field(ge=1)]
    status: TenantStatus = TenantStatus.ACTIVE
    created_at: AwareDateTime


class Resource(TenantScopedModel):
    """A namespaced operational target known to Luma."""

    resource_id: UUID
    provider: ProviderName
    external_id: Annotated[str, Field(min_length=1, max_length=256)]
    name: Name
    environment: Environment
    owner: Name | None = None
    criticality: Criticality
    tags: Tags = Field(default_factory=dict)


class Event(TenantScopedModel):
    """Normalized signal received from an authenticated source."""

    event_id: UUID
    source: ProviderName
    source_event_id: Annotated[str, Field(min_length=1, max_length=256)]
    resource_id: UUID
    severity: EventSeverity
    state: EventState
    title: ShortText
    occurred_at: AwareDateTime
    received_at: AwareDateTime
    labels: Tags = Field(default_factory=dict)


class InvestigationBudget(DomainModel):
    """Hard limits enforced by the orchestrator, never by the model."""

    max_rounds: Annotated[int, Field(ge=1, le=32)] = 8
    max_tool_calls: Annotated[int, Field(ge=1, le=100)] = 20
    timeout_seconds: Annotated[int, Field(ge=1, le=1_800)] = 180
    max_tokens: Annotated[int, Field(ge=1, le=1_000_000)] = 100_000
    max_cost_usd: Annotated[Decimal, Field(ge=Decimal("0"))] | None = None


class Investigation(TenantScopedModel):
    """Resumable investigation governed by a policy snapshot and budget."""

    investigation_id: UUID
    incident_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    resource_id: UUID
    state: InvestigationState
    policy_snapshot: Annotated[str, Field(min_length=1, max_length=128)]
    deadline: AwareDateTime
    model_version: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    budget: InvestigationBudget
    created_at: AwareDateTime
    updated_at: AwareDateTime

    @model_validator(mode="after")
    def validate_timeline(self) -> Self:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at cannot be earlier than created_at")
        if self.deadline <= self.created_at:
            raise ValueError("deadline must be later than created_at")
        return self


class EvidenceStatistics(DomainModel):
    """Deterministic, auditable numbers derived from a series. ``None`` means "not computable"."""

    points: Annotated[int, Field(ge=0)]
    samples: Annotated[int, Field(ge=0)]
    missing: Annotated[int, Field(ge=0)]
    minimum: float | None = None
    maximum: float | None = None
    mean: float | None = None
    p95: float | None = None
    last: float | None = None
    last_sample_at: AwareDateTime | None = None
    stale: bool = False
    baseline_mean: float | None = None
    baseline_delta_pct: float | None = None
    # Downsampled shape of the series for charts: bucket means in time order, None = no sample.
    sparkline: Annotated[tuple[float | None, ...], Field(max_length=60)] = ()

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.samples + self.missing != self.points:
            raise ValueError("samples and missing must add up to points")
        if len(self.sparkline) > self.points:
            raise ValueError("sparkline cannot have more buckets than points")
        if self.samples == 0 and any(
            value is not None for value in (self.minimum, self.maximum, self.mean, self.last)
        ):
            raise ValueError("statistics without samples cannot carry values")
        return self


class Evidence(TenantScopedModel):
    """Immutable observation with provenance and data-handling metadata."""

    evidence_id: UUID
    investigation_id: UUID
    resource_id: UUID
    source: ProviderName
    query_fingerprint: Fingerprint
    interval_start: AwareDateTime
    interval_end: AwareDateTime
    retrieved_at: AwareDateTime
    result_hash: Fingerprint
    quality: EvidenceQuality
    redaction: RedactionLevel
    sensitivity: Sensitivity
    source_ref: Annotated[str, Field(min_length=1, max_length=512)]
    summary: LongText
    unit: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    statistics: EvidenceStatistics | None = None

    @model_validator(mode="after")
    def validate_interval(self) -> Self:
        if self.interval_end < self.interval_start:
            raise ValueError("interval_end cannot be earlier than interval_start")
        return self


class Hypothesis(TenantScopedModel):
    """A testable claim linked only to persisted evidence identifiers."""

    hypothesis_id: UUID
    investigation_id: UUID
    claim: LongText
    status: HypothesisStatus
    confidence: ConfidenceLevel
    supports: tuple[UUID, ...] = ()
    refutes: tuple[UUID, ...] = ()
    missing: tuple[ShortText, ...] = ()
    reasoning_summary: Annotated[str, Field(min_length=1, max_length=2_000)]

    @model_validator(mode="after")
    def validate_evidence_sets(self) -> Self:
        overlap = set(self.supports) & set(self.refutes)
        if overlap:
            raise ValueError("the same evidence cannot support and refute a hypothesis")
        return self



class Integration(TenantScopedModel):
    """Authenticated webhook origin. Its credential, not the payload, defines the tenant.

    ``secret_ref`` names where the server resolves the signing secret; the secret itself is never
    stored in the database, logged or exposed to the model.
    """

    integration_id: UUID
    source: IngestionSource
    name: Name
    secret_ref: SecretRef
    status: IntegrationStatus = IntegrationStatus.ACTIVE
    created_at: AwareDateTime
