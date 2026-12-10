"""T18: a worker that dies mid-job loses its lease; another worker finishes the job once."""

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_investigator_postgres import NOW, TENANT_A, investigator, plan, seed, supported

from luma.domain import InvestigationState
from luma.investigation import InvestigationInput
from luma.persistence import QueueRepository, tenant_transaction
from luma.workers import InvestigationWorker

pytestmark = pytest.mark.integration


class DiesMidRun:
    """Simulates a process killed after it leased the job (no complete, no release)."""

    def run(self, data: InvestigationInput) -> Any:
        raise KeyboardInterrupt


def test_job_of_a_dead_worker_is_resumed_by_another_after_lease_expiry(
    database: tuple[Engine, sessionmaker[Session], str],
) -> None:
    _, factory, _ = database
    resource, inv = seed(factory, TENANT_A)
    with tenant_transaction(factory, TENANT_A) as session:
        QueueRepository(session, TENANT_A).enqueue(inv.investigation_id, available_at=NOW)

    clock = {"now": NOW}
    dead = InvestigationWorker(
        factory,
        DiesMidRun(),
        worker_id="w-dead",
        lease_for=timedelta(seconds=30),
        clock=lambda: clock["now"],
    )
    with pytest.raises(KeyboardInterrupt):
        dead.run_once(TENANT_A)

    runner = investigator(factory, [plan(resource.resource_id), supported], resource)
    healthy = InvestigationWorker(
        factory,
        runner,
        worker_id="w-healthy",
        lease_for=timedelta(seconds=30),
        clock=lambda: clock["now"],
    )
    assert healthy.run_once(TENANT_A) is None  # lease still held by the dead worker
    clock["now"] += timedelta(seconds=31)
    outcome = healthy.run_once(TENANT_A)
    assert outcome is not None and outcome.ran
    assert outcome.state is InvestigationState.COMPLETED
    assert healthy.run_once(TENANT_A) is None  # exactly once
    clock["now"] += timedelta(minutes=5)
    assert healthy.run_once(TENANT_A) is None
