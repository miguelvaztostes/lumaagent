# ADR 0020 - Camada contra vazamento

Status: aceito (T37)

## Contexto

Com Zabbix, Prometheus, Loki, PostgreSQL e servidores ligados, a Luma lê muito texto que ela não
controla: nomes de alerta, mensagens de log, atributos, detalhes de erro. Qualquer um pode trazer
um token, uma senha, um CPF. Esse texto vai para evidência, para o modelo, para logs e para a API.

## Decisão

- **Ponto único de saída dos conectores**: o `ToolBroker` passa todo resultado por
  `sanitize_result` antes de devolver. Atributos (chave e valor), títulos de alerta, mensagens de
  log, `source_ref` e `detail` são mascarados, mesmo que o conector tenha esquecido.
- **Padrões**: chaves privadas (inteiras ou truncadas), Bearer/Basic, atribuições de credencial,
  AWS (AKIA/ASIA), GitHub, GitLab, Slack, chaves de LLM (`sk-`), Google (`AIza`), Azure
  (`AccountKey`, `sig`), JWT, URL com usuário e senha, e-mail, **CPF, CNPJ** e cartões que passam
  no Luhn.
- **Valores conhecidos**: na subida, API e worker registram os valores exatos das variáveis
  `LUMA_CONNECTOR_SECRET_*`, `LUMA_INGEST_SECRET_*`, tokens do workspace, revisor e métricas e
  chaves do modelo (12+ caracteres). Se uma fonte ecoar uma credencial da própria Luma, ela some.
- As camadas que já existiam continuam: redação antes do modelo (`GuardedModelClient`), no resumo
  de evidência, nos logs JSON e nas respostas do workspace. A resposta do "Pergunte à Luma" agora
  também passa pela redação.
- Falso positivo é aceitável; vazamento não.

## Consequências

Um valor mascarado pode esconder um dado útil (por exemplo um e-mail num título de alerta). O
operador vê o dado na fonte original; a Luma não precisa dele para investigar.
