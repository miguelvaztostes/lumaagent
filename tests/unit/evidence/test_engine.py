from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from luma.connectors import (
    AlertSummary,
    Capability,
    ConnectorResult,
    DataPoint,
    ResultStatus,
)
from luma.domain import (
    Criticality,
    Environment,
    Evidence,
    EvidenceQuality,
    EvidenceStatistics,
    RedactionLevel,
    Resource,
    Sensitivity,
)
from luma.evidence import (
    MASK,
    EvidenceEngine,
    NotEvidence,
    compute,
    query_fingerprint,
    redact,
    result_hash,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TENANT = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
OTHER = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
RESOURCE = Resource(
    tenant_id=TENANT,
    resource_id=UUID("aaaaaaaa-0000-4000-8000-000000000001"),
    provider="zabbix",
    external_id="web-01",
    name="web-01",
    environment=Environment.PRODUCTION,
    criticality=Criticality.HIGH,
)
WINDOW = (NOW - timedelta(minutes=5), NOW)
ARGS = {"metric": "cpu.util", "start": WINDOW[0].isoformat(), "end": WINDOW[1].isoformat()}


def series(*values: float | None) -> tuple[DataPoint, ...]:
    return tuple(
        DataPoint(at=WINDOW[0] + timedelta(minutes=index), value=value)
        for index, value in enumerate(values)
    )


def metric(
    *values: float | None,
    status: ResultStatus = ResultStatus.OK,
    truncated: bool = False,
    retrieved_at: datetime = NOW,
    source_ref: str = "zabbix:host/web-01/cpu.util",
) -> ConnectorResult:
    return ConnectorResult(
        status=status,
        capability=Capability.QUERY_METRIC,
        provider="zabbix",
        source_ref=source_ref,
        retrieved_at=retrieved_at,
        unit="%",
        points=series(*values) if status is ResultStatus.OK else (),
        truncated=truncated,
    )


def stats_of(evidence: Evidence) -> EvidenceStatistics:
    assert evidence.statistics is not None
    return evidence.statistics


def build(result: ConnectorResult, **kwargs: object) -> Evidence:
    engine = EvidenceEngine(clock=lambda: NOW)
    values: dict[str, object] = {
        "tenant_id": TENANT,
        "investigation_id": uuid4(),
        "resource": RESOURCE,
        "tool": "query_metric",
        "tool_version": 1,
        "arguments": ARGS,
        "result": result,
        "window": WINDOW,
    }
    values.update(kwargs)
    return engine.build(**values)  # type: ignore[arg-type]


def test_missing_data_is_distinguishable_from_zero() -> None:
    zeros = build(metric(0.0, 0.0, 0.0, 0.0, 0.0))
    missing = build(metric(None, None, None, None, None))

    assert stats_of(zeros).samples == 5 and stats_of(zeros).mean == 0.0
    assert stats_of(missing).samples == 0 and stats_of(missing).mean is None
    assert zeros.result_hash != missing.result_hash
    assert zeros.quality is EvidenceQuality.VALID
    assert missing.quality is EvidenceQuality.UNKNOWN
    assert "nao equivale a zero" in missing.summary


def test_statistics_baseline_and_summary() -> None:
    baseline = metric(40.0, 40.0, 40.0, 40.0, 40.0)
    evidence = build(metric(90.0, None, 94.0, 96.0, 100.0), baseline=baseline, label="cpu.util")
    stats = stats_of(evidence)

    assert (stats.points, stats.samples, stats.missing) == (5, 4, 1)
    assert stats.minimum == 90.0 and stats.maximum == 100.0 and stats.mean == 95.0
    assert stats.p95 == 100.0 and stats.last == 100.0
    assert stats.baseline_mean == 40.0
    assert stats.baseline_delta_pct == pytest.approx(137.5)
    assert evidence.quality is EvidenceQuality.VALID  # 4/5 = 80% coverage meets the bar
    assert "1 pontos sem amostra" in evidence.summary
    assert "baseline" in evidence.summary


def test_quality_rules() -> None:
    assert build(metric(1, 2, 3, 4, 5)).quality is EvidenceQuality.VALID
    assert build(metric(1, None, None, 4, 5)).quality is EvidenceQuality.PARTIAL
    assert build(metric(1, 2, 3, None, None)).quality is EvidenceQuality.PARTIAL
    assert build(metric(1, 2, 3, 4, 5, truncated=True)).quality is EvidenceQuality.PARTIAL
    assert build(metric(status=ResultStatus.NO_DATA)).quality is EvidenceQuality.UNKNOWN
    old = build(metric(1, 2, 3, 4, 5, retrieved_at=NOW - timedelta(hours=1)))
    assert old.quality is EvidenceQuality.PARTIAL


def test_errors_and_unsupported_are_gaps_not_evidence() -> None:
    for status in (ResultStatus.ERROR, ResultStatus.UNSUPPORTED):
        with pytest.raises(NotEvidence):
            build(metric(status=status))


def test_cross_tenant_or_mismatched_provenance_is_refused() -> None:
    with pytest.raises(ValueError, match="tenant"):
        build(metric(1.0), tenant_id=OTHER)
    foreign = ConnectorResult(
        status=ResultStatus.OK,
        capability=Capability.QUERY_METRIC,
        provider="prometheus",
        source_ref="x",
        retrieved_at=NOW,
    )
    with pytest.raises(ValueError, match="provenance"):
        build(foreign)


def test_fingerprint_and_hash_are_deterministic_and_argument_sensitive() -> None:
    first = query_fingerprint(
        tenant_id=TENANT,
        resource=RESOURCE,
        capability=Capability.QUERY_METRIC,
        tool="query_metric",
        tool_version=1,
        arguments=ARGS,
    )
    reordered = query_fingerprint(
        tenant_id=TENANT,
        resource=RESOURCE,
        capability=Capability.QUERY_METRIC,
        tool="query_metric",
        tool_version=1,
        arguments=dict(reversed(list(ARGS.items()))),
    )
    other_window = query_fingerprint(
        tenant_id=TENANT,
        resource=RESOURCE,
        capability=Capability.QUERY_METRIC,
        tool="query_metric",
        tool_version=1,
        arguments={**ARGS, "start": NOW.isoformat()},
    )
    assert first == reordered != other_window
    assert result_hash(metric(1.0, 2.0)) == result_hash(metric(1.0, 2.0))
    assert result_hash(metric(1.0, 2.0)) != result_hash(metric(1.0, 2.5))


def test_alerts_and_attributes_summaries_are_redacted() -> None:
    alerts = ConnectorResult(
        status=ResultStatus.OK,
        capability=Capability.LIST_ALERTS,
        provider="zabbix",
        source_ref="zabbix:host/web-01/problems",
        retrieved_at=NOW,
        alerts=(
            AlertSummary(
                external_id="1",
                title="Login failed password=hunter2 for ops@example.com",
                severity="high",
                started_at=NOW - timedelta(minutes=2),
            ),
            AlertSummary(
                external_id="2",
                title="Disk",
                severity="warning",
                started_at=NOW - timedelta(minutes=4),
                resolved_at=NOW - timedelta(minutes=1),
            ),
        ),
    )
    evidence = build(alerts, tool="list_alerts", arguments={})
    assert "hunter2" not in evidence.summary
    assert "ops@example.com" not in evidence.summary
    assert evidence.redaction is RedactionLevel.MASKED
    assert "2 alerta(s)" in evidence.summary
    assert evidence.statistics is None

    described = ConnectorResult(
        status=ResultStatus.OK,
        capability=Capability.DESCRIBE_RESOURCE,
        provider="zabbix",
        source_ref="zabbix:host/web-01",
        retrieved_at=NOW,
        attributes={"host": "web-01", "monitored": "yes"},
        sensitivity=Sensitivity.INTERNAL,
    )
    assert "monitored=yes" in build(described, tool="describe_resource", arguments={}).summary
    empty = ConnectorResult(
        status=ResultStatus.NO_DATA,
        capability=Capability.LIST_ALERTS,
        provider="zabbix",
        source_ref="zabbix:x",
        retrieved_at=NOW,
    )
    assert build(empty, tool="list_alerts", arguments={}).summary == "Nenhum alerta na janela."


@pytest.mark.parametrize(
    "secret",
    [
        "Authorization: Bearer abcdefghijklmnop",
        "token=abc123def",
        "api_key: sk-live-1234",
        "AKIAABCDEFGHIJKLMNOP",
        "ghp_" + "a" * 36,
        "xoxb-1234567890-abcdef",
        "eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.SflKxwRJSMeKKF2QT4",
        "postgres://user:pa55@db:5432/x",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----",
    ],
)
def test_redaction_masks_secrets(secret: str) -> None:
    result = redact(f"context {secret} tail")
    assert result.level is RedactionLevel.MASKED
    assert MASK in result.text
    assert redact("CPU 95% em web-01").level is RedactionLevel.NONE


def test_statistics_invariants_and_staleness() -> None:
    stale = compute(series(5.0, None, None), window_end=NOW, stale_after=timedelta(minutes=1))
    assert stale.stale is True and stale.last_sample_at == WINDOW[0]
    zero_baseline = compute(
        series(5.0), window_end=NOW, stale_after=timedelta(hours=1), baseline=series(0.0)
    )
    assert zero_baseline.baseline_delta_pct is None
    with pytest.raises(ValueError):
        EvidenceStatistics(points=2, samples=1, missing=0)
    with pytest.raises(ValueError):
        EvidenceStatistics(points=1, samples=0, missing=1, mean=1.0)


def test_record_requires_persistence() -> None:
    evidence = build(metric(1.0))
    with pytest.raises(RuntimeError):
        EvidenceEngine().record(evidence)


def test_sparkline_keeps_shape_and_gaps() -> None:
    from luma.evidence.statistics import sparkline

    short = metric(1.0, None, 3.0).points
    assert sparkline(short) == (1.0, None, 3.0)
    long = metric(*[float(i) for i in range(100)]).points
    shape = sparkline(long)
    assert len(shape) == 48
    assert shape[0] is not None and shape[-1] is not None and shape[0] < shape[-1]
    assert sparkline(()) == ()
    evidence = build(metric(90.0, None, 94.0), label="cpu.util")
    assert evidence.statistics is not None and evidence.statistics.sparkline == (90.0, None, 94.0)
