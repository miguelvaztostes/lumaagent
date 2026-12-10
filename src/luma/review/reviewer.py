"""Reviewer: deterministic validation of an investigation's conclusions before they are shown.

It never raises confidence and never trusts the model: it re-reads every cited evidence from the
tenant-scoped store and blocks hypotheses that cite evidence that does not exist, belongs to another
investigation or tenant, has impossible timestamps, or quote numbers that no cited evidence
contains. Blocked hypotheses are downgraded to INCONCLUSIVE; the final state is recomputed.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from luma.domain import (
    ConfidenceLevel,
    Evidence,
    EvidenceQuality,
    Hypothesis,
    HypothesisStatus,
    Investigation,
    InvestigationState,
)

CLOCK_SKEW = timedelta(minutes=2)
MAX_LOOKBACK = timedelta(days=31)

# A number that is not part of an identifier (web-01, cpu.util, a UUID or a version).
_NUMBER = re.compile(r"(?<![\w.:/-])(\d+(?:[.,]\d+)?)(?![\w:/-]|\.\d)(\s*%)?")
# Numbers that describe a time window ("ultimos 15 min", "24 h") are context, not measurements.
_WINDOW_UNIT = re.compile(r"\s*(min|minutos?|h|horas?|d|dias?|s|segundos?)\b", re.IGNORECASE)


class Severity(StrEnum):
    BLOCK = "block"
    WARN = "warn"


class FindingCode(StrEnum):
    EVIDENCE_NOT_FOUND = "evidence_not_found"
    EVIDENCE_OUT_OF_SCOPE = "evidence_out_of_scope"
    EVIDENCE_TIMESTAMP = "evidence_timestamp"
    SUPPORT_WITHOUT_USABLE_EVIDENCE = "support_without_usable_evidence"
    REFUTE_WITHOUT_EVIDENCE = "refute_without_evidence"
    UNSUPPORTED_NUMBER = "unsupported_number"
    CONFIDENCE_NOT_CALIBRATED = "confidence_not_calibrated"
    STATE_INCONSISTENT = "state_inconsistent"
    STALE_EVIDENCE = "stale_evidence"
    CONFLICTING_EVIDENCE = "conflicting_evidence"


@dataclass(frozen=True)
class Finding:
    code: FindingCode
    severity: Severity
    detail: str
    hypothesis_id: UUID | None = None
    evidence_id: UUID | None = None


@dataclass(frozen=True)
class Review:
    approved: bool
    state: InvestigationState
    hypotheses: tuple[Hypothesis, ...]
    findings: tuple[Finding, ...]

    @property
    def blocking(self) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.severity is Severity.BLOCK)


class EvidenceSource(Protocol):
    """What the reviewer needs from storage: tenant-scoped lookups only."""

    def evidence(
        self, tenant_id: UUID, investigation_id: UUID, ids: Iterable[UUID]
    ) -> list[Evidence]: ...


def expected_confidence(
    status: HypothesisStatus, supports: Sequence[Evidence], refutes: Sequence[Evidence]
) -> ConfidenceLevel:
    """The only confidence automation may assign. CONFIRMED requires a human reviewer."""
    if status is not HypothesisStatus.SUPPORTED:
        return ConfidenceLevel.INCONCLUSIVE
    valid = [e for e in supports if e.quality is EvidenceQuality.VALID]
    if len(valid) >= 2 and not refutes:
        return ConfidenceLevel.PROBABLE
    return ConfidenceLevel.POSSIBLE


def numbers_in(text: str) -> list[float]:
    found = []
    for match in _NUMBER.finditer(text):
        if not match.group(2) and _WINDOW_UNIT.match(text, match.end()):
            continue
        found.append(float(match.group(1).replace(",", ".")))
    return found


def _evidence_numbers(evidence: Iterable[Evidence]) -> list[float]:
    values: list[float] = []
    for item in evidence:
        values.extend(numbers_in(item.summary))
        stats = item.statistics
        if stats is not None:
            values.extend(
                v
                for v in (
                    stats.minimum,
                    stats.maximum,
                    stats.mean,
                    stats.p95,
                    stats.last,
                    stats.baseline_mean,
                    stats.baseline_delta_pct,
                    float(stats.points),
                    float(stats.samples),
                    float(stats.missing),
                )
                if v is not None
            )
    return values


def _matches(value: float, known: list[float]) -> bool:
    return any(abs(value - k) <= max(0.5, abs(k) * 0.01) for k in known)


class Reviewer:
    def __init__(
        self,
        source: EvidenceSource,
        *,
        clock_skew: timedelta = CLOCK_SKEW,
        max_lookback: timedelta = MAX_LOOKBACK,
    ) -> None:
        self._source = source
        self._skew = clock_skew
        self._lookback = max_lookback

    def review(
        self,
        investigation: Investigation,
        hypotheses: Sequence[Hypothesis],
        proposed_state: InvestigationState,
        *,
        now: datetime,
    ) -> Review:
        findings: list[Finding] = []
        cited = {ref for h in hypotheses for ref in (*h.supports, *h.refutes)}
        loaded = {
            e.evidence_id: e
            for e in self._source.evidence(
                investigation.tenant_id, investigation.investigation_id, cited
            )
        }
        checked = [self._check(investigation, h, loaded, findings, now) for h in hypotheses]

        if proposed_state in {InvestigationState.CANCELLED, InvestigationState.FAILED}:
            state = proposed_state
        else:
            state = self._state(checked, proposed_state, findings)
        return Review(
            approved=not any(f.severity is Severity.BLOCK for f in findings),
            state=state,
            hypotheses=tuple(checked),
            findings=tuple(findings),
        )

    # ------------------------------------------------------------------ per hypothesis

    def _check(
        self,
        investigation: Investigation,
        hypothesis: Hypothesis,
        loaded: dict[UUID, Evidence],
        findings: list[Finding],
        now: datetime,
    ) -> Hypothesis:
        hid = hypothesis.hypothesis_id
        blocked = hypothesis.tenant_id != investigation.tenant_id or (
            hypothesis.investigation_id != investigation.investigation_id
        )
        if blocked:
            findings.append(
                Finding(
                    FindingCode.EVIDENCE_OUT_OF_SCOPE,
                    Severity.BLOCK,
                    "hipotese fora do escopo",
                    hid,
                )
            )

        def resolve(refs: tuple[UUID, ...]) -> list[Evidence]:
            nonlocal blocked
            good: list[Evidence] = []
            for ref in refs:
                evidence = loaded.get(ref)
                if evidence is None:
                    blocked = True
                    findings.append(
                        Finding(
                            FindingCode.EVIDENCE_NOT_FOUND,
                            Severity.BLOCK,
                            "evidencia citada nao existe nesta investigacao",
                            hid,
                            ref,
                        )
                    )
                    continue
                if not self._timestamps_ok(investigation, evidence, now):
                    blocked = True
                    findings.append(
                        Finding(
                            FindingCode.EVIDENCE_TIMESTAMP,
                            Severity.BLOCK,
                            "horario da evidencia impossivel para a investigacao",
                            hid,
                            ref,
                        )
                    )
                    continue
                good.append(evidence)
            return good

        supports = resolve(hypothesis.supports)
        refutes = resolve(hypothesis.refutes)
        status = hypothesis.status

        if status is HypothesisStatus.SUPPORTED:
            usable = [e for e in supports if e.quality is not EvidenceQuality.UNKNOWN]
            if not usable:
                blocked = True
                findings.append(
                    Finding(
                        FindingCode.SUPPORT_WITHOUT_USABLE_EVIDENCE,
                        Severity.BLOCK,
                        "hipotese sustentada sem evidencia utilizavel",
                        hid,
                    )
                )
            elif all(e.statistics is not None and e.statistics.stale for e in usable):
                findings.append(
                    Finding(
                        FindingCode.STALE_EVIDENCE,
                        Severity.WARN,
                        "sustentada apenas por evidencia desatualizada",
                        hid,
                    )
                )
            if refutes:
                findings.append(
                    Finding(
                        FindingCode.CONFLICTING_EVIDENCE,
                        Severity.WARN,
                        "ha evidencia contraria; mostrar ambas",
                        hid,
                    )
                )
            known = _evidence_numbers(supports + refutes)
            for value in numbers_in(f"{hypothesis.claim} {hypothesis.reasoning_summary}"):
                if not _matches(value, known):
                    blocked = True
                    findings.append(
                        Finding(
                            FindingCode.UNSUPPORTED_NUMBER,
                            Severity.BLOCK,
                            f"valor {value:g} nao aparece nas evidencias citadas",
                            hid,
                        )
                    )
        elif status is HypothesisStatus.REFUTED and not refutes:
            blocked = True
            findings.append(
                Finding(
                    FindingCode.REFUTE_WITHOUT_EVIDENCE,
                    Severity.BLOCK,
                    "hipotese refutada sem evidencia contraria",
                    hid,
                )
            )

        if blocked:
            return hypothesis.model_copy(
                update={
                    "status": HypothesisStatus.INCONCLUSIVE,
                    "confidence": ConfidenceLevel.INCONCLUSIVE,
                    "supports": tuple(e.evidence_id for e in supports),
                    "refutes": tuple(
                        e.evidence_id
                        for e in refutes
                        if e.evidence_id not in {s.evidence_id for s in supports}
                    ),
                }
            )

        expected = expected_confidence(status, supports, refutes)
        if hypothesis.confidence is not expected:
            findings.append(
                Finding(
                    FindingCode.CONFIDENCE_NOT_CALIBRATED,
                    Severity.BLOCK,
                    f"confianca {hypothesis.confidence.value} ajustada para {expected.value}",
                    hid,
                )
            )
            return hypothesis.model_copy(update={"confidence": expected})
        return hypothesis

    def _timestamps_ok(
        self, investigation: Investigation, evidence: Evidence, now: datetime
    ) -> bool:
        latest = min(now, investigation.deadline) + self._skew
        earliest = investigation.created_at - self._lookback
        return (
            evidence.retrieved_at <= latest
            and evidence.interval_end <= evidence.retrieved_at + self._skew
            and evidence.interval_start >= earliest
        )

    # ------------------------------------------------------------------ final state

    def _state(
        self,
        hypotheses: list[Hypothesis],
        proposed: InvestigationState,
        findings: list[Finding],
    ) -> InvestigationState:
        """Escalation is never undone; otherwise the state must follow the reviewed hypotheses."""
        if proposed is InvestigationState.ESCALATED:
            return proposed
        supported = sum(1 for h in hypotheses if h.status is HypothesisStatus.SUPPORTED)
        if supported > 1:
            state = InvestigationState.ESCALATED
        elif supported == 1:
            state = InvestigationState.COMPLETED
        else:
            state = InvestigationState.INCONCLUSIVE
        if state is not proposed:
            findings.append(
                Finding(
                    FindingCode.STATE_INCONSISTENT,
                    Severity.BLOCK,
                    f"estado {proposed.value} ajustado para {state.value}",
                )
            )
        return state
