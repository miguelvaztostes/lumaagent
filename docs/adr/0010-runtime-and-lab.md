# ADR-0010: Runtime por configuracao e laboratorio isolado

- Status: aceito
- Data: 2026-12-10

## Contexto

Até a T16 os componentes eram montados nos testes. Para rodar com dados reais é preciso um
processo de worker contínuo, a montagem de conectores, política e modelo por cliente, e um jeito
reprodutível de subir um Zabbix de teste sem expor credenciais.

## Decisão

- `luma.runtime` monta o Investigator a partir de um `luma.json` sem segredos. Conexões usam
  apenas referências `env:`; token ausente ou política com ferramenta desconhecida param o
  processo (falha fechada). A política vem do arquivo do operador, nunca do modelo nem do evento.
- `python -m luma.workers` drena a fila por tenant com lease; erros de uma passada são registrados
  só pelo tipo e o job volta a ser tentado.
- `luma.runtime.bootstrap` cria tenant, recursos e integrações de forma idempotente e grava apenas
  o SHA-256 do token do workspace.
- `deploy/lab` sobe Luma e Zabbix 7 com portas só em `127.0.0.1`. O setup do Zabbix troca a senha
  padrão, cria um usuário somente leitura e um webhook assinado com HMAC; segredos vão para
  `state/zabbix.env` com modo 600 e nunca para logs.
- O papel de aplicação do banco é criado sem `SUPERUSER` e sem `BYPASSRLS`.

## Consequências

- O laboratório é para VM descartável. Piloto real exige TLS entre Luma e Zabbix (T19).
- Rotação de segredos do laboratório é manual (documentada no runbook).
