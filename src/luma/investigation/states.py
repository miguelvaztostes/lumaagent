"""Investigation state machine.

RECEIVED -> ENRICHING -> INVESTIGATING -> REVIEWING -> COMPLETED / INCONCLUSIVE / ESCALATED.
CANCELLED and FAILED are explicit terminal states reachable from any active state. A concluded
investigation may be reopened (back to ENRICHING) when new evidence arrives.
"""

from luma.domain import InvestigationState as S

TERMINAL = frozenset({S.COMPLETED, S.INCONCLUSIVE, S.ESCALATED, S.CANCELLED, S.FAILED})
ACTIVE = frozenset(set(S) - TERMINAL)
REOPENABLE = frozenset({S.COMPLETED, S.INCONCLUSIVE, S.ESCALATED})

_FORWARD: dict[S, frozenset[S]] = {
    S.RECEIVED: frozenset({S.ENRICHING}),
    S.ENRICHING: frozenset({S.INVESTIGATING}),
    S.INVESTIGATING: frozenset({S.REVIEWING}),
    S.REVIEWING: frozenset({S.COMPLETED, S.INCONCLUSIVE, S.ESCALATED}),
}


class IllegalTransition(ValueError):
    pass


def allowed_targets(current: S) -> frozenset[S]:
    if current in TERMINAL:
        return frozenset({S.ENRICHING}) if current in REOPENABLE else frozenset()
    return _FORWARD.get(current, frozenset()) | {S.CANCELLED, S.FAILED, S.ESCALATED}


def sources_for(target: S) -> frozenset[S]:
    return frozenset(state for state in S if target in allowed_targets(state))


def check_transition(current: S, target: S) -> None:
    if target not in allowed_targets(current):
        raise IllegalTransition(f"{current.value} -> {target.value} is not allowed")
