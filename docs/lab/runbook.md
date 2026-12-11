# Laboratório Luma + Zabbix 7 (T17)

Sobe numa VM **nova e só de teste** a Luma completa (API, worker, Postgres) ao lado de um Zabbix 7
com um host de exemplo. Nenhuma porta fica exposta na internet: tudo é publicado em `127.0.0.1` e
acessado por túnel SSH.

Depois de subir, siga o [teste completo](teste-completo.md) para testar todos os modos.

## O que você precisa

- Uma VM Linux limpa (2 vCPU e 4 GB bastam) com Docker e o plugin `docker compose` 2.24 ou mais novo.
- Uma chave de API do provedor de modelo (OpenAI por padrão), **com limite de gasto baixo**.
- Este repositório clonado na VM.

Nenhuma credencial é enviada por chat ou commitada. Todas ficam no `deploy/lab/.env` da VM
(modo 600) e no `deploy/lab/state/` gerado pelo setup (modo 700).

## Passo a passo

```bash
git clone https://github.com/miguelvaztostes/lumaagent.git && cd lumaagent/deploy/lab
cp .env.example .env
# gere as senhas e o token
for k in ZBX_DB_PASSWORD LUMA_DB_ADMIN_PASSWORD LUMA_DB_APP_PASSWORD ZBX_ADMIN_NEW_PASSWORD LUMA_WORKSPACE_TOKEN LUMA_REVIEWER_TOKEN; do
  sed -i "s|^$k=.*|$k=$(openssl rand -hex 32)|" .env
done
nano .env   # preencha LUMA_MODEL_NAME e OPENAI_API_KEY
sudo ./up.sh
```

O `up.sh`:

1. constrói a imagem da Luma (usuário sem privilégio, sem segredo dentro da imagem);
2. sobe Zabbix 7 (server, web, agent 2) e o Postgres da Luma;
3. configura o Zabbix pela API: troca a senha padrão do Admin, cria o host `luma-lab-host`, o
   trigger de CPU com a tag `luma.metric=cpu.util`, um usuário **somente leitura** com token de API
   e o media type webhook que assina cada alerta com HMAC;
4. migra o banco com um papel de aplicação sem `BYPASSRLS`, cria o tenant do laboratório e sobe
   API e worker.

## Acessar

Da sua máquina:

```bash
ssh -N -L 8000:127.0.0.1:8000 -L 8080:127.0.0.1:8080 -L 3000:127.0.0.1:3000 usuario@IP_DA_VM
```

- Workspace da Luma: <http://localhost:8000/workspace>, entre com o `LUMA_WORKSPACE_TOKEN`.
- Grafana: <http://localhost:3000>, usuário `admin` e senha `GRAFANA_ADMIN_PASSWORD`. O painel **Luma · Agente SRE** mostra investigações, webhooks, chamadas ao modelo, ferramentas, latência e a saúde do worker.
- Zabbix: <http://localhost:8080>, usuário `Admin`, senha `ZBX_ADMIN_NEW_PASSWORD`.

## Gerar um incidente

```bash
sudo ./stress.sh 5     # 5 minutos de CPU alta no agente
```

Em cerca de 1 a 2 minutos o trigger dispara, o Zabbix chama o webhook assinado, a Luma cria a
investigação e o worker consulta o Zabbix (somente leitura) e chama o modelo. Acompanhe no
workspace. Quando a carga para, o Zabbix manda a recuperação.

Logs: `docker compose logs -f luma-api luma-worker`. Os logs mostram ids e estados, nunca tokens.

## Desligar e limpar

```bash
docker compose --profile setup down          # para tudo, mantém os dados
docker compose --profile setup down -v       # apaga também os bancos
rm -rf state                                 # apaga token do Zabbix e segredo do webhook
```

## Limites conhecidos

- O laboratório usa HTTP interno entre containers (`allow_insecure_http`). Em piloto real use TLS.
- O segredo do webhook e o token do Zabbix só são gerados na primeira execução. Para trocá-los,
  apague o media type `Luma` e o token `luma-readonly` no Zabbix, apague `state/zabbix.env` e
  rode `./up.sh` de novo.
- Não aponte o laboratório para um Zabbix de produção nem para redes de clientes.

## Observabilidade do próprio agente

A Luma se monitora com o mesmo padrão que recomenda aos clientes:

- **Logs em JSON** no stdout da API e do worker (`docker compose logs -f luma-api luma-worker`). Cada linha da API traz `request_id`, que também volta no cabeçalho `X-Request-ID`. Nenhum log contém token, segredo ou prompt.
- **Métricas Prometheus**: a API expõe `/metrics` só com `Authorization: Bearer $LUMA_METRICS_TOKEN` (sem o token configurado a rota responde 404); o worker expõe na porta interna `9464`, fora do host.
- **Alertas** em `observability/alerts.yml`: worker parado há mais de 2 minutos, API com mais de 5% de erro 5xx e modelo falhando em mais de 20% das chamadas.
- Prometheus não publica porta no host; só o Grafana, e apenas em `127.0.0.1:3000`.

Gere os dois valores novos do `.env` com `openssl rand -hex 32`.
