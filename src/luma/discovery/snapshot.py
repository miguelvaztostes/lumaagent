"""A bounded, secret-free snapshot of a repository, the only input discovery reads.

Discovery never clones or executes anything. The operator (or a read-only connector later)
produces a snapshot; files that usually hold secrets are skipped by name before reading, and the
scanner never stores file contents, only facts with ``path:line`` provenance.

CLI: ``python -m luma.discovery.snapshot /path/to/repo > snapshot.json``
"""

import fnmatch
import json
import sys
from pathlib import Path, PurePosixPath
from typing import Annotated

from pydantic import Field, field_validator

from luma.domain.base import DomainModel

MAX_FILES = 2_000
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        "vendor",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
        ".next",
        "target",
        ".terraform",
        ".idea",
        ".vscode",
        "coverage",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "secrets",
        ".secrets",
    }
)
EXCLUDED_FILES = (
    ".env",
    ".env.*",
    "*.env",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "id_rsa*",
    "id_ed25519*",
    "*.tfstate",
    "*.tfstate.*",
    "*.tfvars",
    "credentials*",
    "*secret*",
    "*.kdbx",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "kubeconfig*",
    "*.sqlite",
    "*.db",
)
INTERESTING = (
    "*.py",
    "*.js",
    "*.mjs",
    "*.cjs",
    "*.ts",
    "*.tsx",
    "*.jsx",
    "*.go",
    "*.java",
    "*.kt",
    "*.rb",
    "*.php",
    "*.cs",
    "*.rs",
    "*.tf",
    "*.yml",
    "*.yaml",
    "*.json",
    "*.toml",
    "*.xml",
    "*.gradle",
    "*.kts",
    "*.md",
    "Dockerfile",
    "Dockerfile.*",
    "*.dockerfile",
    "Makefile",
    "Procfile",
    "Jenkinsfile",
    "go.mod",
    "Gemfile",
    "requirements*.txt",
    "*.cfg",
    "*.ini",
    "*.conf",
)


def is_excluded(path: str) -> bool:
    parts = PurePosixPath(path).parts
    if any(part in EXCLUDED_DIRS for part in parts[:-1]):
        return True
    name = parts[-1].lower() if parts else ""
    return any(fnmatch.fnmatch(name, pattern) for pattern in EXCLUDED_FILES)


def is_interesting(path: str) -> bool:
    name = PurePosixPath(path).name
    return any(fnmatch.fnmatch(name, pattern) for pattern in INTERESTING)


class SnapshotFile(DomainModel):
    # Keep content byte-exact so reviews report the real line numbers.
    model_config = DomainModel.model_config | {"str_strip_whitespace": False}

    path: Annotated[str, Field(min_length=1, max_length=400)]
    content: Annotated[str, Field(max_length=MAX_FILE_BYTES)]

    @field_validator("path")
    @classmethod
    def _relative_and_clean(cls, value: str) -> str:
        value = value.strip()
        pure = PurePosixPath(value)
        if pure.is_absolute() or ".." in pure.parts or "\\" in value or value.startswith("~"):
            raise ValueError("path must be relative and inside the repository")
        return str(pure)


class RepositorySnapshot(DomainModel):
    name: Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_.\-/]+$")]
    files: Annotated[tuple[SnapshotFile, ...], Field(max_length=MAX_FILES)]

    @field_validator("files")
    @classmethod
    def _bounded(cls, value: tuple[SnapshotFile, ...]) -> tuple[SnapshotFile, ...]:
        if sum(len(item.content.encode()) for item in value) > MAX_TOTAL_BYTES:
            raise ValueError("snapshot larger than 20 MiB")
        return value

    def usable_files(self) -> tuple[SnapshotFile, ...]:
        """Files that may be read: excluded names are dropped even if a client sent them."""
        total = 0
        kept = []
        for item in sorted(self.files, key=lambda f: f.path):
            if is_excluded(item.path) or not is_interesting(item.path):
                continue
            total += len(item.content.encode())
            if total > MAX_TOTAL_BYTES:
                break
            kept.append(item)
        return tuple(kept)


def build_snapshot(root: Path, name: str | None = None) -> RepositorySnapshot:
    files: list[SnapshotFile] = []
    total = 0
    for path in sorted(root.rglob("*")):
        if len(files) >= MAX_FILES:
            break
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if is_excluded(relative) or not is_interesting(relative):
            continue
        size = path.stat().st_size
        if size > MAX_FILE_BYTES or total + size > MAX_TOTAL_BYTES:
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        total += size
        files.append(SnapshotFile(path=relative, content=content))
    return RepositorySnapshot(name=name or root.resolve().name, files=tuple(files))


def main() -> None:  # pragma: no cover - thin CLI
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m luma.discovery.snapshot /path/to/repo")
    snapshot = build_snapshot(Path(sys.argv[1]))
    sys.stdout.write(snapshot.model_dump_json())
    sys.stderr.write(json.dumps({"files": len(snapshot.files)}) + "\n")


if __name__ == "__main__":  # pragma: no cover
    main()
