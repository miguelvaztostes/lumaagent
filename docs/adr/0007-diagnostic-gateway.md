# ADR-0007: Gateway de diagnostico com checks aprovados

- Status: aceito
- Data: 2026-12-10

## Decisao

- O gateway roda no host do cliente e responde apenas a checks do proprio registro
  (`load_average`, `memory_info`, `uptime`, `top_processes`), versionados, com parametros fechados.
  Nao existe shell, comando, caminho, URL ou host escolhido pelo chamador.
- Checks leem arquivos fixos de `/proc`; nunca iniciam processos nem leem `cmdline`/`environ`
  (podem conter segredos). Leitura nao segue links para fora da raiz.
- Transporte mTLS (TLS 1.3, CA privada, certificado obrigatorio dos dois lados) e, por cima, cada
  requisicao assinada com HMAC-SHA256 por chave do gateway, validade maxima de 60 s, tolerancia de
  relogio e nonce de uso unico. Ordem de verificacao: tamanho e assinatura, schema, gateway, alvo,
  validade, nonce, taxa, check, versao, parametros, execucao com timeout, limite de saida, resposta
  assinada.
- Gateways, alvos, endpoint, chave (`env:LUMA_GATEWAY_SECRET_*`) e checks permitidos vem de
  registro server-side por tenant. O cliente confere assinatura e correspondencia
  (request_id, gateway, alvo, check) da resposta.

## Consequencias

- Nenhum teste toca host real: fixture Linux em `tests/fixtures/linux_host` e handshake mTLS apenas
  em loopback com CA descartavel.
- Integracao com o Tool Broker (ferramenta `run_check`) e provisionamento de certificados ficam
  para depois; nonce store e em memoria por processo do agente.
