# Evidence Engine - T08

Transforma um `ConnectorResult` em `Evidence` imutavel, persistida e rastreavel.

| Campo               | Origem                                                                 |
|---------------------|------------------------------------------------------------------------|
| `query_fingerprint` | SHA-256 canonico de tenant, provider, external_id, capacidade, tool, versao e argumentos |
| `result_hash`       | SHA-256 canonico do resultado (pontos, alertas, atributos, unidade)    |
| `source_ref`        | link de proveniencia do conector (redigido)                            |
| `statistics`        | pontos, amostras, lacunas, min/max/media/p95/ultimo, frescor e baseline |
| `quality`           | regra deterministica abaixo                                           |
| `redaction`         | `masked` quando algum segredo/PII foi mascarado no texto              |

## Qualidade

- `NO_DATA` ou nenhuma amostra: `unknown`.
- Resultado truncado, cobertura < 80%, ultima amostra mais velha que 10 min do fim da janela ou
  coleta antiga: `partial`.
- Caso contrario: `valid`.

`ERROR` e `UNSUPPORTED` nao sao evidencia: `build()` levanta `NotEvidence` e o investigador registra
uma lacuna.

## Ausencia nao e zero

Uma serie `[0, 0, 0]` e uma serie `[None, None, None]` geram estatisticas, hashes, qualidade e
resumos diferentes. O resumo diz explicitamente "Ausencia de dados nao equivale a zero".

## Baseline

`baseline_mean` e `baseline_delta_pct` sao calculados quando uma janela de referencia com amostras
e fornecida e a media de referencia nao e zero.

## Redacao

Mascara bearer tokens, pares `password=`/`token=`/`api_key:`, chaves AWS, tokens GitHub/Slack,
JWTs, credenciais em URL, chaves privadas e e-mails antes de persistir.
