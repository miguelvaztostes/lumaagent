import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from luma.domain import EventSeverity, EventState, IngestionSource
from luma.ingestion import PayloadRejected
from luma.ingestion.sources import parse_and_normalize

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def zabbix(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": "4242",
        "status": "PROBLEM",
        "severity": "Disaster",
        "host": "lente-web-01",
        "name": "CPU utilization above 90%",
        "occurred_at": "2026-12-10T08:58:00-03:00",
        "tags": [{"tag": "service", "value": "lente"}],
    }
    payload.update(overrides)
    return payload


def alert(**overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "status": "firing",
        "labels": {
            "alertname": "HighLatency",
            "instance": "lente-api:9100",
            "severity": "critical",
            "job": "api",
        },
        "annotations": {"summary": "p95 latency above SLO"},
        "startsAt": "2026-12-10T11:55:00Z",
        "endsAt": "0001-01-01T00:00:00Z",
        "generatorURL": "http://prometheus.example/graph",
        "fingerprint": "0123456789abcdef",
    }
    item.update(overrides)
    return item


def alertmanager(alerts: list[dict[str, Any]], **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "version": "4",
        "groupKey": "{}:{alertname=\"HighLatency\"}",
        "truncatedAlerts": 0,
        "status": "firing",
        "receiver": "luma",
        "groupLabels": {},
        "commonLabels": {},
        "commonAnnotations": {},
        "externalURL": "http://alertmanager.example",
        "alerts": alerts,
    }
    payload.update(overrides)
    return payload


def body(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload).encode()


def test_zabbix_problem_is_normalized_to_utc_aware_open_event() -> None:
    [event] = parse_and_normalize(IngestionSource.ZABBIX, body(zabbix()), NOW)

    assert event.source_event_id == "4242:problem"
    assert event.resource_provider == "zabbix"
    assert event.resource_external_id == "lente-web-01"
    assert event.severity is EventSeverity.CRITICAL
    assert event.state is EventState.OPEN
    assert event.occurred_at == datetime(2026, 12, 10, 11, 58, tzinfo=UTC)
    assert event.labels == {"service": "lente", "zabbix.severity": "Disaster"}


def test_zabbix_recovery_has_its_own_identity() -> None:
    [event] = parse_and_normalize(
        IngestionSource.ZABBIX, body(zabbix(status="RESOLVED", severity="Average")), NOW
    )
    assert event.source_event_id == "4242:resolved"
    assert event.state is EventState.RESOLVED
    assert event.severity is EventSeverity.HIGH


@pytest.mark.parametrize(
    "payload",
    [
        zabbix(tenant_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
        zabbix(resource_id="bbbbbbbb-0000-4000-8000-000000000001"),
        zabbix(occurred_at="2026-12-10T11:58:00"),
        zabbix(event_id="12; DROP TABLE events"),
        zabbix(severity="Catastrophic"),
        zabbix(status="ACK"),
        zabbix(tags=[{"tag": "a", "value": "1"}, {"tag": "a", "value": "2"}]),
        zabbix(tags=[{"tag": "has space", "value": "1"}]),
        zabbix(occurred_at=(NOW + timedelta(minutes=10)).isoformat()),
        zabbix(host=""),
    ],
)
def test_zabbix_contract_rejects_identity_claims_and_invalid_data(
    payload: dict[str, Any],
) -> None:
    with pytest.raises(PayloadRejected):
        parse_and_normalize(IngestionSource.ZABBIX, body(payload), NOW)


def test_malformed_json_is_rejected() -> None:
    with pytest.raises(PayloadRejected):
        parse_and_normalize(IngestionSource.ZABBIX, b"{not json", NOW)


def test_alertmanager_group_yields_one_event_per_alert() -> None:
    resolved = alert(
        status="resolved",
        fingerprint="fedcba9876543210",
        labels={"alertname": "DiskFull", "instance": "lente-db:9100"},
        annotations={},
        endsAt="2026-12-10T11:59:00Z",
    )
    events = parse_and_normalize(
        IngestionSource.ALERTMANAGER, body(alertmanager([alert(), resolved])), NOW
    )

    firing, recovered = events
    assert firing.source_event_id == "0123456789abcdef:1796903700:firing"
    assert firing.resource_provider == "prometheus"
    assert firing.resource_external_id == "lente-api:9100"
    assert firing.severity is EventSeverity.CRITICAL
    assert firing.title == "p95 latency above SLO"
    assert firing.state is EventState.OPEN
    assert recovered.state is EventState.RESOLVED
    assert recovered.severity is EventSeverity.WARNING
    assert recovered.title == "DiskFull"
    assert recovered.occurred_at == datetime(2026, 12, 10, 11, 59, tzinfo=UTC)


@pytest.mark.parametrize(
    "payload",
    [
        alertmanager([alert()], tenant_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
        alertmanager([alert(tenant="other")]),
        alertmanager([]),
        alertmanager([alert()], version="3"),
        alertmanager([alert(labels={"alertname": "NoInstance"})]),
        alertmanager([alert(labels={"instance": "x:1"})]),
        alertmanager([alert(fingerprint="not-hex")]),
        alertmanager([alert(), alert()]),
        alertmanager([alert(startsAt="2026-12-10T11:55:00")]),
    ],
)
def test_alertmanager_contract_rejects_invalid_payloads(payload: dict[str, Any]) -> None:
    with pytest.raises(PayloadRejected):
        parse_and_normalize(IngestionSource.ALERTMANAGER, body(payload), NOW)
