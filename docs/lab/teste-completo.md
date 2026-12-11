# Teste completo no laboratorio (T17 a T28)

Roteiro unico para testar tudo de uma vez numa VM **nova e so de teste**. Siga primeiro o
[runbook do laboratorio](runbook.md) ate o `sudo ./up.sh` terminar. Nada aqui toca producao: o
Zabbix e o do laboratorio e as acoes usam o executor simulado.

Na sua maquina, com o tunel SSH aberto (`ssh -N -L 8000:127.0.0.1:8000 -L 8080:127.0.0.1:8080 ...`):

```bash
export API=http://localhost:8000
export T=...   # LUMA_WORKSPACE_TOKEN do .env da VM (admin@lab)
export R=...   # LUMA_REVIEWER_TOKEN do .env da VM (revisor@lab)
h() { echo "Authorization: Bearer $1"; }
```

Precisa de `curl` e `jq`. Todos os comandos devolvem JSON.

## 1. Diagnostico com Zabbix real

```bash
sudo ./stress.sh 5                      # na VM, dentro de deploy/lab
curl -s -H "$(h $T)" $API/v1/investigations | jq '.[0]'
```

Abra <http://localhost:8000/workspace>. Espere a investigacao terminar e veja evidencias, hipoteses
e linha do tempo. De o feedback (o postmortem usa isso):

```bash
INV=$(curl -s -H "$(h $T)" $API/v1/investigations | jq -r '.[0].investigation_id')
curl -s -H "$(h $T)" -H 'content-type: application/json' $API/v1/investigations/$INV/feedback \
  -d '{"verdict":"confirmed","outcome":"resolved","actual_cause":"carga de CPU do stress","action_taken":"parei o stress"}' | jq
```

## 2. Discovery do repositorio

Use qualquer repositorio seu (o da propria Luma serve). Gere o snapshot na VM:

```bash
docker compose run --rm --no-deps -v /caminho/do/repo:/repo:ro luma-api \
  python -m luma.discovery.snapshot /repo > snapshot.json
S=$(curl -s -H "$(h $T)" -H 'content-type: application/json' $API/v1/sessions \
  -d '{"mode":"discovery","title":"Mapa"}' | jq -r .session_id)
curl -s -H "$(h $T)" -H 'content-type: application/json' $API/v1/sessions/$S/discovery \
  -d @snapshot.json > discovery.json
MAP=$(jq -r .service_map.artifact_id discovery.json)
JOURNEYS=$(jq -r .journey_map.artifact_id discovery.json)
```

Revise e aprove com a **outra pessoa** (quatro olhos):

```bash
for A in $MAP $JOURNEYS; do
  curl -s -H "$(h $R)" -H 'content-type: application/json' \
    $API/v1/artifacts/$A/versions/1/review -d '{"approve":true}' | jq .status
done
```

Baixe qualquer artefato: `curl -s -H "$(h $T)" $API/v1/artifacts/$MAP/download`.

## 3. Modos que geram artefatos

Cada modo abre uma sessao e devolve rascunhos para revisar e baixar:

```bash
session() { curl -s -H "$(h $T)" -H 'content-type: application/json' $API/v1/sessions \
  -d "{\"mode\":\"$1\",\"title\":\"$1\"}" | jq -r .session_id; }
post() { curl -s -H "$(h $T)" -H 'content-type: application/json' "$API$1" -d "$2" | jq '[.[] | {name, kind, artifact_id}]'; }

post /v1/sessions/$(session observability)/observability "{\"service_map_artifact_id\":\"$MAP\"}"
SLO_S=$(session slo)
post /v1/sessions/$SLO_S/slo "{\"journey_map_artifact_id\":\"$JOURNEYS\"}"
post /v1/sessions/$(session business_observability)/business "{\"journey_map_artifact_id\":\"$JOURNEYS\"}"
post /v1/sessions/$(session postmortem)/postmortem "{\"investigation_id\":\"$INV\"}"
AUTO=$(session automation)
post /v1/sessions/$AUTO/automation/toil '{"days":30}'
post /v1/sessions/$AUTO/automation/procedure '{"title":"Reiniciar nginx travado","trigger":"nginx sem resposta",
  "steps":[{"kind":"restart_service","service":"nginx"},{"kind":"check_http","port":80}]}'
CICD=$(session cicd)
post /v1/sessions/$CICD/cicd/review @snapshot.json
post /v1/sessions/$CICD/cicd/pipeline "{\"service_map_artifact_id\":\"$MAP\"}"
IAC=$(session iac)
post /v1/sessions/$IAC/iac/review @snapshot.json
post /v1/sessions/$IAC/iac/baseline '{"cloud":"azure"}'
```

Para ligar os KPIs de negocio aos SLOs, aprove o `slo/slos.yaml` com o revisor e rode o modo de
negocio de novo com `"slo_spec_artifact_id"`.

O backtest de SLO aceita amostras exportadas do Prometheus:
`POST /v1/slo/backtest` com `{"target":0.995,"samples":[{"at":"...","good":990,"total":1000}]}`.

## 4. Acoes com aprovacao (executor simulado)

```bash
RES=5b0c7a1e-0000-4000-8000-00000000b001   # luma-lab-host
P=$(curl -s -H "$(h $T)" -H 'content-type: application/json' $API/v1/actions -d "{
  \"resource_id\":\"$RES\",\"action\":\"restart_service\",\"params\":{\"service\":\"nginx\"},
  \"reason\":\"teste do fluxo de aprovacao\"}")
ID=$(echo $P | jq -r .plan_id); HASH=$(echo $P | jq -r .plan_hash)
echo $P | jq .dry_run
# quem propos nao pode aprovar (403); o revisor aprova
curl -s -o /dev/null -w '%{http_code}\n' -H "$(h $T)" -H 'content-type: application/json' \
  $API/v1/actions/$ID/approve -d "{\"plan_hash\":\"$HASH\"}"
curl -s -H "$(h $R)" -H 'content-type: application/json' $API/v1/actions/$ID/approve \
  -d "{\"plan_hash\":\"$HASH\"}" | jq .state
curl -s -H "$(h $T)" -H 'content-type: application/json' $API/v1/actions/$ID/execute \
  -d "{\"plan_hash\":\"$HASH\"}" | jq '{state, result, events: [.events[].kind]}'
```

O laboratorio roda com `shadow: false` para este teste. Com `shadow: true` no `luma.json`, a
execucao volta 409 e fica registrada como `blocked`.

## O que conferir

- [ ] Investigacao do stress termina com evidencia do Zabbix e hipotese revisada (ou INCONCLUSIVE).
- [ ] Nenhum log (`docker compose logs luma-api luma-worker`) mostra token, senha ou chave.
- [ ] Revisao a quatro olhos: o autor nao consegue aprovar o proprio artefato nem a propria acao.
- [ ] Todos os modos geram rascunhos que fazem sentido para o repositorio usado.
- [ ] O postmortem nao mostra nomes de pessoas e so traz causa quando o feedback confirmou.
- [ ] A acao simulada passa por proposto, aprovado, executando e sucesso.

Anote o que estranhar e me mande; cada item vira ajuste numa tarefa.
