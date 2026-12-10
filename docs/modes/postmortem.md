# Modo postmortem e comunicados (T24)

Entrada: uma investigacao **finalizada** (completed, inconclusive, escalated, cancelled ou failed).
Com a investigacao ainda rodando, a API responde 422.

| Arquivo | Conteudo |
| --- | --- |
| `postmortem.md` | Resumo, impacto (a preencher), causa, hipoteses com as evidencias a favor e contra, linha do tempo em UTC, evidencias, lacunas, acoes tomadas e itens de acao |
| `status-updates.md` | Rascunhos de comunicado: "investigando" sempre; "mitigado" e "resolvido" so quando o feedback do time informa esse resultado |

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/v1/sessions/$SID/postmortem \
  -d '{"investigation_id":"..."}'
```

## Regras

- **Sem culpa**: pessoas aparecem como `responder`. So sistemas (zabbix, luma, worker...) mantem o nome.
- **Causa so com confirmacao humana**: a causa vem do feedback do time com veredito `confirmed` ou
  `partially_correct`. Sem isso o texto diz **INCONCLUSIVO** e lista as hipoteses sustentadas sem
  promove-las a causa.
- **Nada inventado**: impacto, licoes e itens de acao ficam como campos a preencher e entram nas lacunas
  do artefato. O tempo do primeiro alerta ao fim da investigacao nao e apresentado como duracao do incidente.
- **Texto nao confiavel**: titulos de alerta, resumos de evidencia e feedback sao achatados em uma linha,
  cortados e escapados, para nao injetar markdown, links ou HTML.
- **Nada e enviado**: os comunicados sao rascunhos. A Luma nunca publica em canal, e-mail ou status page,
  inclusive para clientes em modo shadow.
- Gerar de novo cria uma nova versao dos mesmos artefatos, para incluir feedback que chegou depois.
