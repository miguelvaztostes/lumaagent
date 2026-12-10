# Arquitetura do agente Luma

## Objetivo da fundacao

Luma transforma eventos operacionais em investigacoes auditaveis. Ela nao e outro monitoramento e
nao substitui o responsavel pelo servico. O primeiro produto util recebe um evento, coleta contexto
deterministico, testa hipoteses com consultas direcionadas e entrega uma conclusao sustentada ou
inconclusiva.

## Planos e fronteiras

```mermaid
flowchart TB
  User[Operador / webhook] --> API[Event Gateway / API]
  API --> Orch[Orchestrator]
  Orch --> Inv[Investigator]
  Inv --> Model[Model Adapter]
  Inv --> Broker[Tool Broker]
  Broker --> Policy[Policy Engine]
  Broker --> Conn[Read-only Connectors]
  Broker --> Gateway[Diagnostic Gateway]
  Conn --> Evidence[Evidence Engine]
  Gateway --> Evidence
  Evidence --> Review[Evidence Reviewer]
  Review --> Report[Relatorio / timeline / feedback]
  Knowledge[Runbooks / topology / memory] --> Inv
  Audit[Audit / tracing / evals] -. observa .-> Orch
  Action[Action Controller - futuro]:::future
  Report -. plano aprovado no futuro .-> Action
  classDef future stroke-dasharray: 5 5
```

### Plano de controle

- Event Gateway autentica a origem e resolve tenant/recurso no servidor.
- Orchestrator controla estado, deadline, budget, retry, checkpoint e cancelamento.
- Policy Engine toma decisoes deterministicas e falha fechada.
- Auditoria registra quem fez o que, quando, com qual politica e resultado.

### Plano de investigacao

- Investigator mantem no maximo um pequeno conjunto de hipoteses ativas.
- Cada hipotese pede uma consulta discriminante de baixo custo e alto valor informativo.
- Evidence Engine normaliza tempo/unidade, calcula agregados e guarda proveniencia.
- Reviewer impede conclusoes apoiadas em evidencias inexistentes, vencidas ou fora do escopo.
- O operador recebe progresso estruturado, pode cancelar e adicionar contexto. Raciocinio privado do
  modelo nao e persistido nem exibido.

### Plano de dados

- Tool Broker e o unico caminho para ferramentas.
- Conectores implementam capacidades tipadas; falta de suporte retorna `UNSUPPORTED`.
- Diagnostic Gateway executa somente checks versionados e assinados, nunca shell livre.
- Knowledge mantem runbooks versionados, ACL, validade e fontes.
- Topologia expande contexto somente dentro do tenant e do escopo autorizado.

### Plano de atuacao

Nao faz parte do MVP. Quando existir, o Action Controller sera separado do investigador. Recebera um
`action_id` de catalogo, produzira um plano imutavel, exigira aprovacao independente e revalidara
pre-condicoes antes de executar. A recuperacao sera verificada por SLI; rollback e kill switch serao
obrigatorios.

## Ciclo de investigacao

```text
RECEIVED -> ENRICHING -> INVESTIGATING -> REVIEWING
         -> COMPLETED | INCONCLUSIVE | ESCALATED
         -> CANCELLED | FAILED
```

1. Validar evento, tempo, recurso, manutencao, duplicidade e qualidade dos sinais.
2. Formular hipoteses e alternativas, incluindo falha de monitoramento.
3. Escolher consultas direcionadas; coletar provas e contraprovas.
4. Expandir para topologia, mudancas e gateway apenas quando necessario.
5. Revisar referencias e limites; concluir, abster ou escalar.

## Decisoes derivadas das referencias

- **Datadog Bits:** investigar por hipoteses e consultas focadas; excesso de telemetria pode reduzir
  qualidade.
- **PagerDuty SRE Agent:** progresso em tempo real, cancelamento e intervencao humana sao
  requisitos de arquitetura. Multiagente e uma opcao para contextos realmente complexos, nao o
  ponto de partida.
- **AWS Ops Agent:** topologia, codigo, deployments e runbooks complementam telemetria na analise
  de impacto.
- **Google AI Operator/Actus:** enriquecimento deterministico, autorizacao progressiva e gateway de
  atuacao separado reduzem risco.
- **OpenAI Agents:** ferramentas tipadas, guardrails, tracing e evals de trajetoria sao primitivas
  essenciais; handoffs so quando houver especializacao comprovada.
- **OWASP Agentic Top 10:** goal hijack, tool misuse, abuso de identidade, supply chain, poisoning e
  cascatas devem virar testes negativos.
- **OpenTelemetry:** spans de `invoke_agent`, chamadas de modelo e `execute_tool`, com conteudo
  sensivel desabilitado por padrao.

## Criterio para multiagente

Luma inicia com um unico investigador e componentes deterministas. Um especialista separado so
sera criado se evals mostrarem melhoria repetivel em uma familia de incidentes e se seu conjunto de
ferramentas/instrucoes puder ser isolado. A decisao deve considerar latencia, tokens, coordenacao,
seguranca e observabilidade.

