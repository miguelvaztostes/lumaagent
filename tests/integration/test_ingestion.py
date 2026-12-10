"""T04: authenticated, idempotent webhook ingestion against a real PostgreSQL with RLS."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import quantiles
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from luma.api.app import create_app
from luma.domain import (
    Criticality,
    Environment,
    IngestionSource,
    Integration,
    IntegrationStatus,
    Resource,
    Tenant,
    TenantStatus,
)
from luma.ingestion import (
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    IngestionService,
    SignedRequest,
    StaticSecretResolver,
    sign,
)
from luma.persistence import (
    IntegrationRepository,
    QueueRepository,
    ResourceRepository,
    TenantRepository,
    lookup_integration_for_authentication,
    tenant_transaction,
)
from luma.persistence.models import (
    EventRow,
    IngestIntegrationRow,
    IngestNonceRow,
    InvestigationRow,
    QueueJobRow,
    TenantRow,
)

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
ZABBIX_A = UUID("aaaaaaaa-1111-4111-8111-000000000001")
ALERTMANAGER_A = UUID("aaaaaaaa-1111-4111-8111-000000000002")
DISABLED_A = UUID("aaaaaaaa-1111-4111-8111-000000000003")
NO_SECRET_A = UUID("aaaaaaaa-1111-4111-8111-000000000004")
ZABBIX_B = UUID("bbbbbbbb-1111-4111-8111-000000000001")
HOST_A = UUID("aaaaaaaa-0000-4000-8000-000000000001")
API_A = UUID("aaaaaaaa-0000-4000-8000-000000000002")
ONLY_B_HOST = UUID("bbbbbbbb-0000-4000-8000-000000000009")

SECRETS = {
    "env:LUMA_INGEST_SECRET_ZBX_A": "a" * 40,
    "env:LUMA_INGEST_SECRET_AM_A": "m" * 40,
    "env:LUMA_INGEST_SECRET_OFF_A": "d" * 40,
    "env:LUMA_INGEST_SECRET_ZBX_B": "b" * 40,
}


@dataclass
class Clock:
    now: datetime = NOW

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Harness:
    factory: sessionmaker[Session]
    service: IngestionService
    clock: Clock

    def post(
        self,
        integration_id: UUID,
        payload: dict[str, Any] | bytes,
        *,
        secret: str | None = None,
        nonce: str | None = None,
        timestamp: datetime | None = None,
        signature: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        ts = str(int((timestamp or self.clock.now).timestamp()))
        nonce = nonce or f"nonce-{uuid4().hex}"
        key = (secret or "a" * 40).encode()
        request_headers = {
            "content-type": "application/json",
            TIMESTAMP_HEADER: ts,
            NONCE_HEADER: nonce,
            SIGNATURE_HEADER: signature or sign(key, ts, nonce, body),
        }
        request_headers.update(headers or {})

        async def send() -> Response:
            transport = ASGITransport(app=create_app(self.service))
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.post(
                    f"/v1/ingest/{integration_id}", content=body, headers=request_headers
                )

        return asyncio.run(send())

    def count(self, tenant_id: UUID, row: type[Any]) -> int:
        with tenant_transaction(self.factory, tenant_id) as session:
            return int(session.scalar(select(func.count()).select_from(row)) or 0)


def tenant(tenant_id: UUID, slug: str, status: TenantStatus = TenantStatus.ACTIVE) -> Tenant:
    return Tenant(
        tenant_id=tenant_id,
        slug=slug,
        name=slug,
        policy_version=3,
        status=status,
        created_at=NOW,
    )


def resource(tenant_id: UUID, resource_id: UUID, provider: str, external_id: str) -> Resource:
    return Resource(
        tenant_id=tenant_id,
        resource_id=resource_id,
        provider=provider,
        external_id=external_id,
        name=external_id,
        environment=Environment.PRODUCTION,
        criticality=Criticality.HIGH,
    )


def integration(
    tenant_id: UUID,
    integration_id: UUID,
    source: IngestionSource,
    secret_ref: str,
    status: IntegrationStatus = IntegrationStatus.ACTIVE,
) -> Integration:
    return Integration(
        tenant_id=tenant_id,
        integration_id=integration_id,
        source=source,
        name=f"{source.value}-{integration_id.hex[:6]}",
        secret_ref=secret_ref,
        status=status,
        created_at=NOW,
    )


@pytest.fixture
def harness(database: tuple[Engine, sessionmaker[Session], str]) -> Iterator[Harness]:
    _, factory, _ = database
    with tenant_transaction(factory, TENANT_A) as session:
        TenantRepository(session, TENANT_A).add(tenant(TENANT_A, "tenant-a"))
        resources = ResourceRepository(session, TENANT_A)
        resources.add(resource(TENANT_A, HOST_A, "zabbix", "lente-web-01"))
        resources.add(resource(TENANT_A, API_A, "prometheus", "lente-api:9100"))
        integrations = IntegrationRepository(session, TENANT_A)
        integrations.add(
            integration(TENANT_A, ZABBIX_A, IngestionSource.ZABBIX, "env:LUMA_INGEST_SECRET_ZBX_A")
        )
        integrations.add(
            integration(
                TENANT_A,
                ALERTMANAGER_A,
                IngestionSource.ALERTMANAGER,
                "env:LUMA_INGEST_SECRET_AM_A",
            )
        )
        integrations.add(
            integration(
                TENANT_A,
                DISABLED_A,
                IngestionSource.ZABBIX,
                "env:LUMA_INGEST_SECRET_OFF_A",
                IntegrationStatus.DISABLED,
            )
        )
        integrations.add(
            integration(
                TENANT_A, NO_SECRET_A, IngestionSource.ZABBIX, "env:LUMA_INGEST_SECRET_MISSING"
            )
        )
    with tenant_transaction(factory, TENANT_B) as session:
        TenantRepository(session, TENANT_B).add(tenant(TENANT_B, "tenant-b"))
        ResourceRepository(session, TENANT_B).add(
            resource(TENANT_B, ONLY_B_HOST, "zabbix", "only-in-tenant-b")
        )
        IntegrationRepository(session, TENANT_B).add(
            integration(TENANT_B, ZABBIX_B, IngestionSource.ZABBIX, "env:LUMA_INGEST_SECRET_ZBX_B")
        )

    clock = Clock()
    service = IngestionService(factory, StaticSecretResolver(SECRETS), clock=clock)
    yield Harness(factory=factory, service=service, clock=clock)


def zabbix(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": "4242",
        "status": "PROBLEM",
        "severity": "High",
        "host": "lente-web-01",
        "name": "CPU utilization above 90%",
        "occurred_at": "2026-12-10T11:58:00Z",
        "tags": [{"tag": "service", "value": "lente"}],
    }
    payload.update(overrides)
    return payload


def am_alert(instance: str, fingerprint: str, status: str = "firing") -> dict[str, Any]:
    return {
        "status": status,
        "labels": {"alertname": "HighLatency", "instance": instance, "severity": "critical"},
        "annotations": {"summary": "p95 latency above SLO"},
        "startsAt": "2026-12-10T11:55:00Z",
        "endsAt": "2026-12-10T11:59:00Z" if status == "resolved" else "0001-01-01T00:00:00Z",
        "generatorURL": "",
        "fingerprint": fingerprint,
    }


def alertmanager(*alerts: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": "4",
        "groupKey": "{}:{}",
        "truncatedAlerts": 0,
        "status": "firing",
        "receiver": "luma",
        "groupLabels": {},
        "commonLabels": {},
        "commonAnnotations": {},
        "externalURL": "",
        "alerts": list(alerts),
    }


def assert_nothing_persisted(harness: Harness) -> None:
    for row in (EventRow, InvestigationRow, QueueJobRow, IngestNonceRow):
        assert harness.count(TENANT_A, row) == 0
        assert harness.count(TENANT_B, row) == 0


def test_valid_event_creates_one_event_investigation_and_job(harness: Harness) -> None:
    response = harness.post(ZABBIX_A, zabbix())

    assert response.status_code == 202
    [event] = response.json()["events"]
    assert event["source_event_id"] == "4242:problem"
    assert event["duplicate"] is False
    assert event["investigation_id"] is not None
    assert harness.count(TENANT_A, EventRow) == 1
    assert harness.count(TENANT_A, InvestigationRow) == 1
    assert harness.count(TENANT_A, QueueJobRow) == 1

    with tenant_transaction(harness.factory, TENANT_A) as session:
        row = session.scalars(select(EventRow)).one()
        assert row.resource_id == HOST_A
        assert row.received_at == NOW
        assert str(row.investigation_id) == event["investigation_id"]
        investigation = session.scalars(select(InvestigationRow)).one()
        assert investigation.state == "received"
        assert investigation.policy_snapshot == "tenant-policy-v3"
        assert investigation.deadline > NOW
        lease = QueueRepository(session, TENANT_A).lease_next("worker", now=NOW)
        assert lease is not None
        assert lease.investigation_id == investigation.investigation_id


def test_redelivery_and_exact_replay_return_the_original_without_new_effects(
    harness: Harness,
) -> None:
    first = harness.post(ZABBIX_A, zabbix(), nonce="nonce-original-000001")
    redelivered = harness.post(ZABBIX_A, zabbix(), nonce="nonce-redelivery-0001")
    harness.clock.now = NOW + timedelta(seconds=30)
    replayed = harness.post(ZABBIX_A, zabbix(), nonce="nonce-original-000001", timestamp=NOW)

    original = first.json()["events"][0]
    for response in (redelivered, replayed):
        assert response.status_code == 202
        [event] = response.json()["events"]
        assert event["event_id"] == original["event_id"]
        assert event["investigation_id"] == original["investigation_id"]
        assert event["duplicate"] is True
    assert harness.count(TENANT_A, EventRow) == 1
    assert harness.count(TENANT_A, InvestigationRow) == 1
    assert harness.count(TENANT_A, QueueJobRow) == 1
    assert harness.count(TENANT_A, IngestNonceRow) == 2


def test_reused_nonce_with_a_different_body_is_a_conflict(harness: Harness) -> None:
    assert harness.post(ZABBIX_A, zabbix(), nonce="nonce-reused-00000001").status_code == 202
    response = harness.post(ZABBIX_A, zabbix(event_id="4243"), nonce="nonce-reused-00000001")

    assert response.status_code == 409
    assert harness.count(TENANT_A, EventRow) == 1


@pytest.mark.parametrize(
    ("integration_id", "kwargs"),
    [
        (ZABBIX_A, {"secret": "x" * 40}),
        (ZABBIX_A, {"signature": "v1=" + "0" * 64}),
        (ZABBIX_A, {"timestamp": NOW - timedelta(minutes=10)}),
        (ZABBIX_A, {"timestamp": NOW + timedelta(minutes=10)}),
        (ZABBIX_A, {"headers": {NONCE_HEADER: "bad nonce"}}),
        (ZABBIX_A, {"secret": "b" * 40}),
        (uuid4(), {}),
        (DISABLED_A, {"secret": "d" * 40}),
        (NO_SECRET_A, {}),
    ],
)
def test_invalid_authentication_is_rejected_without_effects(
    harness: Harness,
    integration_id: UUID,
    kwargs: dict[str, Any],
) -> None:
    response = harness.post(integration_id, zabbix(), **kwargs)

    assert response.status_code == 401
    assert response.json() == {"detail": "authentication failed"}
    assert_nothing_persisted(harness)


def test_tampered_body_is_rejected(harness: Harness) -> None:
    body = json.dumps(zabbix()).encode()
    ts = str(int(NOW.timestamp()))
    nonce = "nonce-tampered-000001"
    signature = sign(b"a" * 40, ts, nonce, body)
    tampered = body.replace(b"4242", b"9999")

    response = harness.post(
        ZABBIX_A,
        tampered,
        headers={TIMESTAMP_HEADER: ts, NONCE_HEADER: nonce, SIGNATURE_HEADER: signature},
    )

    assert response.status_code == 401
    assert_nothing_persisted(harness)


def test_tenant_claimed_in_payload_is_rejected(harness: Harness) -> None:
    response = harness.post(ZABBIX_A, zabbix(tenant_id=str(TENANT_B)))

    assert response.status_code == 422
    assert_nothing_persisted(harness)


def test_resource_must_belong_to_the_authenticated_tenant(harness: Harness) -> None:
    foreign = harness.post(ZABBIX_A, zabbix(host="only-in-tenant-b"))
    unknown = harness.post(ZABBIX_A, zabbix(host="never-registered"))

    assert foreign.status_code == 422
    assert unknown.status_code == 422
    assert_nothing_persisted(harness)


def test_tenant_b_credentials_only_reach_tenant_b(harness: Harness) -> None:
    response = harness.post(ZABBIX_B, zabbix(host="only-in-tenant-b"), secret="b" * 40)

    assert response.status_code == 202
    assert harness.count(TENANT_B, EventRow) == 1
    assert harness.count(TENANT_A, EventRow) == 0


def test_inactive_tenant_does_not_accept_events(harness: Harness) -> None:
    with tenant_transaction(harness.factory, TENANT_A) as session:
        row = session.get(TenantRow, TENANT_A)
        assert row is not None
        row.status = TenantStatus.SUSPENDED.value

    response = harness.post(ZABBIX_A, zabbix())

    assert response.status_code == 403
    assert_nothing_persisted(harness)


def test_resolved_event_is_recorded_without_starting_an_investigation(harness: Harness) -> None:
    response = harness.post(ZABBIX_A, zabbix(status="RESOLVED"))

    assert response.status_code == 202
    assert response.json()["events"][0]["investigation_id"] is None
    assert harness.count(TENANT_A, EventRow) == 1
    assert harness.count(TENANT_A, InvestigationRow) == 0
    assert harness.count(TENANT_A, QueueJobRow) == 0


def test_alertmanager_group_is_atomic(harness: Harness) -> None:
    rejected = harness.post(
        ALERTMANAGER_A,
        alertmanager(
            am_alert("lente-api:9100", "0123456789abcdef"),
            am_alert("unregistered:9100", "fedcba9876543210"),
        ),
        secret="m" * 40,
    )
    assert rejected.status_code == 422
    assert_nothing_persisted(harness)

    accepted = harness.post(
        ALERTMANAGER_A,
        alertmanager(
            am_alert("lente-api:9100", "0123456789abcdef"),
            am_alert("lente-api:9100", "fedcba9876543210", status="resolved"),
        ),
        secret="m" * 40,
    )
    assert accepted.status_code == 202
    firing, resolved = accepted.json()["events"]
    assert firing["investigation_id"] is not None
    assert resolved["investigation_id"] is None
    assert harness.count(TENANT_A, EventRow) == 2
    assert harness.count(TENANT_A, QueueJobRow) == 1


def test_failure_before_commit_leaves_no_partial_state(
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken_enqueue(*_: object, **__: object) -> UUID:
        raise RuntimeError("simulated crash between investigation and job")

    monkeypatch.setattr(QueueRepository, "enqueue", broken_enqueue)
    body = json.dumps(zabbix()).encode()
    ts = str(int(NOW.timestamp()))
    nonce = "nonce-crash-000000001"
    request = SignedRequest(ts, nonce, sign(b"a" * 40, ts, nonce, body), body)

    with pytest.raises(RuntimeError, match="simulated crash"):
        harness.service.ingest(ZABBIX_A, request)

    assert_nothing_persisted(harness)
    monkeypatch.undo()
    assert harness.service.ingest(ZABBIX_A, request).events[0].duplicate is False
    assert harness.count(TENANT_A, QueueJobRow) == 1


def test_concurrent_deliveries_create_a_single_investigation(harness: Harness) -> None:
    body = json.dumps(zabbix()).encode()
    ts = str(int(NOW.timestamp()))
    barrier = threading.Barrier(4)
    results: list[UUID | None] = []
    errors: list[BaseException] = []

    def deliver(index: int) -> None:
        nonce = f"nonce-concurrent-{index:06d}"
        request = SignedRequest(ts, nonce, sign(b"a" * 40, ts, nonce, body), body)
        barrier.wait()
        try:
            results.append(harness.service.ingest(ZABBIX_A, request).events[0].investigation_id)
        except BaseException as error:  # pragma: no cover - surfaced by the assertion below
            errors.append(error)

    threads = [threading.Thread(target=deliver, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(set(results)) == 1
    assert harness.count(TENANT_A, InvestigationRow) == 1
    assert harness.count(TENANT_A, QueueJobRow) == 1


def test_authentication_lookup_exposes_only_the_named_active_integration(
    harness: Harness,
) -> None:
    with harness.factory() as session, session.begin():
        assert session.scalars(select(IngestIntegrationRow)).all() == []
        found = lookup_integration_for_authentication(session, ZABBIX_A)
        assert found is not None
        assert found.tenant_id == TENANT_A
        visible = session.scalars(select(IngestIntegrationRow)).all()
        assert [row.integration_id for row in visible] == [ZABBIX_A]
        assert session.scalars(select(EventRow)).all() == []

    with harness.factory() as session, session.begin():
        assert lookup_integration_for_authentication(session, DISABLED_A) is None


def test_expired_nonces_can_be_purged(harness: Harness) -> None:
    harness.post(ZABBIX_A, zabbix())
    harness.clock.now = NOW + timedelta(minutes=11)

    assert harness.service.purge_expired_nonces(TENANT_A) == 1
    assert harness.count(TENANT_A, IngestNonceRow) == 0
    assert harness.count(TENANT_A, EventRow) == 1


def test_endpoint_guards_content_type_and_size(harness: Harness) -> None:
    wrong_type = harness.post(ZABBIX_A, zabbix(), headers={"content-type": "text/plain"})
    too_large = harness.post(ZABBIX_A, b"{" + b" " * (256 * 1024) + b"}")

    assert wrong_type.status_code == 415
    assert too_large.status_code == 413
    assert_nothing_persisted(harness)


# -- T18: alert storm with retries -----------------------------------------------------

DISTINCT_EVENTS = 40
DELIVERIES_PER_EVENT = 3
WORKERS = 8
P95_BUDGET_SECONDS = 1.0


def test_alert_storm_with_retries_is_deduplicated_and_fast(harness: Harness) -> None:
    ts = str(int(NOW.timestamp()))
    jobs: list[tuple[int, int]] = [
        (event, attempt)
        for attempt in range(DELIVERIES_PER_EVENT)
        for event in range(DISTINCT_EVENTS)
    ]

    def deliver(item: tuple[int, int]) -> tuple[float, bool]:
        event, attempt = item
        body = json.dumps(zabbix(event_id=str(10_000 + event), name=f"storm {event}")).encode()
        nonce = f"nonce-storm-{event:05d}-{attempt:02d}"
        request = SignedRequest(ts, nonce, sign(b"a" * 40, ts, nonce, body), body)
        started = time.perf_counter()
        result = harness.service.ingest(ZABBIX_A, request)
        return time.perf_counter() - started, result.events[0].duplicate

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(deliver, jobs))

    latencies = [elapsed for elapsed, _ in results]
    duplicates = sum(1 for _, duplicate in results if duplicate)
    assert duplicates == DISTINCT_EVENTS * (DELIVERIES_PER_EVENT - 1)
    assert harness.count(TENANT_A, EventRow) == DISTINCT_EVENTS
    investigations = harness.count(TENANT_A, InvestigationRow)
    assert 1 <= investigations <= DISTINCT_EVENTS
    assert harness.count(TENANT_A, QueueJobRow) == investigations
    p95 = quantiles(latencies, n=20)[-1]
    assert p95 < P95_BUDGET_SECONDS, f"p95 {p95:.3f}s over budget"
