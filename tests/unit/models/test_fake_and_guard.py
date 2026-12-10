import time

import pytest
from model_support import (
    INVESTIGATION,
    TENANT,
    Verdict,
    request_fixture,  # noqa: F401
)

from luma.models import (
    FakeModelClient,
    GuardedModelClient,
    InMemoryTraceSink,
    ModelBudgetExceeded,
    ModelError,
    ModelOutputInvalid,
    ModelRefused,
    ModelRequest,
    ModelTimeout,
    ModelUnavailable,
)

OK = {"status": "confirmed", "confidence": 0.9, "evidence_ids": ["ev-1"]}


def guarded(
    script: list[object], **kwargs: object
) -> tuple[GuardedModelClient, FakeModelClient, InMemoryTraceSink]:
    fake = FakeModelClient(script)
    traces = InMemoryTraceSink()
    return GuardedModelClient(fake, traces=traces, backoff_seconds=0, **kwargs), fake, traces  # type: ignore[arg-type]


def test_fake_validates_against_schema(request_: ModelRequest) -> None:
    fake = FakeModelClient([OK, '{"status": "x"}', Verdict.model_validate(OK), lambda r: OK])
    assert fake.complete(request_, Verdict).output.status == "confirmed"
    with pytest.raises(ModelOutputInvalid):
        fake.complete(request_, Verdict)
    assert fake.complete(request_, Verdict).output.evidence_ids == ["ev-1"]
    assert fake.complete(request_, Verdict).usage.total > 0
    with pytest.raises(ModelOutputInvalid):
        fake.complete(request_, Verdict)


def test_guard_redacts_secrets_before_the_model_sees_them(request_: ModelRequest) -> None:
    client, fake, traces = guarded([OK])
    result = client.complete(request_, Verdict, token_budget=10_000)
    assert result.output.confidence == 0.9
    seen = fake.requests[0].messages[0].untrusted[0].content
    assert "hunter2" not in seen
    assert traces.traces[0].outcome == "ok"
    assert client.tokens_used(TENANT, INVESTIGATION) == result.usage.total


def test_trace_carries_no_prompt_or_output_content(request_: ModelRequest) -> None:
    client, _, traces = guarded([OK])
    client.complete(request_, Verdict, token_budget=10_000)
    dumped = repr(traces.traces[0])
    for leaked in ("hunter2", "CPU alta", "Diagnostique", "confirmed", "ev-1"):
        assert leaked not in dumped
    assert len(traces.traces[0].request_sha256) == 64


def test_budget_is_enforced_per_investigation(request_: ModelRequest) -> None:
    client, fake, traces = guarded([OK])
    with pytest.raises(ModelBudgetExceeded):
        client.complete(request_, Verdict, token_budget=100)
    assert fake.requests == []
    assert traces.traces[0].outcome == "budget_exceeded"


def test_transient_failures_are_retried_then_surface(request_: ModelRequest) -> None:
    client, _, traces = guarded([ModelUnavailable("x"), OK], max_attempts=2)
    assert client.complete(request_, Verdict, token_budget=10_000).output.status == "confirmed"
    assert traces.traces[-1].attempts == 2

    client, _, traces = guarded([ModelUnavailable("x"), ModelUnavailable("y")], max_attempts=2)
    with pytest.raises(ModelUnavailable):
        client.complete(request_, Verdict, token_budget=10_000)
    assert traces.traces[-1].outcome == "unavailable"


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (ModelOutputInvalid("bad"), "invalid_output"),
        (ModelRefused("no"), "refused"),
        (ModelError("400"), "error"),
    ],
)
def test_non_transient_errors_are_not_retried(
    request_: ModelRequest, error: Exception, outcome: str
) -> None:
    client, fake, traces = guarded([error, OK], max_attempts=3)
    with pytest.raises(type(error)):
        client.complete(request_, Verdict, token_budget=10_000)
    assert len(fake.requests) == 1
    assert traces.traces[-1].outcome == outcome


def test_unexpected_exceptions_become_unavailable(request_: ModelRequest) -> None:
    client, _, traces = guarded([RuntimeError("provider said: secret body")], max_attempts=1)
    with pytest.raises(ModelUnavailable) as raised:
        client.complete(request_, Verdict, token_budget=10_000)
    assert "secret" not in str(raised.value)
    assert traces.traces[-1].outcome == "error"


def test_timeout_is_enforced_by_the_guard(request_: ModelRequest) -> None:
    def slow(_: ModelRequest) -> dict[str, object]:
        time.sleep(0.5)
        return OK

    client, _, traces = guarded([slow], timeout_seconds=0.05)
    with pytest.raises(ModelTimeout):
        client.complete(request_, Verdict, token_budget=10_000)
    assert traces.traces[-1].outcome == "timeout"


def test_guard_requires_at_least_one_attempt() -> None:
    with pytest.raises(ValueError):
        GuardedModelClient(FakeModelClient([]), traces=InMemoryTraceSink(), max_attempts=0)
