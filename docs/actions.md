# Action Controller (T28)

A Luma propoe e registra acoes; pessoas aprovam; **so o executor simulado existe**. Nada toca um
host, cluster ou API real. Veja o ADR-0014.

## Fluxo

1. `GET /v1/actions/catalog`: acoes possiveis, risco, como desfazer e o schema dos parametros.
2. `POST /v1/actions` (responder): `resource_id`, `action`, `params`, `reason` e, se houver,
   `investigation_id`. Volta o plano com `plan_hash` e o dry-run.
3. `POST /v1/actions/{id}/approve` com `{"plan_hash": "..."}` por **outra pessoa** (responder).
4. `POST /v1/actions/{id}/execute` com o mesmo `plan_hash`, em ate 15 minutos.
5. `GET /v1/actions/{id}` mostra estado, resultado e a trilha de eventos.

Tambem: `/reject` (com nota) e `/cancel` para planos abertos.

## Bloqueios

| Situacao | Resposta |
| --- | --- |
| Acao fora do catalogo | 404 |
| Parametro invalido (ex.: `nginx; reboot`, `/etc`) | 422 |
| Quem propos tenta aprovar | 403 |
| Hash diferente do plano | 409 |
| Proposta com mais de 30 min ou aprovacao com mais de 15 min | 409 e estado `expired` |
| Cliente em modo shadow | 409 e evento `blocked` |
| Outra acao executando no mesmo recurso | 409 |
| Recurso de outro cliente | 404 |

## Laboratorio

No `deploy/lab/luma.json` o cliente do laboratorio tem `shadow: false`, para o fluxo inteiro
rodar com o executor simulado. No piloto o exemplo continua com `shadow: true`.
