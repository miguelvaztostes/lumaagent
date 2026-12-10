# Camada de modelo - T09

O investigador fala com modelos somente por `ModelClient`: requisicao tipada (`ModelRequest`) e
saida validada por um schema pydantic. Nada fora do schema e usado.

## Provedores

| `LUMA_MODEL_PROVIDER` | Uso | Modelo |
|---|---|---|
| `fake` (padrao) | CI e desenvolvimento offline | roteiro deterministico |
| `openai` | provedor real padrao | `LUMA_MODEL_NAME` obrigatorio (falha fechada sem ele) |
| `anthropic` | alternativa | `LUMA_MODEL_NAME` ou `claude-opus-5-5` |

- OpenAI: Responses API, `text.format` `json_schema` com `strict: true`, `store: false`.
- Anthropic: `output_config.format` `json_schema`, `output_config.effort` (`LUMA_MODEL_EFFORT`,
  padrao `high`), pensamento adaptativo (padrao do modelo; nao e persistido nem exposto) e
  fallback de recusa no servidor (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`).
  Recusa que sobrevive ao fallback vira `ModelRefused`; a investigacao pode terminar INCONCLUSIVE.
- `temperature` nao e enviada aos provedores reais (modelos atuais rejeitam ou ignoram).
- SDKs ficam no extra `llm` (`pip install -e ".[llm]"`) e sao importados so quando escolhidos.

## Credenciais

Luma nao le chaves: os SDKs oficiais resolvem `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` (ou
`ant auth login` para Anthropic) do ambiente. Nenhuma chave passa por codigo, logs ou traces.
O CI usa apenas o `FakeModelClient`.

## Seguranca

- Instrucoes fixas abrem o prompt de sistema; dados operacionais vao em `UNTRUSTED_DATA {json}`,
  entao um log nao consegue fechar o envelope nem se passar por instrucao.
- Ferramentas aparecem como catalogo de dados; o modelo apenas propoe, o Tool Broker executa.
- `GuardedModelClient`: redacao antes do envio, orcamento de tokens por investigacao, retry
  limitado so para falhas transitorias, timeout, e trace com hashes e contadores (sem conteudo).
- Erros dos SDKs sao mapeados para `ModelTimeout`, `ModelUnavailable` (408/409/429/5xx/529) ou
  `ModelError`, sem carregar corpo da resposta. Retries dos SDKs ficam desligados; o guard decide.

## Lacunas

- Nenhuma chamada real foi feita no CI; validar com chave em ambiente autorizado.
- Orcamento de tokens em memoria (persistir na T10).
- O timeout do guard nao interrompe a thread do SDK; o timeout do proprio SDK limita a chamada.
