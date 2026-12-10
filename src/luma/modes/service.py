"""Work sessions, versioned artifacts with four-eyes review, and the maturity trail.

- The tenant comes only from the authenticated ``Principal``; other tenants' ids look missing.
- Reads need ``viewer``; writing needs ``responder``.
- Artifacts are immutable versions. Content is size-limited, parsed for its media type and
  refused when it carries a literal secret. Approval needs a reviewer other than the author.
- A trail stage can only be ``done`` when it cites an approved artifact of the same tenant.
"""

import hashlib
import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID, uuid4

import yaml
from pydantic import Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from luma.domain.base import AwareDateTime, DomainModel
from luma.modes.catalog import (
    CATALOG,
    MEDIA_TYPES,
    STAGES,
    TRAIL,
    ArtifactKind,
    MediaType,
    Mode,
    Stage,
    mode_allows,
)
from luma.modes.secrets import find_secrets
from luma.persistence import tenant_transaction
from luma.persistence.models import (
    ArtifactRow,
    ArtifactVersionRow,
    MaturityStageRow,
    TopologyServiceRow,
    WorkSessionRow,
)
from luma.workspace import Conflict, Forbidden, NotFound, Principal, Role

MAX_CONTENT_BYTES = 256 * 1024
MAX_LIST = 200
ArtifactName = Annotated[
    str,
    Field(min_length=1, max_length=160, pattern=r"^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*$"),
]
ShortText = Annotated[str, Field(min_length=1, max_length=400)]


class InvalidArtifact(ValueError):
    """Content refused; the message names the rule, never the content."""


class SessionState(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class VersionStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    REJECTED = "rejected"


class StageStatus(StrEnum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    NOT_APPLICABLE = "not_applicable"


class WorkSession(DomainModel):
    session_id: UUID
    mode: Mode
    title: str
    service_id: UUID | None
    state: SessionState
    created_by: str
    created_at: AwareDateTime


_EXACT = DomainModel.model_config | {"str_strip_whitespace": False}


class ArtifactVersion(DomainModel):
    model_config = _EXACT  # content and hashes must stay byte-exact
    artifact_id: UUID
    session_id: UUID
    kind: ArtifactKind
    name: str
    media_type: MediaType
    version: int
    sha256: str
    sources: tuple[str, ...]
    gaps: tuple[str, ...]
    author: str
    status: VersionStatus
    reviewed_by: str | None
    reviewed_at: AwareDateTime | None
    review_note: str | None
    created_at: AwareDateTime
    content: str | None = None


class TrailEntry(DomainModel):
    stage: Stage
    order: int
    title: str
    done_when: str
    mode: Mode
    status: StageStatus
    note: str | None
    evidence: tuple[UUID, ...]
    updated_by: str | None
    updated_at: AwareDateTime | None


class Trail(DomainModel):
    service_id: UUID
    stages: tuple[TrailEntry, ...]
    next_stage: Stage | None
    done: int


class DraftInput(DomainModel):
    model_config = _EXACT
    kind: ArtifactKind
    name: ArtifactName
    content: str
    sources: Annotated[tuple[ShortText, ...], Field(max_length=50)] = ()
    gaps: Annotated[tuple[ShortText, ...], Field(max_length=50)] = ()


def validate_content(kind: ArtifactKind, content: str) -> MediaType:
    media = MEDIA_TYPES[kind]
    if not content.strip():
        raise InvalidArtifact("empty content")
    if len(content.encode()) > MAX_CONTENT_BYTES:
        raise InvalidArtifact("content larger than 256 KiB")
    findings = find_secrets(content)
    if findings:
        rules = ", ".join(sorted({f"{f.rule}@{f.line}" for f in findings}))
        raise InvalidArtifact(f"literal secret in content ({rules}); reference a vault or env")
    try:
        if media is MediaType.JSON:
            json.loads(content)
        elif media is MediaType.YAML:
            list(yaml.safe_load_all(content))
    except (ValueError, yaml.YAMLError):
        raise InvalidArtifact(f"content is not valid {media.value}") from None
    return media


def _version(row: ArtifactVersionRow, artifact: ArtifactRow, *, content: bool) -> ArtifactVersion:
    return ArtifactVersion(
        artifact_id=artifact.artifact_id,
        session_id=artifact.session_id,
        kind=ArtifactKind(artifact.kind),
        name=artifact.name,
        media_type=MediaType(artifact.media_type),
        version=row.version,
        sha256=row.sha256,
        sources=tuple(row.sources),
        gaps=tuple(row.gaps),
        author=row.author,
        status=VersionStatus(row.status),
        reviewed_by=row.reviewed_by,
        reviewed_at=row.reviewed_at,
        review_note=row.review_note,
        created_at=row.created_at,
        content=row.content if content else None,
    )


def _session(row: WorkSessionRow) -> WorkSession:
    return WorkSession(
        session_id=row.session_id,
        mode=Mode(row.mode),
        title=row.title,
        service_id=row.service_id,
        state=SessionState(row.state),
        created_by=row.created_by,
        created_at=row.created_at,
    )


class ModesService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._factory = factory
        self._clock = clock

    @property
    def factory(self) -> sessionmaker[Session]:
        return self._factory

    @staticmethod
    def _require(principal: Principal, role: Role) -> None:
        if not principal.has(role):
            raise Forbidden(f"{role.value} role required")

    # -- sessions -----------------------------------------------------------------------------

    def create_session(
        self, principal: Principal, mode: Mode, title: str, service_id: UUID | None = None
    ) -> WorkSession:
        self._require(principal, Role.RESPONDER)
        if mode not in CATALOG:
            raise NotFound("mode")
        clean = title.strip()
        if not 1 <= len(clean) <= 160:
            raise InvalidArtifact("title must have 1 to 160 characters")
        tenant = principal.tenant_id
        with tenant_transaction(self._factory, tenant) as db:
            if service_id is not None and self._service(db, tenant, service_id) is None:
                raise NotFound("service")
            row = WorkSessionRow(
                session_id=uuid4(),
                tenant_id=tenant,
                mode=mode.value,
                title=clean,
                service_id=service_id,
                state=SessionState.OPEN.value,
                created_by=principal.subject,
                created_at=self._clock(),
            )
            db.add(row)
            db.flush()
            return _session(row)

    def list_sessions(self, principal: Principal) -> list[WorkSession]:
        self._require(principal, Role.VIEWER)
        with tenant_transaction(self._factory, principal.tenant_id) as db:
            rows = db.scalars(
                select(WorkSessionRow)
                .where(WorkSessionRow.tenant_id == principal.tenant_id)
                .order_by(WorkSessionRow.created_at.desc())
                .limit(MAX_LIST)
            ).all()
            return [_session(row) for row in rows]

    def close_session(self, principal: Principal, session_id: UUID) -> WorkSession:
        self._require(principal, Role.RESPONDER)
        with tenant_transaction(self._factory, principal.tenant_id) as db:
            row = self._session_row(db, principal.tenant_id, session_id)
            if row.state == SessionState.CLOSED.value:
                raise Conflict("session already closed")
            row.state = SessionState.CLOSED.value
            return _session(row)

    # -- artifacts ----------------------------------------------------------------------------

    def add_draft(
        self,
        principal: Principal,
        session_id: UUID,
        draft: DraftInput,
        *,
        author: str | None = None,
    ) -> ArtifactVersion:
        """Store a new immutable version. ``author`` lets the agent sign its own drafts."""
        self._require(principal, Role.RESPONDER)
        tenant = principal.tenant_id
        media = validate_content(draft.kind, draft.content)
        with tenant_transaction(self._factory, tenant) as db:
            session = self._session_row(db, tenant, session_id)
            if session.state != SessionState.OPEN.value:
                raise Conflict("session is closed")
            if not mode_allows(Mode(session.mode), draft.kind):
                raise InvalidArtifact(f"mode {session.mode} does not produce {draft.kind.value}")
            artifact = db.scalars(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == tenant,
                    ArtifactRow.session_id == session_id,
                    ArtifactRow.name == draft.name,
                )
            ).one_or_none()
            now = self._clock()
            if artifact is None:
                artifact = ArtifactRow(
                    artifact_id=uuid4(),
                    tenant_id=tenant,
                    session_id=session_id,
                    kind=draft.kind.value,
                    name=draft.name,
                    media_type=media.value,
                    created_at=now,
                )
                db.add(artifact)
                db.flush()
            elif artifact.kind != draft.kind.value:
                raise Conflict("artifact name already used by another kind")
            latest = db.scalar(
                select(func.max(ArtifactVersionRow.version)).where(
                    ArtifactVersionRow.tenant_id == tenant,
                    ArtifactVersionRow.artifact_id == artifact.artifact_id,
                )
            )
            row = ArtifactVersionRow(
                version_id=uuid4(),
                tenant_id=tenant,
                artifact_id=artifact.artifact_id,
                version=(latest or 0) + 1,
                content=draft.content,
                sha256=hashlib.sha256(draft.content.encode()).hexdigest(),
                sources=list(draft.sources),
                gaps=list(draft.gaps),
                author=author or principal.subject,
                status=VersionStatus.DRAFT.value,
                created_at=now,
            )
            db.add(row)
            db.flush()
            return _version(row, artifact, content=False)

    def artifacts(self, principal: Principal, session_id: UUID) -> list[ArtifactVersion]:
        """Latest version of each artifact in the session, without content."""
        self._require(principal, Role.VIEWER)
        tenant = principal.tenant_id
        with tenant_transaction(self._factory, tenant) as db:
            self._session_row(db, tenant, session_id)
            artifacts = db.scalars(
                select(ArtifactRow)
                .where(ArtifactRow.tenant_id == tenant, ArtifactRow.session_id == session_id)
                .order_by(ArtifactRow.name)
            ).all()
            result = []
            for artifact in artifacts:
                row = db.scalars(
                    select(ArtifactVersionRow)
                    .where(
                        ArtifactVersionRow.tenant_id == tenant,
                        ArtifactVersionRow.artifact_id == artifact.artifact_id,
                    )
                    .order_by(ArtifactVersionRow.version.desc())
                    .limit(1)
                ).one()
                result.append(_version(row, artifact, content=False))
            return result

    def version(
        self, principal: Principal, artifact_id: UUID, version: int | None = None
    ) -> ArtifactVersion:
        """One version with content (latest when ``version`` is None)."""
        self._require(principal, Role.VIEWER)
        tenant = principal.tenant_id
        with tenant_transaction(self._factory, tenant) as db:
            artifact, row = self._version_rows(db, tenant, artifact_id, version)
            return _version(row, artifact, content=True)

    def review(
        self,
        principal: Principal,
        artifact_id: UUID,
        version: int,
        *,
        approve: bool,
        note: str | None = None,
    ) -> ArtifactVersion:
        self._require(principal, Role.RESPONDER)
        tenant = principal.tenant_id
        if note is not None and len(note) > 2000:
            raise InvalidArtifact("note longer than 2000 characters")
        with tenant_transaction(self._factory, tenant) as db:
            artifact, row = self._version_rows(db, tenant, artifact_id, version)
            if row.author == principal.subject:
                raise Forbidden("the author cannot review their own artifact")
            status = VersionStatus.APPROVED if approve else VersionStatus.REJECTED
            now = self._clock()
            updated = db.execute(
                update(ArtifactVersionRow)
                .where(
                    ArtifactVersionRow.version_id == row.version_id,
                    ArtifactVersionRow.status == VersionStatus.DRAFT.value,
                )
                .values(
                    status=status.value,
                    reviewed_by=principal.subject,
                    reviewed_at=now,
                    review_note=note,
                )
            )
            if updated.rowcount != 1:  # type: ignore[attr-defined]
                raise Conflict("version already reviewed")
            db.refresh(row)
            return _version(row, artifact, content=False)

    def approved_input(
        self, principal: Principal, artifact_id: UUID, kind: ArtifactKind
    ) -> ArtifactVersion:
        """Latest version of an artifact used as input by another mode; must be approved."""
        found = self.version(principal, artifact_id)
        if found.kind is not kind:
            raise InvalidArtifact(f"artifact is not a {kind.value}")
        if found.status is not VersionStatus.APPROVED:
            raise Conflict(f"{kind.value} must be approved before it is used")
        return found

    def add_drafts(
        self,
        principal: Principal,
        session_id: UUID,
        drafts: Sequence[DraftInput],
        *,
        author: str,
    ) -> list[ArtifactVersion]:
        """Validate every draft first, then store them; one bad file stores nothing."""
        for item in drafts:
            validate_content(item.kind, item.content)
        return [self.add_draft(principal, session_id, item, author=author) for item in drafts]

    # -- maturity trail -----------------------------------------------------------------------

    def trail(self, principal: Principal, service_id: UUID) -> Trail:
        self._require(principal, Role.VIEWER)
        tenant = principal.tenant_id
        with tenant_transaction(self._factory, tenant) as db:
            if self._service(db, tenant, service_id) is None:
                raise NotFound("service")
            rows = {
                row.stage: row
                for row in db.scalars(
                    select(MaturityStageRow).where(
                        MaturityStageRow.tenant_id == tenant,
                        MaturityStageRow.service_id == service_id,
                    )
                ).all()
            }
        entries = []
        for spec in TRAIL:
            row = rows.get(spec.stage.value)
            entries.append(
                TrailEntry(
                    stage=spec.stage,
                    order=spec.order,
                    title=spec.title,
                    done_when=spec.done_when,
                    mode=spec.mode,
                    status=StageStatus(row.status) if row else StageStatus.NOT_STARTED,
                    note=row.note if row else None,
                    evidence=tuple(UUID(item) for item in row.evidence) if row else (),
                    updated_by=row.updated_by if row else None,
                    updated_at=row.updated_at if row else None,
                )
            )
        finished = {StageStatus.DONE, StageStatus.NOT_APPLICABLE}
        pending = [entry.stage for entry in entries if entry.status not in finished]
        return Trail(
            service_id=service_id,
            stages=tuple(entries),
            next_stage=pending[0] if pending else None,
            done=sum(1 for entry in entries if entry.status in finished),
        )

    def set_stage(
        self,
        principal: Principal,
        service_id: UUID,
        stage: Stage,
        status: StageStatus,
        *,
        note: str | None = None,
        evidence: Sequence[UUID] = (),
    ) -> Trail:
        self._require(principal, Role.RESPONDER)
        if stage not in STAGES:
            raise NotFound("stage")
        if note is not None and len(note) > 2000:
            raise InvalidArtifact("note longer than 2000 characters")
        if status is StageStatus.NOT_APPLICABLE and not (note and note.strip()):
            raise InvalidArtifact("not_applicable needs a note explaining why")
        tenant = principal.tenant_id
        with tenant_transaction(self._factory, tenant) as db:
            if self._service(db, tenant, service_id) is None:
                raise NotFound("service")
            approved = self._approved_artifacts(db, tenant, evidence)
            if len(approved) != len(set(evidence)):
                raise InvalidArtifact("evidence must be approved artifacts of this tenant")
            if status is StageStatus.DONE and not approved:
                raise InvalidArtifact("done needs at least one approved artifact as evidence")
            row = db.get(MaturityStageRow, (tenant, service_id, stage.value))
            values = {
                "status": status.value,
                "note": note,
                "evidence": sorted(str(item) for item in approved),
                "updated_by": principal.subject,
                "updated_at": self._clock(),
            }
            if row is None:
                db.add(
                    MaturityStageRow(
                        tenant_id=tenant, service_id=service_id, stage=stage.value, **values
                    )
                )
            else:
                for key, value in values.items():
                    setattr(row, key, value)
        return self.trail(principal, service_id)

    # -- helpers ------------------------------------------------------------------------------

    @staticmethod
    def _service(db: Session, tenant: UUID, service_id: UUID) -> TopologyServiceRow | None:
        return db.scalars(
            select(TopologyServiceRow).where(
                TopologyServiceRow.tenant_id == tenant,
                TopologyServiceRow.service_id == service_id,
            )
        ).one_or_none()

    @staticmethod
    def _session_row(db: Session, tenant: UUID, session_id: UUID) -> WorkSessionRow:
        row = db.scalars(
            select(WorkSessionRow).where(
                WorkSessionRow.tenant_id == tenant, WorkSessionRow.session_id == session_id
            )
        ).one_or_none()
        if row is None:
            raise NotFound("session")
        return row

    @staticmethod
    def _version_rows(
        db: Session, tenant: UUID, artifact_id: UUID, version: int | None
    ) -> tuple[ArtifactRow, ArtifactVersionRow]:
        artifact = db.scalars(
            select(ArtifactRow).where(
                ArtifactRow.tenant_id == tenant, ArtifactRow.artifact_id == artifact_id
            )
        ).one_or_none()
        if artifact is None:
            raise NotFound("artifact")
        query = select(ArtifactVersionRow).where(
            ArtifactVersionRow.tenant_id == tenant,
            ArtifactVersionRow.artifact_id == artifact_id,
        )
        if version is None:
            query = query.order_by(ArtifactVersionRow.version.desc()).limit(1)
        else:
            query = query.where(ArtifactVersionRow.version == version)
        row = db.scalars(query).one_or_none()
        if row is None:
            raise NotFound("version")
        return artifact, row

    @staticmethod
    def _approved_artifacts(db: Session, tenant: UUID, evidence: Sequence[UUID]) -> set[UUID]:
        if not evidence:
            return set()
        found = db.scalars(
            select(ArtifactVersionRow.artifact_id).where(
                ArtifactVersionRow.tenant_id == tenant,
                ArtifactVersionRow.artifact_id.in_(list(set(evidence))),
                ArtifactVersionRow.status == VersionStatus.APPROVED.value,
            )
        ).all()
        return set(found)
