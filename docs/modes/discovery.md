# Modo Descoberta (T21)

Mapeia servicos, dependencias, sinais de observabilidade e jornadas candidatas a partir de um
snapshot do repositorio. Tudo vira rascunho para revisao humana.

## Como usar

```bash
python -m luma.discovery.snapshot /caminho/do/repo > snapshot.json
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/v1/sessions \
  -d '{"mode":"discovery","title":"Mapa da loja"}'
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/v1/sessions/$SID/discovery \
  --data-binary @snapshot.json
```

O snapshot pula `.env`, chaves, `*.tfvars`, `*.tfstate`, pastas `secrets/`, `node_modules/`,
`.git/` e afins, e e limitado a 2.000 arquivos e 20 MiB. A Luma nunca clona nem executa codigo.

## O que sai

- `discovery/service-map.json`: servicos (codigo, banco, fila, proxy ou terceiro), linguagem,
  frameworks, portas, dependencias, bancos e filas, sinais (metricas, tracing, logs, erros,
  health), nomes de variaveis de ambiente (nunca valores) e cada fato com `arquivo:linha`.
- `discovery/journey-map.json`: jornadas candidatas. Por regra (termos nas rotas) ou, se houver
  modelo configurado, propostas do modelo que so podem citar rotas descobertas; passos sem base
  sao descartados.
- Lacunas: o que nao foi encontrado (sem metricas, sem tracing, sem CI, sem alertas...).

## Revisao e topologia

O agente assina os rascunhos como `luma:discovery`; uma pessoa aprova. So um mapa de servicos
aprovado pode ser importado para a topologia (`POST /v1/artifacts/{id}/import-services`), de
forma idempotente. A etapa "Inventario" da trilha pode entao ser marcada como pronta citando o
mapa aprovado.
