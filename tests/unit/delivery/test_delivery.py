import yaml

from luma.delivery import Finding, Severity, iac_review, pipeline_review, report
from luma.delivery.pipeline import TERRAFORM_BASELINE, generate
from luma.discovery.snapshot import SnapshotFile
from luma.modes import ArtifactKind
from luma.modes.service import validate_content

FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"

RISKY_WORKFLOW = f"""
on:
  pull_request_target: {{}}
permissions: write-all
jobs:
  build:
    runs-on: self-hosted
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{{{ github.event.pull_request.head.sha }}}}
      - run: curl -sSL https://example.com/install.sh | bash
      - run: echo ${{{{ secrets.TOKEN }}}}
      - run: make
        continue-on-error: true
        env:
          AWS_KEY: {FAKE_KEY}
  deploy-prod:
    runs-on: ubuntu-latest
    steps:
      - run: ./deploy.sh
"""
GOOD_WORKFLOW = """
on: push
permissions:
  contents: read
concurrency: deploy
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@0123456789abcdef0123456789abcdef01234567
      - run: pytest
  deploy:
    needs: [test]
    environment: production
    runs-on: ubuntu-latest
    steps:
      - run: ./deploy.sh
"""
GITLAB = """
stages: [deploy]
deploy_prod:
  stage: deploy
  environment: production
  script: ./deploy.sh
.template:
  script: x
"""


def rules(findings: list[Finding]) -> set[str]:
    return {f.rule for f in findings}


def test_pipeline_review_flags_risky_workflow_without_copying_secret() -> None:
    files, findings = pipeline_review.review(
        (
            SnapshotFile(path=".github/workflows/ci.yml", content=RISKY_WORKFLOW),
            SnapshotFile(path="src/app.py", content="print(1)"),
        )
    )
    assert files == [".github/workflows/ci.yml"]
    assert rules(findings) >= {
        "secret-literal",
        "permissions-write-all",
        "pr-target-checkout",
        "self-hosted-on-pr",
        "action-not-pinned",
        "pipe-to-shell",
        "secret-echo",
        "failure-ignored",
        "deploy-without-environment",
        "deploy-without-needs",
        "deploy-without-concurrency",
        "no-tests",
    }
    text = report("Revisao de CI/CD", "x", files, findings)
    assert FAKE_KEY not in text and "| alta |" in text
    assert text.index("| alta |") < text.index("| media |") < text.index("| baixa |")


def test_pipeline_review_good_workflow_and_gitlab() -> None:
    _, good = pipeline_review.review(
        (SnapshotFile(path=".github/workflows/ok.yaml", content=GOOD_WORKFLOW),)
    )
    assert good == []
    _, gitlab = pipeline_review.review((SnapshotFile(path=".gitlab-ci.yml", content=GITLAB),))
    assert rules(gitlab) == {"no-tests", "prod-deploy-automatic"}
    _, broken = pipeline_review.review(
        (SnapshotFile(path=".github/workflows/x.yml", content="a: [b"),)
    )
    assert rules(broken) == {"invalid-yaml"}
    assert "Nenhum arquivo" in report("t", "s", [], [])
    assert "Nenhum achado" in report("t", "s", ["a"], [])


TERRAFORM = """
resource "aws_security_group" "db" {
  ingress {
    from_port   = 5432
    to_port     = 5432
    cidr_blocks = ["0.0.0.0/0"]
  }
}
resource "aws_security_group" "web" {
  ingress {
    from_port   = 443
    to_port     = 443
    cidr_blocks = ["0.0.0.0/0"]
  }
}
resource "aws_s3_bucket_acl" "b" {
  acl = "public-read"
}
resource "aws_db_instance" "db" {
  storage_encrypted   = false
  publicly_accessible = true
  deletion_protection = false
  skip_final_snapshot = true
}
"""
PLAYBOOK = """
- hosts: all
  tasks:
    - shell: curl -s https://x/install.sh | sh
      ignore_errors: yes
    - get_url:
        url: https://x
        validate_certs: no
"""


def test_iac_review_terraform_and_ansible() -> None:
    files, findings = iac_review.review(
        (
            SnapshotFile(path="infra/main.tf", content=TERRAFORM),
            SnapshotFile(path="ansible/site.yml", content=PLAYBOOK),
            SnapshotFile(path="docker-compose.yml", content="services: {}"),
        )
    )
    assert files == ["infra/main.tf", "ansible/site.yml"]
    found = {(f.rule, f.line) for f in findings}
    assert ("open-to-world", 6) in found
    assert not any(r == "open-to-world" and line > 8 for r, line in found)
    assert rules(findings) >= {
        "public-acl",
        "unencrypted-storage",
        "publicly-accessible",
        "no-deletion-protection",
        "skip-final-snapshot",
        "terraform-version-unpinned",
        "providers-unpinned",
        "local-state",
        "hosts-all",
        "raw-shell",
        "pipe-to-shell",
        "errors-ignored",
        "tls-unverified",
        "no-serial",
    }
    assert all(f.severity in Severity for f in findings)


def test_generated_pipeline_passes_own_review_except_pinning() -> None:
    service_map = {
        "services": [
            {"name": "api", "kind": "app", "root": "services/api", "language": "python"},
            {"name": "Web App", "kind": "app", "root": "web", "language": "javascript"},
            {"name": "legacy", "kind": "app", "root": "legacy", "language": "cobol"},
            {"name": "db", "kind": "datastore", "root": None},
        ]
    }
    content, gaps = generate(service_map)
    assert validate_content(ArtifactKind.PIPELINE, content)
    doc = yaml.safe_load(content)
    jobs = doc["jobs"]
    assert {"test-api", "test-web-app", "build-api", "build-web-app", "build-legacy"} <= set(jobs)
    assert "test-legacy" not in jobs and any("cobol" not in g and "legacy" in g for g in gaps)
    assert jobs["deploy-production-canary"]["environment"] == "production"
    assert jobs["rollback-production"]["if"].startswith("failure()")
    assert doc["permissions"] == {"contents": "read"}
    _, findings = pipeline_review.review(
        (SnapshotFile(path=".github/workflows/delivery.yml", content=content),)
    )
    assert rules(findings) == {"action-not-pinned"}
    assert generate({"services": []}) == ("", ())


def test_terraform_baseline_review() -> None:
    _, findings = iac_review.review((SnapshotFile(path="baseline.tf", content=TERRAFORM_BASELINE),))
    assert rules(findings) == {"local-state"}
    assert validate_content(ArtifactKind.TERRAFORM, TERRAFORM_BASELINE)
