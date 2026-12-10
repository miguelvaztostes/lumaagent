# ADR-0002: Autoridade exclusiva no servidor

- Status: aceito
- Data: 2026-12-10

## Decisao

O modelo nunca determina tenant, principal, escopo, capacidade ou permissao. O Tool Broker resolve
esses valores a partir da identidade autenticada, aplica politica deny-by-default e valida argumentos
contra schemas fechados.

## Consequencias

- Prompt injection nao pode conceder privilegios.
- Toda ferramenta precisa de contrato, politica e testes negativos.
- Uma resposta do modelo pode propor; apenas o backend pode autorizar.

