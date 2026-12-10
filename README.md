# Luma

Luma e um agente de IA para engenharia de confiabilidade, investigacao de incidentes e operacoes
seguras. O produto nasce **read-only por padrao**, orientado a evidencias e com autorizacao
deterministica no servidor.

Este repositorio contem a nova implementacao. O projeto `luma-o11y` e usado somente como
referencia de identidade visual e experiencia anterior.

## Estado atual

Fundacao/T01 a Workspace/T16 (dominio, persistencia, ingestao, Tool Broker, conectores,
evidencias, modelos, investigador, revisor, runbooks, gateway, topologia, logs, MCP, workspace):

- API FastAPI com endpoints de saude e prontidao.
- Monolito modular com fronteiras explicitas.
- Estrutura reservada para conectores, evidencias, politicas, conhecimento e avaliacao.
- CI com lint, tipos e testes.
- Contratos estritos de Tenant, Resource, Event, Investigation, Evidence e Hypothesis.
- Isolamento cross-tenant verificavel antes da persistencia.
- PostgreSQL com Alembic, RLS forcado, repositores, fila duravel e checkpoints.
- Webhook `POST /v1/ingest/{integration_id}` assinado por HMAC, com nonce, dedup e criacao
  atomica de evento, investigacao e job ([detalhes](docs/ingestion/webhooks.md)).
- Connector Protocol com capacidades tipadas, Tool Broker deny-by-default, `PolicyDecision`
  versionada, auditoria sanitizada e conector mock ([detalhes](docs/tools/broker.md)).
- Conector Zabbix 7.x/8.x read-only por tenant, com allowlist de metodos e token Bearer
  ([detalhes](docs/connectors/zabbix.md)).
- Conector Prometheus 2.x/3.x read-only com PromQL apenas de templates do servidor, no mesmo
  contrato do Zabbix ([detalhes](docs/connectors/prometheus.md)).
- Evidence Engine com fingerprint, hash, baseline, frescor, qualidade e redacao; ausencia de dado
  nunca vira zero ([detalhes](docs/evidence/engine.md)).
- Camada de modelo com OpenAI (padrao) e Anthropic Claude (alternativa) atras de `ModelClient`,
  saida estruturada validada, guard de redacao/orcamento/timeout e fake no CI
  ([detalhes](docs/models/adapters.md)).
- Investigador limitado e retomavel: maquina de estados, ate 3 hipoteses, consultas
  discriminantes, cancelamento e confianca calculada pelo backend
  ([detalhes](docs/investigation/investigator.md)).
- Revisor deterministico: bloqueia evidencia inexistente ou fora do escopo, horarios impossiveis,
  numeros sem evidencia e confianca inflada ([detalhes](docs/review/reviewer.md)).
- Runbooks versionados com ACL, publicacao revisada por outra pessoa, busca filtrada antes do
  ranking e documentos hostis tratados como dado ([detalhes](docs/knowledge/runbooks.md)).
- Gateway de diagnostico: checks aprovados sobre `/proc`, mTLS TLS 1.3, requisicoes assinadas com
  nonce e validade curta; replay, alvo indevido e shell livre negados
  ([detalhes](docs/gateway/protocol.md)).
- Catalogo de servicos, dependencias com origem e validade, grafo limitado ao tenant e eventos de
  mudanca idempotentes ([detalhes](docs/topology/catalog.md)).
- Logs do Loki (direto ou via Grafana) por templates fixos, resumidos e redigidos na evidencia
  ([detalhes](docs/connectors/loki.md)).
- Gate MCP somente leitura: servidores do operador, allowlist, anotacoes, hash fixado, quota e saida
  nao confiavel ([detalhes](docs/mcp/readonly.md)).
- Workspace: API e UI minima com timeline, evidencias, estado, cancelamento e feedback por papel
  (`viewer`/`responder`), isolada por tenant; worker da fila com lease e retomada
  ([detalhes](docs/workspace/api.md)).
- CI sem LLM real, credenciais, conectores externos ou acesso a producao.

## Principios

1. Evidencia antes de diagnostico.
2. O modelo interpreta; o backend autentica, autoriza, calcula e limita.
3. Consultas tipadas e direcionadas, nunca acesso generico a shell, SQL ou APIs.
4. Resultado inconclusivo e um resultado valido.
5. Investigacao e atuacao sao planos separados.
6. Escrita futura exige plano imutavel, aprovacao independente e verificacao.
7. Traces, auditoria e evals fazem parte do produto, nao sao complementos.

## Arquitetura

```text
API / eventos
    |
Event Gateway -> Orchestrator -> Investigator -> Reviewer -> Relatorio
                      |              |
                 Policy Engine   Model Adapter
                      |              |
                  Tool Broker -> Connectors / Diagnostic Gateway
                      |
            Evidence / Knowledge / Topology / Audit

Action Controller (futuro, isolado do fluxo de investigacao)
```

A descricao completa esta em
[`docs/architecture/agent-architecture.md`](docs/architecture/agent-architecture.md).

## Estrutura

```text
src/luma/
  api/             HTTP e contratos de entrada/saida
  ingestion/       Event Gateway: assinatura, schemas de origem, normalizacao e dedup
  domain/          entidades e regras sem dependencias externas
  orchestration/   estados, checkpoints, budgets e cancelamento
  policies/        autorizacao e decisoes deny-by-default
  models/          adaptadores de provedores de modelo
  tools/           broker e contratos fechados de ferramentas
  connectors/      adaptadores Zabbix, Prometheus e futuras fontes
  evidence/        proveniencia, qualidade, redacao e validacao
  knowledge/       runbooks, memoria validada e topologia
  audit/           eventos de auditoria append-only
  workers/         execucao assincrona e retomada idempotente
gateway/           plano distribuido de diagnostico restrito
evals/             fixtures, ground truth e regressao do agente
tests/             unitarios, arquitetura, contrato, integracao e seguranca
```

## Laboratorio com dados reais

Para testar ponta a ponta com um Zabbix 7 de verdade numa VM de teste, siga
[docs/lab/runbook.md](docs/lab/runbook.md) (`deploy/lab/up.sh`).

## Desenvolvimento local

Requer Python 3.12 ou superior.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
docker compose -f deploy/compose.test.yml up -d
$env:LUMA_TEST_MIGRATION_DATABASE_URL='postgresql+psycopg://postgres:postgres@localhost:55432/luma_test'
$env:LUMA_TEST_DATABASE_URL='postgresql+psycopg://luma_test_app:luma_test_only@localhost:55432/luma_test'
.\.venv\Scripts\python scripts/prepare_test_database.py
.\.venv\Scripts\python -m ruff check .
.\.venv\Scripts\python -m mypy src tests scripts
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m uvicorn luma.main:app --reload
```

Depois, acesse `http://127.0.0.1:8000/health`, `/ready` ou `/docs`.

## Referencias de engenharia

- [OpenAI - Building agents](https://developers.openai.com/tracks/building-agents)
- [OpenAI - Guardrails and human review](https://developers.openai.com/api/docs/guides/agents/guardrails-approvals)
- [Datadog - How we built an AI SRE agent](https://www.datadoghq.com/blog/building-bits-ai-sre/)
- [PagerDuty - Deep Incident Investigation](https://www.pagerduty.com/eng/inside-pagerdutys-sre-agent-how-we-built-deep-incident-investigation/)
- [AWS Ops Agent](https://docs.aws.amazon.com/devopsagent/latest/userguide/)
- [Google SRE - AI in SRE](https://sre.google/resources/practices-and-processes/ai-engineering-reliable-operations/)
- [OWASP Top 10 for Agentic Applications 2026](https://genai.owasp.org/top-10-for-agentic-applications-2026/)

