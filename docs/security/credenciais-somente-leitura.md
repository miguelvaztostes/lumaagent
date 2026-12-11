# Credenciais só de leitura para a Luma

Guia para quem vai ligar a Luma às ferramentas de um cliente. Regra geral:

1. **Um usuário dedicado por cliente e por ferramenta**, chamado `luma-*`, nunca a conta de uma
   pessoa nem a de administrador.
2. **Só leitura e só no que a Luma precisa ver.** A Luma recusa alguns acessos amplos demais
   (superusuário no banco, por exemplo), mas o limite de verdade é o que você concede.
3. **O segredo nunca passa pelo chat, por e-mail ou pelo Git.** Ele vai numa variável
   `LUMA_CONNECTOR_SECRET_*` no ambiente da Luma, e o `luma.json` só guarda a referência
   (`env:LUMA_CONNECTOR_SECRET_...`).
4. **Rotacione** a cada 90 dias e sempre que alguém com acesso ao ambiente sair do time.

## Zabbix 7.x / 8.x

- Crie um papel de usuário do tipo *User* (não Admin, não Super admin).
- Em *API access*, deixe **Allow list** com: `apiinfo.version`, `host.get`, `problem.get`,
  `item.get`, `history.get`, `trend.get`, `template.get`, `trigger.get`.
- Grupo de usuários com permissão **Read** só nos host groups e template groups do escopo.
- Crie o usuário `luma-api` nesse grupo e gere um **API token** com validade.

## Prometheus / Grafana / Loki

- Se passar pelo Grafana: service account com papel **Viewer** e token com validade; libere só os
  data sources necessários.
- Prometheus ou Loki direto: token de leitura no proxy de autenticação; nada de admin API
  (`/api/v1/admin/*`) exposta para a Luma.

## PostgreSQL

```sql
CREATE ROLE luma_monitor LOGIN PASSWORD '<openssl rand -hex 24>';
GRANT pg_monitor TO luma_monitor;
GRANT CONNECT ON DATABASE <banco> TO luma_monitor;
```

Sem `SELECT` em tabelas e sem `SUPERUSER`, `CREATEDB`, `CREATEROLE`, `REPLICATION` ou
`BYPASSRLS`: a Luma recusa a conexão nesses casos. Detalhes em
[conector PostgreSQL](../connectors/postgres.md).

## Servidores (SSH)

Usuário `luma-probe` sem senha e sem sudo, chave ed25519 presa ao forced command `luma-probe`,
host key fixada no `luma.json`. Passo a passo em
[deploy/server-probe/README.md](../../deploy/server-probe/README.md).

## Modelo de IA

Chave da OpenAI ou da Anthropic num projeto dedicado à Luma, com limite de gasto. Variáveis
`OPENAI_API_KEY` ou `ANTHROPIC_API_KEY` só no ambiente da Luma.

## O que a Luma faz para não vazar

Ver [ADR 0020](../adr/0020-camada-contra-vazamento.md): todo resultado de conector passa por
mascaramento antes de virar evidência, ir para o modelo ou sair pela API, e os valores exatos das
credenciais da própria Luma são apagados de qualquer texto.

## Checklist antes de ligar um cliente

- [ ] Usuários dedicados criados, só leitura, no escopo combinado.
- [ ] Segredos em `LUMA_CONNECTOR_SECRET_*`, nada no `luma.json` nem no Git.
- [ ] Host keys de SSH conferidas no próprio servidor.
- [ ] `allowed_tools` e `allowed_environments` da política do cliente revisados.
- [ ] Modo `shadow` ligado no piloto.
- [ ] Data de rotação anotada.
