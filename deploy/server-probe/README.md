# luma-probe: diagnóstico de servidor só leitura (ADR 0019)

A Luma nunca recebe shell. Ela entra por SSH num usuário dedicado cuja chave está presa ao
`luma-probe`, que só executa o catálogo abaixo e devolve números e nomes curtos.

| Chave             | O que devolve                                                       |
|-------------------|---------------------------------------------------------------------|
| `uptime`          | uptime, load 1/5/15, número de CPUs                                  |
| `memory`          | memória total e disponível, swap total e livre                       |
| `disk`            | % usado por ponto de montagem (até 20)                               |
| `cpu_top`         | 5 processos que mais usam CPU, só o nome do executável               |
| `mem_top`         | 5 processos que mais usam memória, só o nome do executável           |
| `services_failed` | quantidade e nomes de units systemd com falha (até 10)               |
| `journal_errors`  | quantidade de erros nos últimos 15 min por origem, sem o texto       |
| `oom_kills`       | quantidade de OOM kills na última hora                                |
| `listen_ports`    | quantidade de sockets TCP em escuta e estabelecidos                   |

## Instalação no servidor do cliente (como root, uma vez)

```sh
install -m 0755 -o root -g root luma-probe /usr/local/bin/luma-probe
useradd --system --create-home --shell /bin/sh luma-probe
passwd -l luma-probe                       # sem senha
usermod -aG systemd-journal luma-probe     # só para journal_errors e oom_kills (leitura)
install -d -m 0700 -o luma-probe -g luma-probe /home/luma-probe/.ssh
printf 'restrict,command="/usr/local/bin/luma-probe" %s\n' "$(cat luma-agent.pub)" \
  > /home/luma-probe/.ssh/authorized_keys
chown luma-probe:luma-probe /home/luma-probe/.ssh/authorized_keys
chmod 0600 /home/luma-probe/.ssh/authorized_keys
```

Não adicione o usuário ao `sudo`, `docker`, `adm` ou `wheel`. Se quiser limitar a origem, acrescente
`from="<IP da Luma>",` antes de `restrict`.

## Do lado da Luma

1. Gere a chave da Luma (uma por cliente): `ssh-keygen -t ed25519 -N '' -C luma-agent -f luma-agent`.
   Leve só o `luma-agent.pub` para o servidor.
2. Coloque a chave privada numa variável de ambiente da Luma, por exemplo
   `LUMA_CONNECTOR_SECRET_SSH_CLIENTE`, com as quebras de linha como `\n`. Nunca no chat, no Git
   ou no `luma.json`.
3. Pegue a host key do servidor por um canal confiável (no próprio servidor:
   `cat /etc/ssh/ssh_host_ed25519_key.pub`, só as duas primeiras colunas) e fixe no `luma.json`:

```json
"ssh": {
  "tenant_id": "<id do cliente>",
  "user": "luma-probe",
  "private_key_ref": "env:LUMA_CONNECTOR_SECRET_SSH_CLIENTE",
  "host_keys": {"web-01.cliente.interno": "ssh-ed25519 AAAA..."}
}
```

4. Cadastre cada servidor como recurso com `provider: "ssh"` e `external_id` igual ao nome usado em
   `host_keys`, e libere a ferramenta `query_diagnostic` na política do cliente.

Teste manual no servidor, sem a Luma: `SSH_ORIGINAL_COMMAND=uptime /usr/local/bin/luma-probe`.
