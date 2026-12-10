# ADR-0008: Logs por template e MCP somente leitura

- Status: aceito
- Data: 2026-12-10

## Contexto

Logs ajudam a explicar sintomas de metricas, mas sao texto nao confiavel, volumoso e possivelmente
sensivel. MCP permite reaproveitar servidores de terceiros (por exemplo Grafana), mas um servidor
pode expor ferramentas de escrita, mudar descricoes depois de aprovado ou devolver conteudo hostil.

## Decisao

- O contrato de conector ganha `query_logs(target, LogQuery)`; `LogQuery` tem apenas janela,
  `template` (chave do catalogo) e `limit`. A ferramenta `query_logs@v1` do Tool Broker segue o
  mesmo schema fechado. O modelo nunca escreve LogQL, filtro, label ou URL.
- O conector Loki monta o seletor a partir do `external_id` registrado (escapado e validado) e de
  um label fixo por conexao; cada template comeca obrigatoriamente pelo seletor do alvo. Funciona
  direto no Loki ou pelo proxy de datasource do Grafana, com `X-Scope-OrgID` fixo por tenant.
- Linhas de log sao limpas de caracteres de controle, limitadas e resumidas na evidencia por
  contagem, niveis e padroes normalizados; o resumo passa pela redacao. Ausencia de linhas e
  `NO_DATA` e nao prova saude.
- MCP: apenas servidores registrados pelo operador para o tenant. Uma ferramenta so e habilitada se
  estiver na allowlist do operador, declarar `readOnlyHint: true`, nao for destrutiva, tiver schema
  plano de tipos primitivos e, quando fixada, mantiver o hash de definicao aprovado. Argumentos sao
  validados antes da chamada, ha quota por investigacao, saida apenas texto, limpa, redigida,
  truncada e marcada como nao confiavel. Auditoria guarda fingerprint, nunca argumentos ou saida.

## Consequencias

- Anotacoes MCP sao declaracoes do servidor, nao garantia: por isso allowlist do operador e hash
  fixado sao obrigatorios em producao; o token do servidor MCP deve ser somente leitura.
- Transporte MCP real (stdio/HTTP) e exposicao das ferramentas MCP ao investigador ficam para depois;
  o gate e testado com transporte falso. Nenhum servidor e aceito por pedido de usuario ou modelo.
