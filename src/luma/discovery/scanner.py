"""Deterministic repository discovery: facts with provenance, services, routes and gaps.

Nothing here guesses silently: every service, route and signal points to the facts (and so to
``path:line``) it came from. What is not found becomes a gap. File contents are never stored and
values of environment variables are never read, only their names.
"""

import json
import posixpath
import re
import tomllib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

import yaml

from luma.discovery.snapshot import RepositorySnapshot, SnapshotFile

DATASTORES = {
    "postgres": "postgresql",
    "postgresql": "postgresql",
    "psycopg": "postgresql",
    "psycopg2": "postgresql",
    "asyncpg": "postgresql",
    "pg": "postgresql",
    "mysql": "mysql",
    "mariadb": "mysql",
    "mysql2": "mysql",
    "pymysql": "mysql",
    "mongo": "mongodb",
    "mongodb": "mongodb",
    "mongoose": "mongodb",
    "pymongo": "mongodb",
    "redis": "redis",
    "ioredis": "redis",
    "memcached": "memcached",
    "elasticsearch": "elasticsearch",
    "opensearch": "opensearch",
}
QUEUES = {
    "rabbitmq": "rabbitmq",
    "amqplib": "rabbitmq",
    "pika": "rabbitmq",
    "kafka": "kafka",
    "kafkajs": "kafka",
    "confluent-kafka": "kafka",
    "nats": "nats",
    "celery": "celery",
    "bullmq": "redis-queue",
    "sqs": "sqs",
}
FRAMEWORKS = {
    "fastapi": "fastapi",
    "django": "django",
    "flask": "flask",
    "express": "express",
    "next": "nextjs",
    "@nestjs/core": "nestjs",
    "koa": "koa",
    "fastify": "fastify",
    "spring-boot": "spring-boot",
    "rails": "rails",
    "gin-gonic/gin": "gin",
    "labstack/echo": "echo",
    "gofiber/fiber": "fiber",
    "laravel/framework": "laravel",
}
OBSERVABILITY = {
    "prometheus-client": "metrics",
    "prometheus_client": "metrics",
    "prom-client": "metrics",
    "micrometer": "metrics",
    "prometheus/client_golang": "metrics",
    "statsd": "metrics",
    "opentelemetry": "tracing",
    "@opentelemetry": "tracing",
    "go.opentelemetry.io": "tracing",
    "ddtrace": "tracing",
    "dd-trace": "tracing",
    "newrelic": "tracing",
    "elastic-apm": "tracing",
    "sentry": "errors",
    "@sentry": "errors",
    "sentry-sdk": "errors",
    "rollbar": "errors",
    "structlog": "logs",
    "loguru": "logs",
    "winston": "logs",
    "pino": "logs",
    "logrus": "logs",
    "zap": "logs",
    "python-json-logger": "logs",
}
IMAGE_KINDS = {
    **{k: "datastore" for k in DATASTORES},
    **{k: "queue" for k in QUEUES},
    "nginx": "proxy",
    "traefik": "proxy",
    "haproxy": "proxy",
    "envoy": "proxy",
}

ROUTE_PATTERNS = (
    re.compile(
        r"""@(?:\w+\.)?(?:get|post|put|patch|delete|route|api_route)\(\s*["']([^"']+)["']"""
    ),
    re.compile(
        r"""\b(?:app|router|server)\.(?:get|post|put|patch|delete|all|use)\(\s*["'`](/[^"'`]*)["'`]"""
    ),
    re.compile(r"""\bpath\(\s*["']([^"']*)["']"""),  # django
    re.compile(r"""\.(?:GET|POST|PUT|PATCH|DELETE|Handle|HandleFunc)\(\s*"(/[^"]*)\""""),  # go
    re.compile(
        r"""@(?:Get|Post|Put|Patch|Delete|Request)Mapping\(\s*(?:value\s*=\s*)?"([^"]+)\""""
    ),
)
ENV_PATTERN = re.compile(
    r"""(?:os\.environ(?:\.get)?\(?\[?\s*|os\.getenv\(\s*|process\.env\.|getenv\(\s*|ENV\[)["']?([A-Z][A-Z0-9_]{2,60})"""
)
HEALTH = re.compile(r"/(health|healthz|ready|readyz|live|livez|ping|status)\b")

JOURNEY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Login e sessao", ("login", "logout", "auth", "signin", "oauth", "sso", "password")),
    ("Cadastro", ("signup", "register", "onboarding")),
    (
        "Compra e pagamento",
        (
            "cart",
            "checkout",
            "order",
            "payment",
            "pay",
            "billing",
            "invoice",
            "subscription",
            "pix",
        ),
    ),
    ("Busca e catalogo", ("search", "catalog", "product", "item", "listing")),
    ("Envio de arquivos", ("upload", "file", "media", "attachment")),
    ("Notificacoes", ("notify", "notification", "webhook", "email", "sms")),
)


@dataclass(frozen=True, slots=True)
class Fact:
    fact_id: str
    kind: str
    value: str
    source: str  # path:line
    scope: str  # service root or "repo"


@dataclass
class ServiceCandidate:
    name: str
    kind: str
    root: str | None  # None: image-only service (no code in this repository)
    language: str | None = None
    frameworks: set[str] = field(default_factory=set)
    image: str | None = None
    ports: set[str] = field(default_factory=set)
    depends_on: set[str] = field(default_factory=set)
    datastores: set[str] = field(default_factory=set)
    queues: set[str] = field(default_factory=set)
    signals: set[str] = field(default_factory=set)
    routes: list[str] = field(default_factory=list)
    env: set[str] = field(default_factory=set)
    facts: list[str] = field(default_factory=list)


@dataclass
class DiscoveryReport:
    repository: str
    facts: list[Fact]
    services: dict[str, ServiceCandidate]
    journeys: list[dict[str, Any]]
    gaps: list[str]
    files_read: int

    def service_map(self) -> dict[str, Any]:
        return {
            "repository": self.repository,
            "files_read": self.files_read,
            "services": [
                {
                    "name": s.name,
                    "kind": s.kind,
                    "root": s.root,
                    "language": s.language,
                    "frameworks": sorted(s.frameworks),
                    "image": s.image,
                    "ports": sorted(s.ports),
                    "depends_on": sorted(s.depends_on),
                    "datastores": sorted(s.datastores),
                    "queues": sorted(s.queues),
                    "signals": {
                        name: name in s.signals
                        for name in ("metrics", "tracing", "logs", "errors", "health")
                    },
                    "routes": len(s.routes),
                    "env_references": sorted(s.env),
                    "facts": s.facts,
                }
                for s in sorted(self.services.values(), key=lambda item: item.name)
            ],
            "facts": [
                {"id": f.fact_id, "kind": f.kind, "value": f.value, "source": f.source}
                for f in self.facts
            ],
            "gaps": self.gaps,
        }

    def journey_map(self) -> dict[str, Any]:
        return {"repository": self.repository, "journeys": self.journeys, "gaps": self.gaps}


class _Collector:
    def __init__(self) -> None:
        self.facts: list[Fact] = []

    def add(self, kind: str, value: str, path: str, line: int, scope: str) -> Fact:
        fact = Fact(f"f{len(self.facts) + 1}", kind, value[:200], f"{path}:{line}", scope)
        self.facts.append(fact)
        return fact


def _line_of(content: str, needle: str) -> int:
    index = content.find(needle)
    return content.count("\n", 0, index) + 1 if index >= 0 else 1


def _service_root(path: str, roots: Iterable[str]) -> str:
    """Longest declared root that contains ``path``; ``.`` when none does."""
    matches = [r for r in roots if r != "." and (path == r or path.startswith(r + "/"))]
    return max(matches, key=len) if matches else "."


def _dependency_names(item: SnapshotFile) -> list[tuple[str, int]]:
    name = PurePosixPath(item.path).name
    found: list[tuple[str, int]] = []
    try:
        if name == "package.json":
            data = json.loads(item.content)
            for section in ("dependencies", "devDependencies"):
                for dep in data.get(section) or {}:
                    found.append((dep.lower(), _line_of(item.content, f'"{dep}"')))
        elif name == "pyproject.toml":
            data = tomllib.loads(item.content)
            deps = list(data.get("project", {}).get("dependencies", []))
            deps += list(data.get("tool", {}).get("poetry", {}).get("dependencies", {}))
            for dep in deps:
                base = re.split(r"[\s<>=!~\[;]", str(dep), maxsplit=1)[0].lower()
                found.append((base, _line_of(item.content, base)))
        elif name.startswith("requirements") and name.endswith(".txt"):
            for number, line in enumerate(item.content.splitlines(), start=1):
                base = re.split(r"[\s<>=!~\[;#]", line.strip(), maxsplit=1)[0].lower()
                if base:
                    found.append((base, number))
        elif name == "go.mod":
            for number, line in enumerate(item.content.splitlines(), start=1):
                match = re.match(r"\s*(?:require\s+)?([a-z0-9.\-]+/[^\s]+)\s+v", line)
                if match:
                    found.append((match.group(1).lower(), number))
        elif name in {"pom.xml", "build.gradle", "build.gradle.kts", "Gemfile", "composer.json"}:
            for number, line in enumerate(item.content.splitlines(), start=1):
                for match in re.finditer(r"[\w.\-/@]+", line.lower()):
                    found.append((match.group(0), number))
    except (ValueError, tomllib.TOMLDecodeError, AttributeError, TypeError):
        return []
    return found


LANGUAGE_BY_MANIFEST = {
    "package.json": "javascript",
    "pyproject.toml": "python",
    "requirements.txt": "python",
    "go.mod": "go",
    "pom.xml": "java",
    "build.gradle": "java",
    "build.gradle.kts": "kotlin",
    "Gemfile": "ruby",
    "composer.json": "php",
    "Cargo.toml": "rust",
}


def _classify(dep: str) -> tuple[str, str] | None:
    for table, kind in ((FRAMEWORKS, "framework"), (DATASTORES, "datastore"), (QUEUES, "queue")):
        if dep in table:
            return kind, table[dep]
    for prefix, signal in OBSERVABILITY.items():
        if (
            dep == prefix
            or dep.startswith(prefix + "/")
            or dep.startswith(prefix + "-")
            or (prefix.endswith("opentelemetry") and "opentelemetry" in dep)
        ):
            return "signal", signal
    for suffix, framework in FRAMEWORKS.items():
        if "/" in suffix and dep.endswith(suffix):
            return "framework", framework
    if "spring-boot-starter" in dep:
        return "framework", "spring-boot"
    return None


def scan(snapshot: RepositorySnapshot) -> DiscoveryReport:
    files = snapshot.usable_files()
    collector = _Collector()
    services: dict[str, ServiceCandidate] = {}

    # 1. Services declared by compose and Kubernetes.
    for item in files:
        name = PurePosixPath(item.path).name
        if not name.endswith((".yml", ".yaml")):
            continue
        try:
            documents = [d for d in yaml.safe_load_all(item.content) if isinstance(d, dict)]
        except yaml.YAMLError:
            continue
        for doc in documents:
            if "compose" in name or ("services" in doc and isinstance(doc["services"], dict)):
                for svc, spec in (doc.get("services") or {}).items():
                    if not isinstance(spec, dict):
                        continue
                    image = str(spec.get("image") or "")
                    base = image.split("/")[-1].split(":")[0].lower()
                    build = spec.get("build")
                    context = build.get("context", ".") if isinstance(build, dict) else build
                    parent = str(PurePosixPath(item.path).parent)
                    root = (
                        posixpath.normpath(posixpath.join(parent, str(context))) if build else None
                    )
                    kind = next(
                        (k for prefix, k in IMAGE_KINDS.items() if base.startswith(prefix)),
                        "app" if build else "third_party",
                    )
                    fact = collector.add(
                        "compose_service",
                        svc,
                        item.path,
                        _line_of(item.content, f"{svc}:"),
                        root or "repo",
                    )
                    candidate = services.setdefault(svc, ServiceCandidate(svc, kind, root))
                    candidate.facts.append(fact.fact_id)
                    candidate.image = image or candidate.image
                    candidate.root = candidate.root or root
                    for port in spec.get("ports") or []:
                        candidate.ports.add(str(port).split(":")[-1])
                    depends = spec.get("depends_on") or []
                    candidate.depends_on.update(str(dep) for dep in depends)
                    if kind == "datastore":
                        candidate.datastores.add(
                            next((v for k, v in DATASTORES.items() if base.startswith(k)), base)
                        )
                    if kind == "queue":
                        candidate.queues.add(
                            next((v for k, v in QUEUES.items() if base.startswith(k)), base)
                        )
            kind_name = str(doc.get("kind", ""))
            if kind_name in {"Deployment", "StatefulSet", "DaemonSet", "CronJob"}:
                meta = doc.get("metadata") or {}
                svc = str(meta.get("name") or "")
                if not svc:
                    continue
                fact = collector.add(
                    "k8s_workload",
                    f"{kind_name}/{svc}",
                    item.path,
                    _line_of(item.content, svc),
                    ".",
                )
                candidate = services.setdefault(svc, ServiceCandidate(svc, "app", "."))
                candidate.facts.append(fact.fact_id)
                text = json.dumps(doc)
                for probe in ("livenessProbe", "readinessProbe"):
                    if probe in text:
                        candidate.signals.add("health")

    # 2. Services implied by manifests (one per directory with a manifest).
    manifest_roots: dict[str, str] = {}
    for item in files:
        name = PurePosixPath(item.path).name
        language = LANGUAGE_BY_MANIFEST.get(name) or (
            "python" if name.startswith("requirements") and name.endswith(".txt") else None
        )
        if language:
            root = str(PurePosixPath(item.path).parent)
            manifest_roots.setdefault(root, language)
    by_root: dict[str, ServiceCandidate] = {}
    for existing in sorted(services.values(), key=lambda c: c.name):
        if existing.kind == "app" and existing.root is not None:
            by_root.setdefault(existing.root, existing)
    for root, language in manifest_roots.items():
        found = by_root.get(root)
        if found is None:
            svc = snapshot.name.split("/")[-1] if root == "." else PurePosixPath(root).name
            found = services.setdefault(svc, ServiceCandidate(svc, "app", root))
            by_root[root] = found
        candidate = found
        candidate.language = candidate.language or language
        fact = collector.add("language", language, f"{root}/" if root != "." else "./", 1, root)
        candidate.facts.append(fact.fact_id)

    roots = list(by_root) or ["."]

    def owner(path: str) -> ServiceCandidate | None:
        root = _service_root(path, roots)
        return by_root.get(root) or (by_root.get(".") if "." in by_root else None)

    # 3. Dependencies, routes, env references, health and observability signals.
    repo_signals: dict[str, list[str]] = defaultdict(list)
    for item in files:
        path = item.path
        service = owner(path)
        scope = (service.root or "repo") if service else "repo"
        for dep, dep_line in _dependency_names(item):
            classified = _classify(dep)
            if not classified:
                continue
            kind, value = classified
            fact = collector.add(kind, value, path, dep_line, scope)
            if service is None:
                continue
            service.facts.append(fact.fact_id)
            if kind == "framework":
                service.frameworks.add(value)
            elif kind == "datastore":
                service.datastores.add(value)
            elif kind == "queue":
                service.queues.add(value)
            else:
                service.signals.add(value)
        suffix = PurePosixPath(path).suffix
        if suffix in {".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".go", ".java", ".kt", ".rb"}:
            for number, line in enumerate(item.content.splitlines(), start=1):
                for pattern in ROUTE_PATTERNS:
                    for match in pattern.finditer(line):
                        route = "/" + match.group(1).lstrip("/")
                        fact = collector.add("route", route, path, number, scope)
                        if service:
                            service.routes.append(fact.fact_id)
                            service.facts.append(fact.fact_id)
                            if HEALTH.search(route):
                                service.signals.add("health")
                for match in ENV_PATTERN.finditer(line):
                    if service:
                        service.env.add(match.group(1))
        if (
            path.startswith(".github/workflows/")
            or PurePosixPath(path).name
            in {".gitlab-ci.yml", "Jenkinsfile", "azure-pipelines.yml", "bitbucket-pipelines.yml"}
            or path.startswith(".circleci/")
        ):
            repo_signals["ci"].append(collector.add("ci_pipeline", path, path, 1, "repo").fact_id)
        if suffix == ".tf":
            for number, line in enumerate(item.content.splitlines(), start=1):
                iac = re.match(r'\s*(resource|provider|module)\s+"([^"]+)"', line)
                if iac:
                    fact = collector.add(f"iac_{iac.group(1)}", iac.group(2), path, number, "repo")
                    repo_signals["iac"].append(fact.fact_id)
        if suffix in {".yml", ".yaml"} and re.search(r"^\s*-?\s*alert:\s*\S", item.content, re.M):
            repo_signals["alerts"].append(
                collector.add(
                    "alert_rules", path, path, _line_of(item.content, "alert:"), "repo"
                ).fact_id
            )
        if suffix == ".json" and '"panels"' in item.content and '"title"' in item.content:
            repo_signals["dashboards"].append(
                collector.add("dashboard", path, path, 1, "repo").fact_id
            )
        if suffix in {".yml", ".yaml"} and "hosts:" in item.content and "tasks:" in item.content:
            repo_signals["ansible"].append(
                collector.add("ansible_playbook", path, path, 1, "repo").fact_id
            )

    for candidate in services.values():
        candidate.depends_on = {d for d in candidate.depends_on if d in services}
        # Services built from the same code (api, worker, jobs) share what the code declares.
        source = by_root.get(candidate.root) if candidate.root is not None else None
        if source is not None and source is not candidate and candidate.kind == "app":
            candidate.language = candidate.language or source.language
            candidate.frameworks |= source.frameworks
            candidate.datastores |= source.datastores
            candidate.queues |= source.queues
            candidate.signals |= source.signals - {"health"}

    journeys = _journeys(collector.facts, services)
    gaps = _gaps(services, repo_signals, journeys)
    return DiscoveryReport(snapshot.name, collector.facts, services, journeys, gaps, len(files))


def _journeys(facts: list[Fact], services: dict[str, ServiceCandidate]) -> list[dict[str, Any]]:
    by_id = {fact.fact_id: fact for fact in facts}
    journeys = []
    for title, words in JOURNEY_RULES:
        matched: list[str] = []
        owners: set[str] = set()
        for service in services.values():
            for fact_id in service.routes:
                route = by_id[fact_id].value.lower()
                tokens = set(re.split(r"[^a-z0-9]+", route))
                if tokens & set(words) or any(f"{w}s" in tokens for w in words):
                    matched.append(fact_id)
                    owners.add(service.name)
        if matched:
            unique: dict[str, str] = {}
            for fact_id in matched:
                unique.setdefault(by_id[fact_id].value, fact_id)
            matched = list(unique.values())
            journeys.append(
                {
                    "name": title,
                    "status": "candidate",
                    "basis": "rotas com termos da jornada; confirme com o time",
                    "services": sorted(owners),
                    "routes": [by_id[f].value for f in matched[:30]],
                    "facts": matched[:30],
                }
            )
    return journeys


def _gaps(
    services: dict[str, ServiceCandidate],
    repo: dict[str, list[str]],
    journeys: list[dict[str, Any]],
) -> list[str]:
    gaps = []
    apps = [s for s in services.values() if s.kind == "app" and s.root is not None]
    if not apps:
        gaps.append("nenhum servico de aplicacao identificado; confira o snapshot")
    by_code: dict[str, list[ServiceCandidate]] = defaultdict(list)
    for service in apps:
        by_code[service.root or "."].append(service)
    for _, group in sorted(by_code.items()):
        names = ", ".join(sorted(s.name for s in group))
        signals = set().union(*(s.signals for s in group))
        for signal, message in (
            ("metrics", "sem biblioteca de metricas"),
            ("tracing", "sem tracing (OpenTelemetry ou APM)"),
            ("logs", "sem log estruturado identificado"),
        ):
            if signal not in signals:
                gaps.append(f"{names}: {message}")
        for service in sorted(group, key=lambda s: s.name):
            if service.routes and "health" not in service.signals:
                gaps.append(f"{service.name}: sem rota ou probe de health")
    for key, message in (
        ("ci", "nenhum pipeline de CI encontrado"),
        ("alerts", "nenhuma regra de alerta versionada"),
        ("dashboards", "nenhum dashboard versionado"),
        ("iac", "nenhuma infraestrutura como codigo encontrada"),
    ):
        if not repo.get(key):
            gaps.append(message)
    if not journeys:
        gaps.append("nenhuma jornada critica inferida das rotas; mapear com o time")
    return gaps
