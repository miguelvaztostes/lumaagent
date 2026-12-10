# Contratos de dominio T02

Os modelos de dominio sao independentes de fornecedor, estritos, imutaveis e recusam campos
desconhecidos. Identificadores sao UUIDs internos; IDs externos permanecem namespaced por
`provider` e `tenant_id`.

## Entidades

- `Tenant`: raiz de isolamento, versao de politica e estado.
- `Resource`: alvo operacional, ambiente, owner, criticidade e tags.
- `Event`: sinal normalizado preservando origem, horario e recurso.
- `Investigation`: maquina de estados, snapshot de politica, deadline e budget.
- `Evidence`: proveniencia, janela UTC, hashes, qualidade, redacao e sensibilidade.
- `Hypothesis`: afirmacao testavel ligada a evidencias favoraveis, contrarias e lacunas.

## Invariantes

- Todo registro operacional possui `tenant_id` obrigatorio.
- `ensure_tenant_scope()` bloqueia associacoes cross-tenant antes da persistencia.
- Timestamps precisam de timezone; armazenamento e comparacao usam UTC.
- O budget tem limites superiores mesmo se o modelo solicitar mais recursos.
- A mesma evidencia nao pode sustentar e refutar a mesma hipotese.
- Evidencias recusam intervalos invertidos.
- Investigacoes recusam deadline vencido na criacao e atualizacao anterior a criacao.
- `ConfidenceLevel` e taxonomico; nao existe percentual inventado.

Os contratos de API futuros poderao converter JSON em tipos de dominio, mas nao poderao relaxar
essas invariantes.

