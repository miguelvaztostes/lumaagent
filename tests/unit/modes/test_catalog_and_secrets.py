import pytest

from luma.modes import (
    CATALOG,
    MEDIA_TYPES,
    TRAIL,
    ArtifactKind,
    InvalidArtifact,
    MediaType,
    Mode,
    find_secrets,
    mode_allows,
    validate_content,
)


def test_catalog_covers_every_mode_and_kind() -> None:
    assert set(CATALOG) == set(Mode)
    produced = set().union(*(spec.artifacts for spec in CATALOG.values()))
    assert produced == set(ArtifactKind)
    assert set(MEDIA_TYPES) == set(ArtifactKind)
    assert not any(spec.writes_outside for spec in CATALOG.values())
    assert mode_allows(Mode.SLO, ArtifactKind.SLO_SPEC)
    assert not mode_allows(Mode.POSTMORTEM, ArtifactKind.TERRAFORM)


def test_trail_is_ordered_and_each_stage_has_a_mode() -> None:
    assert [spec.order for spec in TRAIL] == list(range(1, 11))
    assert all(spec.mode in CATALOG and spec.done_when for spec in TRAIL)


SAFE = [
    'db_password: "{{ vault_db_password }}"',
    "api_key: ${API_KEY}",
    "token_ref: env:LUMA_CONNECTOR_SECRET_X",
    "password = var.db_password",
    "client_secret: !vault |",
    "secret_name: app-secrets",
    "password_file: /run/secrets/db",
    "tokens: 3",
    "password: <SET IN VAULT>",
    "password: changeme",
    "valueFrom: {secretKeyRef: {name: db, key: password}}",
    '{password: "{{ x }}"}',
]
UNSAFE = [
    ("password: hunter2hunter", "literal_secret"),
    ('api_key = "abcd1234efgh"', "literal_secret"),
    ("url: postgres://app:Sup3rS3cret@db/app", "url_credentials"),
    ("key: AKIAABCDEFGHIJKLMNOP", "aws_access_key"),
    ("OPENAI=sk-proj-aaaaaaaaaaaaaaaaaaaaaaaa", "llm_api_key"),
    ("-----BEGIN OPENSSH PRIVATE KEY-----", "private_key"),
    ("gh: ghp_" + "a" * 36, "github_token"),
    ('x = {"api_key": "zzzzzz9999"}', "literal_secret"),
]


@pytest.mark.parametrize("line", SAFE)
def test_references_and_placeholders_are_allowed(line: str) -> None:
    assert find_secrets(line) == []


@pytest.mark.parametrize(("line", "rule"), UNSAFE)
def test_literal_secrets_are_found_by_rule_and_line(line: str, rule: str) -> None:
    findings = find_secrets("ok: 1\n" + line)
    assert any(f.rule == rule and f.line == 2 for f in findings)


def test_validate_content_parses_by_media_type_and_never_echoes_secrets() -> None:
    assert validate_content(ArtifactKind.SERVICE_MAP, '{"services": []}') is MediaType.JSON
    assert validate_content(ArtifactKind.RUNBOOK, "# Runbook\n") is MediaType.MARKDOWN
    assert validate_content(ArtifactKind.TERRAFORM, 'resource "x" "y" {}') is MediaType.HCL
    with pytest.raises(InvalidArtifact, match="json"):
        validate_content(ArtifactKind.SERVICE_MAP, "{not json")
    with pytest.raises(InvalidArtifact) as error:
        validate_content(ArtifactKind.RUNBOOK, "token: abcdefghij123")
    assert "abcdefghij123" not in str(error.value)
