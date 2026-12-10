"""Closed, source-specific webhook schemas and their normalization.

Payloads are untrusted data. Schemas forbid unknown fields, so a payload cannot carry its own
``tenant_id`` or any other identity claim. Free-text annotations are not persisted in T04.
"""

from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from luma.domain import EventSeverity, EventState, IngestionSource
from luma.domain.base import AwareDateTime
from luma.ingestion.errors import PayloadRejected

MAX_FUTURE_SKEW = timedelta(minutes=5)
MAX_TITLE = 512

LabelKey = Annotated[
    str,
    Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/-]*$"),
]
LabelValue = Annotated[str, Field(max_length=256)]
Labels = Annotated[dict[LabelKey, LabelValue], Field(max_length=48)]


class SourcePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class NormalizedEvent(BaseModel):
    """Source-neutral event before tenant-scoped resource resolution."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    source: IngestionSource
    source_event_id: Annotated[str, Field(min_length=1, max_length=256)]
    resource_provider: Literal["zabbix", "prometheus"]
    resource_external_id: Annotated[str, Field(min_length=1, max_length=256)]
    severity: EventSeverity
    state: EventState
    title: Annotated[str, Field(min_length=1, max_length=MAX_TITLE)]
    occurred_at: AwareDateTime
    labels: Labels


# --- Zabbix ---------------------------------------------------------------------------------

ZABBIX_SEVERITY: dict[str, EventSeverity] = {
    "Not classified": EventSeverity.INFO,
    "Information": EventSeverity.INFO,
    "Warning": EventSeverity.WARNING,
    "Average": EventSeverity.HIGH,
    "High": EventSeverity.HIGH,
    "Disaster": EventSeverity.CRITICAL,
}


class ZabbixTag(SourcePayload):
    tag: LabelKey
    value: LabelValue = ""


class ZabbixEventPayload(SourcePayload):
    """Contract for the Luma Zabbix webhook media type (one problem or recovery per request)."""

    event_id: Annotated[str, Field(pattern=r"^[0-9]{1,20}$")]
    status: Literal["PROBLEM", "RESOLVED"]
    severity: Literal["Not classified", "Information", "Warning", "Average", "High", "Disaster"]
    host: Annotated[str, Field(min_length=1, max_length=256)]
    name: Annotated[str, Field(min_length=1, max_length=MAX_TITLE)]
    occurred_at: AwareDateTime
    tags: Annotated[list[ZabbixTag], Field(max_length=40)] = Field(default_factory=list)

    @field_validator("tags")
    @classmethod
    def unique_tags(cls, tags: list[ZabbixTag]) -> list[ZabbixTag]:
        names = [tag.tag for tag in tags]
        if len(names) != len(set(names)):
            raise ValueError("duplicate tag names are ambiguous")
        return tags


def normalize_zabbix(payload: ZabbixEventPayload) -> list[NormalizedEvent]:
    labels = {tag.tag: tag.value for tag in payload.tags}
    labels["zabbix.severity"] = payload.severity
    return [
        NormalizedEvent(
            source=IngestionSource.ZABBIX,
            source_event_id=f"{payload.event_id}:{payload.status.lower()}",
            resource_provider="zabbix",
            resource_external_id=payload.host,
            severity=ZABBIX_SEVERITY[payload.severity],
            state=EventState.OPEN if payload.status == "PROBLEM" else EventState.RESOLVED,
            title=payload.name,
            occurred_at=payload.occurred_at,
            labels=labels,
        )
    ]


# --- Prometheus Alertmanager (webhook version 4) --------------------------------------------

ALERTMANAGER_SEVERITY: dict[str, EventSeverity] = {
    "critical": EventSeverity.CRITICAL,
    "page": EventSeverity.CRITICAL,
    "high": EventSeverity.HIGH,
    "error": EventSeverity.HIGH,
    "warning": EventSeverity.WARNING,
    "info": EventSeverity.INFO,
    "none": EventSeverity.INFO,
}
FreeMap = Annotated[dict[str, Annotated[str, Field(max_length=4_096)]], Field(max_length=64)]


class AlertmanagerAlert(SourcePayload):
    status: Literal["firing", "resolved"]
    labels: Labels
    annotations: FreeMap = Field(default_factory=dict)
    starts_at: AwareDateTime = Field(alias="startsAt")
    ends_at: AwareDateTime = Field(alias="endsAt")
    generator_url: Annotated[str, Field(max_length=2_048)] = Field(
        default="", alias="generatorURL"
    )
    fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]


class AlertmanagerPayload(SourcePayload):
    version: Literal["4"]
    group_key: Annotated[str, Field(max_length=1_024)] = Field(alias="groupKey")
    truncated_alerts: Annotated[int, Field(ge=0)] = Field(default=0, alias="truncatedAlerts")
    status: Literal["firing", "resolved"]
    receiver: Annotated[str, Field(max_length=256)]
    group_labels: FreeMap = Field(default_factory=dict, alias="groupLabels")
    common_labels: FreeMap = Field(default_factory=dict, alias="commonLabels")
    common_annotations: FreeMap = Field(default_factory=dict, alias="commonAnnotations")
    external_url: Annotated[str, Field(max_length=2_048)] = Field(
        default="", alias="externalURL"
    )
    alerts: Annotated[list[AlertmanagerAlert], Field(min_length=1, max_length=100)]


def normalize_alertmanager(payload: AlertmanagerPayload) -> list[NormalizedEvent]:
    events: list[NormalizedEvent] = []
    for alert in payload.alerts:
        instance = alert.labels.get("instance")
        alertname = alert.labels.get("alertname")
        if not instance or not alertname:
            raise PayloadRejected
        firing = alert.status == "firing"
        severity = ALERTMANAGER_SEVERITY.get(
            alert.labels.get("severity", "").lower(), EventSeverity.WARNING
        )
        title = (alert.annotations.get("summary") or alertname)[:MAX_TITLE].strip() or alertname
        events.append(
            NormalizedEvent(
                source=IngestionSource.ALERTMANAGER,
                source_event_id=(
                    f"{alert.fingerprint}:{int(alert.starts_at.timestamp())}:{alert.status}"
                ),
                resource_provider="prometheus",
                resource_external_id=instance,
                severity=severity,
                state=EventState.OPEN if firing else EventState.RESOLVED,
                title=title,
                occurred_at=alert.starts_at if firing else alert.ends_at,
                labels=dict(alert.labels),
            )
        )
    return events


def parse_and_normalize(
    source: IngestionSource,
    body: bytes,
    now: datetime,
) -> list[NormalizedEvent]:
    """Validate an authenticated body against its source contract and normalize it."""
    try:
        if source is IngestionSource.ZABBIX:
            events = normalize_zabbix(ZabbixEventPayload.model_validate_json(body))
        else:
            events = normalize_alertmanager(AlertmanagerPayload.model_validate_json(body))
    except ValidationError as error:
        raise PayloadRejected from error

    for event in events:
        if event.occurred_at > now + MAX_FUTURE_SKEW:
            raise PayloadRejected
    if len({event.source_event_id for event in events}) != len(events):
        raise PayloadRejected
    return events
