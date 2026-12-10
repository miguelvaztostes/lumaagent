# Runbook de operacao do piloto (T19)

O piloto roda a Luma ao lado do monitoramento de um cliente, **em modo shadow**: ela recebe
alertas, investiga em modo somente leitura e mostra o resultado no workspace, mas nao escreve
em nenhum sistema externo (tickets, chat, remediacao).

## Pre-requisitos

- VM dedicada com Docker e `docker compose` 2.24 ou mais novo.
- Saida de rede liberada so para: o Zabbix/Prometheus/Loki do cliente e a API do provedor de
  modelo. Bloqueie o resto por firewall (o guard de egress nao cobre rebinding de DNS).
- Um proxy reverso com TLS na frente da API (Caddy, Nginx ou o balanceador do cliente). A API
  escuta so em `127.0.0.1:8000`.
- Token de API do Zabbix de um usuario **somente leitura** e segredo de webhook por integracao.

## Instalar

```bash
cd deploy/pilot
cp .env.example .env && chmod 600 .env          # preencha senhas, chaves e LUMA_IMAGE
cp luma.example.json luma.json                   # um bloco por cliente
cp bootstrap.example.json bootstrap.json         # tenant, recursos e integracoes
mkdir -p state && sudo chown 10001:10001 state && chmod 700 state
docker build -t "$(grep ^LUMA_IMAGE= .env | cut -d= -f2-)" ../..
docker compose up -d luma-api luma-worker
curl -fsS http://127.0.0.1:8000/ready
```

No Zabbix do cliente, configure o media type webhook com o script `src/luma/lab/webhook.js`, a
URL publica `https://<luma>/v1/ingest/<integration_id>` e o segredo `LUMA_INGEST_SECRET_*`.

## Flags por cliente (`luma.json`)

| Flag | Padrao | Efeito |
| --- | --- | --- |
| `investigate` | `true` | `false` pausa as investigacoes do cliente; a fila espera, nada se perde |
| `shadow` | `true` | Nenhuma escrita externa. Toda funcao de saida consulta esta flag e falha fechada |

Mudou `luma.json`? `docker compose restart luma-worker` (a API nao le este arquivo).

## Observar

- `docker compose logs -f luma-api luma-worker`: JSON por linha, segredos mascarados.
- Auditoria de ferramentas: logger `luma.audit` (uma linha por chamada, com decisao e motivo).
- Saude: `/health` (processo) e `/ready` (banco). `/ready` responde 503 quando o banco cai.

## Incidentes do proprio Luma

| Sintoma | Acao |
| --- | --- |
| Investigacoes erradas ou caras | `./pause.sh` (para o worker; ingestao continua) |
| Um cliente com problema | `investigate: false` no bloco dele e `docker compose restart luma-worker` |
| Alertas rejeitados (401) | Conferir relogio da VM (NTP) e o segredo da integracao |
| `/ready` 503 | `docker compose ps luma-db`, espaco em disco, `docker compose logs luma-db` |
| Fonte do cliente sobrecarregada | Reduzir a janela ou as ferramentas na policy do cliente; a cota por tenant ja limita chamadas |

## Upgrade e rollback

```bash
./upgrade.sh luma-agent:NOVA_TAG    # backup, migracao, recria API e worker, espera /ready
./rollback.sh                        # volta para a imagem anterior, sem rodar migracao
```

Migracoes sao aditivas. Se um rollback exigir schema antigo, restaure o backup:

```bash
docker compose stop luma-api luma-worker
docker compose exec -T luma-db pg_restore -U postgres -d luma --clean --if-exists /backups/<arquivo>.dump
docker compose up -d luma-api luma-worker
```

## Backup

`./backup.sh` antes de cada upgrade e diariamente (cron). Os arquivos ficam em `backups/`
(modo 700). Teste a restauracao uma vez por mes numa VM descartavel.

## Sair do shadow

So depois do gate G3 do plano: taxa de acerto revisada pelo time do cliente, nenhuma falha
critica de seguranca e a funcao de saida especifica implementada com aprovacao humana.
