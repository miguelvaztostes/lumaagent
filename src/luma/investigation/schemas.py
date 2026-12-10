"""Closed schemas for what the model may return. Everything here is untrusted until the
investigator validates it: evidence IDs, resource IDs and tool arguments included."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Claim = Annotated[str, Field(min_length=1, max_length=500)]
Note = Annotated[str, Field(max_length=600)]
EvidenceRef = Annotated[str, Field(max_length=64)]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProposedQuery(_Closed):
    tool: Annotated[str, Field(min_length=1, max_length=64)]
    resource_id: Annotated[str, Field(min_length=1, max_length=64)]
    arguments_json: Annotated[str, Field(max_length=2_000)]


class ProposedHypothesis(_Closed):
    claim: Claim
    kind: Literal["cause", "alternative", "monitoring_failure"]
    query: ProposedQuery


class PlanOutput(_Closed):
    hypotheses: Annotated[list[ProposedHypothesis], Field(min_length=1, max_length=3)]


class HypothesisAssessment(_Closed):
    index: Annotated[int, Field(ge=0, le=2)]
    status: Literal["supported", "refuted", "inconclusive", "untested"]
    supports: Annotated[list[EvidenceRef], Field(max_length=10)]
    refutes: Annotated[list[EvidenceRef], Field(max_length=10)]
    missing: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=5)]
    summary: Note


class NextQuery(_Closed):
    index: Annotated[int, Field(ge=0, le=2)]
    query: ProposedQuery


class AssessOutput(_Closed):
    assessments: Annotated[list[HypothesisAssessment], Field(max_length=3)]
    next_queries: Annotated[list[NextQuery], Field(max_length=3)]
    finished: bool
