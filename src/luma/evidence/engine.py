"""Evidence Engine: turns a connector result into an immutable, provenance-carrying record.

- ``query_fingerprint`` identifies *what* was asked (provider, capability, tool, target, args).
- ``result_hash`` identifies *what came back*; identical data yields the same hash.
- Quality is derived deterministically from status, coverage, freshness and truncation.
- Text is redacted before persistence. Missing data is explicit, never zero.
- Errors and unsupported capabilities are gaps, not evidence: ``build`` refuses them.
"""

import hashlib
import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session, sessionmaker

from luma.connectors import Capability, ConnectorResult, ResultStatus
from luma.domain import (
    Evidence,
    EvidenceQuality,
    EvidenceStatistics,
    RedactionLevel,
    Resource,
)
from luma.evidence.redaction import combine, redact
from luma.evidence.statistics import compute, coverage
from luma.persistence import EvidenceRepository, tenant_transaction

MIN_VALID_COVERAGE = 0.8
DEFAULT_STALE_AFTER = timedelta(minutes=10)
MAX_SUMMARY = 4_000


class NotEvidence(ValueError):
    """Raised for ERROR/UNSUPPORTED results: callers must record them as gaps."""


def canonical_hash(payload: Any) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def query_fingerprint(
    *,
    tenant_id: UUID,
    resource: Resource,
    capability: Capability,
    tool: str,
    tool_version: int,
    arguments: Mapping[str, Any],
) -> str:
    return canonical_hash(
        {
            "tenant": str(tenant_id),
            "provider": resource.provider,
            "external_id": resource.external_id,
            "capability": capability.value,
            "tool": tool,
            "tool_version": tool_version,
            "arguments": dict(arguments),
        }
    )


def result_hash(result: ConnectorResult) -> str:
    return canonical_hash(
        {
            "status": result.status.value,
            "capability": result.capability.value,
            "provider": result.provider,
            "unit": result.unit,
            "points": [[point.at.isoformat(), point.value] for point in result.points],
            "alerts": [alert.model_dump(mode="json") for alert in result.alerts],
            "attributes": dict(sorted(result.attributes.items())),
            "truncated": result.truncated,
        }
    )


def _fmt(value: float | None) -> str:
    return "n/d" if value is None else f"{value:g}"


def _metric_summary(label: str, unit: str | None, stats: EvidenceStatistics) -> str:
    unit_text = f" ({unit})" if unit else ""
    if stats.samples == 0:
        return (
            f"{label}{unit_text}: sem amostras em {stats.points} pontos da janela. "
            "Ausencia de dados nao equivale a zero."
        )
    text = (
        f"{label}{unit_text}: {stats.samples} de {stats.points} pontos com amostra; "
        f"min {_fmt(stats.minimum)}, max {_fmt(stats.maximum)}, media {_fmt(stats.mean)}, "
        f"p95 {_fmt(stats.p95)}, ultimo {_fmt(stats.last)}."
    )
    if stats.missing:
        text += f" {stats.missing} pontos sem amostra (lacuna, nao zero)."
    if stats.baseline_delta_pct is not None:
        text += (
            f" Media {_fmt(stats.baseline_delta_pct)}% em relacao ao baseline "
            f"({_fmt(stats.baseline_mean)})."
        )
    if stats.stale:
        text += " Ultima amostra desatualizada."
    return text


def _alerts_summary(result: ConnectorResult) -> str:
    if not result.alerts:
        return "Nenhum alerta na janela."
    lines = [
        f"{alert.severity}: {alert.title} (inicio {alert.started_at.isoformat()}"
        + (f", fim {alert.resolved_at.isoformat()})" if alert.resolved_at else ", ativo)")
        for alert in result.alerts[:20]
    ]
    more = len(result.alerts) - 20
    suffix = f" (+{more} alertas)" if more > 0 else ""
    return f"{len(result.alerts)} alerta(s): " + "; ".join(lines) + suffix


def _attributes_summary(result: ConnectorResult) -> str:
    if not result.attributes:
        return "Recurso nao encontrado na fonte."
    return "Atributos: " + ", ".join(f"{k}={v}" for k, v in sorted(result.attributes.items()))


def _utc_now() -> datetime:
    return datetime.now(UTC)


class EvidenceEngine:
    def __init__(
        self,
        factory: sessionmaker[Session] | None = None,
        *,
        clock: Callable[[], datetime] = _utc_now,
        stale_after: timedelta = DEFAULT_STALE_AFTER,
    ) -> None:
        self._factory = factory
        self._clock = clock
        self._stale_after = stale_after

    def build(
        self,
        *,
        tenant_id: UUID,
        investigation_id: UUID,
        resource: Resource,
        tool: str,
        tool_version: int,
        arguments: Mapping[str, Any],
        result: ConnectorResult,
        window: tuple[datetime, datetime] | None = None,
        baseline: ConnectorResult | None = None,
        label: str | None = None,
    ) -> Evidence:
        if resource.tenant_id != tenant_id:
            raise ValueError("resource does not belong to the tenant")
        if result.status in {ResultStatus.ERROR, ResultStatus.UNSUPPORTED}:
            raise NotEvidence("errors and unsupported capabilities are gaps, not evidence")
        if result.provider != resource.provider:
            raise ValueError("result provenance does not match the resource")

        start, end = window or (result.retrieved_at, result.retrieved_at)
        statistics: EvidenceStatistics | None = None
        if result.capability is Capability.QUERY_METRIC:
            statistics = compute(
                result.points,
                window_end=end,
                stale_after=self._stale_after,
                baseline=baseline.points
                if baseline is not None and baseline.status is ResultStatus.OK
                else (),
            )
            raw_summary = _metric_summary(label or tool, result.unit, statistics)
        elif result.capability is Capability.LIST_ALERTS:
            raw_summary = _alerts_summary(result)
        else:
            raw_summary = _attributes_summary(result)
        if result.truncated:
            raw_summary += " Resultado truncado pelos limites de consulta."

        summary = redact(raw_summary[:MAX_SUMMARY])
        source_ref = redact(result.source_ref)
        return Evidence(
            tenant_id=tenant_id,
            evidence_id=uuid4(),
            investigation_id=investigation_id,
            resource_id=resource.resource_id,
            source=result.provider,
            query_fingerprint=query_fingerprint(
                tenant_id=tenant_id,
                resource=resource,
                capability=result.capability,
                tool=tool,
                tool_version=tool_version,
                arguments=arguments,
            ),
            interval_start=start,
            interval_end=end,
            retrieved_at=result.retrieved_at,
            result_hash=result_hash(result),
            quality=self._quality(result, statistics),
            redaction=combine(summary.level, source_ref.level, RedactionLevel.NONE),
            sensitivity=result.sensitivity,
            source_ref=source_ref.text[:512],
            summary=summary.text,
            unit=result.unit,
            statistics=statistics,
        )

    def record(self, evidence: Evidence) -> Evidence:
        if self._factory is None:
            raise RuntimeError("evidence engine has no persistence configured")
        with tenant_transaction(self._factory, evidence.tenant_id) as session:
            EvidenceRepository(session, evidence.tenant_id).add(evidence)
        return evidence

    def _quality(
        self, result: ConnectorResult, statistics: EvidenceStatistics | None
    ) -> EvidenceQuality:
        if result.status is ResultStatus.NO_DATA:
            return EvidenceQuality.UNKNOWN
        if result.truncated:
            return EvidenceQuality.PARTIAL
        if statistics is not None:
            if statistics.samples == 0:
                return EvidenceQuality.UNKNOWN
            if statistics.stale or coverage(statistics) < MIN_VALID_COVERAGE:
                return EvidenceQuality.PARTIAL
        if self._clock() - result.retrieved_at > self._stale_after:
            return EvidenceQuality.PARTIAL
        return EvidenceQuality.VALID
