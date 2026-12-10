from itertools import pairwise

import pytest

from luma.domain import InvestigationState as S
from luma.investigation import (
    TERMINAL,
    IllegalTransition,
    allowed_targets,
    check_transition,
    sources_for,
)


def test_happy_path_is_linear() -> None:
    path = [S.RECEIVED, S.ENRICHING, S.INVESTIGATING, S.REVIEWING, S.COMPLETED]
    for current, target in pairwise(path):
        check_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (S.RECEIVED, S.INVESTIGATING),
        (S.ENRICHING, S.COMPLETED),
        (S.INVESTIGATING, S.INCONCLUSIVE),
        (S.CANCELLED, S.ENRICHING),
        (S.FAILED, S.RECEIVED),
        (S.COMPLETED, S.CANCELLED),
    ],
)
def test_illegal_transitions_are_rejected(current: S, target: S) -> None:
    with pytest.raises(IllegalTransition):
        check_transition(current, target)


def test_every_active_state_can_be_cancelled_or_failed() -> None:
    for state in set(S) - TERMINAL:
        assert {S.CANCELLED, S.FAILED} <= allowed_targets(state)


def test_concluded_investigations_can_reopen_but_cancelled_cannot() -> None:
    assert allowed_targets(S.INCONCLUSIVE) == {S.ENRICHING}
    assert allowed_targets(S.CANCELLED) == frozenset()
    assert S.COMPLETED in sources_for(S.ENRICHING)
