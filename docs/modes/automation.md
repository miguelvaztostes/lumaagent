# Modo automacao e toil (T26)

Caminho do livro de SRE: medir o toil, escrever o runbook, rodar a mao algumas vezes e so depois
automatizar. A Luma nunca executa nada: gera rascunhos para revisao.

## 1. Inventario de toil

`POST /v1/sessions/$SID/automation/toil` com `{"days": 30}` gera `automation/toil-inventory.md`.

- Agrupa alertas do cliente que so mudam por numeros ou IPs (`CPU 97% em 10.0.0.12` = `CPU 81% em 10.0.0.7`).
- Junta as acoes manuais registradas no feedback das investigacoes e destaca a que se repete.
- Ordena por ocorrencias, pesando mais onde a mesma acao manual se repete.
- Proximo passo por item: runbook e automacao, so runbook, ou revisar alerta que parece ruido.
- Titulos e acoes passam pela redacao de segredos. O tempo gasto por ocorrencia fica como lacuna.

## 2. Runbook e playbook

`POST /v1/sessions/$SID/automation/procedure` recebe passos de um catalogo fechado. Nao existe passo
de shell livre.

| Passo | Parametros | Modulo Ansible |
| --- | --- | --- |
| `check_service` | `service` | `service_facts` + `assert` |
| `restart_service` | `service` | `systemd_service` |
| `check_http` | `port`, `path`, `status` | `uri` com novas tentativas (localhost) |
| `check_disk` | `mount`, `max_percent` | `assert` sobre `ansible_facts.mounts` |
| `clean_old_files` | `path`, `pattern`, `older_than_days` | `find` + `file state=absent` |
| `wait_port` | `port`, `timeout_seconds` | `wait_for` |

```json
{"title": "Reiniciar nginx travado", "trigger": "nginx sem resposta",
 "steps": [{"kind": "restart_service", "service": "nginx"},
           {"kind": "check_http", "port": 80, "path": "/health"}]}
```

Regras de seguranca:

- Nomes de servico so com letras, numeros e `_.@-`. Caminhos protegidos (`/`, `/etc`, `/usr`,
  `/var/lib`, `/home`...) e `..` sao recusados. Padrao `*` ou `*.*` e recusado.
- Todo passo que muda o sistema precisa de um passo de verificacao depois.
- O playbook exige `-e target_hosts=...` (recusa `all`), roda um host por vez (`serial: 1`) e para
  na primeira falha. O cabecalho manda testar com `--check --diff` antes.
- Segredos so por ansible-vault ou variaveis de ambiente; o scanner de segredos recusa o artefato
  se encontrar um valor literal.

O playbook gerado passa em `ansible-playbook --syntax-check` (ansible-core 2.22) e roda em `--check`.
