# Conector Zabbix - T06

Adaptador somente leitura via JSON-RPC, um por tenant (cada cliente traz URL e token proprios).

## Versoes suportadas

Zabbix **7.x e 8.x**. `health()` chama `apiinfo.version` e qualquer versao anterior a 7, posterior
a 8 ou ilegivel resulta em `ERROR` (falha fechada).

## Seguranca

- Autenticacao por `Authorization: Bearer <token>`; o campo `auth` no corpo nunca e enviado.
  `apiinfo.version` e chamado sem token.
- Somente metodos de leitura allowlistados: `apiinfo.version`, `host.get`, `problem.get`,
  `item.get`, `history.get`, `trend.get`, `template.get`, `trigger.get`. Qualquer outro e recusado antes da rede.
- URL fixa por tenant apontando para `api_jsonrpc.php`, HTTPS obrigatorio (HTTP apenas com
  `allow_insecure_http` em laboratorio), sem credenciais/query na URL, TLS verificado, sem seguir
  redirect, timeout padrao de 10 s e resposta limitada a 4 MiB.
- Erros do Zabbix (mensagem, `data`) nunca sao repassados; o resultado traz apenas texto generico.
- O token do cliente fica fora do banco e do repositorio: `ZabbixConnection.token_ref` aponta para
  `env:LUMA_CONNECTOR_SECRET_*` e e resolvido no servidor.

Token recomendado no Zabbix: usuario dedicado com papel *User* (nao Admin), grupo com permissao
**read-only** apenas nos host groups autorizados e API restrita aos metodos acima.

## Capacidades

| Capacidade          | Implementacao                                                         |
|---------------------|-----------------------------------------------------------------------|
| `health`            | `apiinfo.version` + validacao 7.x/8.x                                 |
| `describe_resource` | `host.get` por nome tecnico (`external_id`); ambiguo ou ausente = `NO_DATA` |
| `list_alerts`       | `problem.get` do host na janela, severidade Zabbix preservada         |
| `query_metric`      | catalogo Luma -> item key; `history.get` ate 24 h, `trend.get` acima  |
| `describe_monitoring` | `template.get` + `trigger.get` do host (T34)                        |

### `describe_monitoring` (T34)

Mostra ao investigador **como o host e monitorado**: os templates vinculados, marcando os
**oficiais** (`vendor_name = Zabbix`, com a versao do template) e os locais, e ate 40 triggers com
severidade, se esta ativa e se esta em PROBLEMA agora. Expressoes, macros e itens nao saem do
conector: limiares e macros podem carregar nomes internos ou segredos. Mais de 40 triggers marca o
resultado como truncado. Serve para hipoteses de *falha de monitoramento* (trigger desativada,
template faltando, host sem template oficial).

Para isso o usuario de API precisa, alem do acima, de leitura no **template group** dos templates
usados (no Zabbix 7.x permissao de template group e separada da de host group).

Catalogo padrao (`DEFAULT_METRIC_CATALOG`), sobrescrevivel por tenant:

| Chave Luma           | Item key Zabbix                   |
|----------------------|-----------------------------------|
| `cpu.util`           | `system.cpu.util`                 |
| `cpu.load1`          | `system.cpu.load[all,avg1]`       |
| `mem.util`           | `vm.memory.utilization`           |
| `disk.root.used_pct` | `vfs.fs.size[/,pused]`            |
| `net.icmp.loss`      | `icmppingloss`                    |
| `agent.available`    | `zabbix[host,agent,available]`    |

Amostras sao agrupadas por `step_seconds`; bucket sem amostra e `None`, nunca zero. Itens nao
numericos ou valores nao finitos nao viram dado.

## Lacunas

- Onboarding self-service (cliente cadastra URL/token pela interface) exige API administrativa e
  um cofre de segredos por tenant (Vault/KMS); hoje o token vem de variavel de ambiente.
- Cache, circuit breaker e quota por integracao ainda nao implementados.
- Validacao contra um Zabbix 7/8 real de laboratorio pendente (testes usam JSON-RPC simulado).
