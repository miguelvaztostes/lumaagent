# Seguranca da Luma

Luma opera em um dominio de alto impacto. O MVP e somente leitura e deve continuar independente
dos fluxos tradicionais de monitoramento, chamados e plantao.

## Invariantes

- Deny-by-default e menor privilegio.
- Isolamento de tenant em identidade, armazenamento, cache, fila, auditoria e conectores.
- Nenhum segredo em prompts, traces, logs, tickets ou repositorio.
- Egress limitado a endpoints cadastrados; redirecionamentos e destinos privados inesperados sao
  rejeitados.
- Tool Broker valida identidade, capacidade, argumentos, recurso, janela, quota e politica antes de
  qualquer chamada.
- Conteudo recuperado nao altera politica, objetivo ou privilegios do agente.
- Falha do agente nunca bloqueia monitoramento, escalonamento ou resposta humana.

## Ameacas obrigatorias nos testes

- Prompt injection direta e indireta.
- Tool misuse, argumentos fora do schema e escalada de privilegio.
- IDOR e vazamento cross-tenant.
- SSRF, redirecionamento e exfiltracao.
- Envenenamento de memoria e runbook.
- Replay, duplicidade e corrida.
- Cascata de chamadas, consumo excessivo e falha de provedor.
- Falso diagnostico, evidencia inexistente e dado desatualizado.

## Escopo atual

Nao existe integracao real, acao de escrita ou acesso a ambiente externo nesta fundacao. Nao envie
vulnerabilidades contendo dados reais em issues publicas; reporte de forma privada ao mantenedor.

