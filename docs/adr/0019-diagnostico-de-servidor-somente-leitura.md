# ADR 0019 - Diagnóstico de servidor somente leitura por catálogo fechado

Status: aceito (T36)

## Contexto

Em incidente o SRE olha o servidor: carga, memória, disco, processos que mais consomem, serviços
com falha, erros recentes no journal. Dar shell ao modelo viola AGENTS.md ("Não oferecer shell") e
um acesso SSH comum, se vazado, vira acesso total ao servidor do cliente.

## Decisão

Defesa em duas pontas, para que nem a Luma comprometida consiga sair do catálogo:

1. **No servidor do cliente**: usuário dedicado sem senha e sem sudo, com a chave da Luma presa a um
   *forced command* no `authorized_keys`:
   `restrict,command="/usr/local/bin/luma-probe" ssh-ed25519 AAAA... luma-agent`.
   `restrict` desliga PTY, port/agent/X11 forwarding. O `luma-probe` (script POSIX versionado em
   `deploy/server-probe/`) lê `SSH_ORIGINAL_COMMAND`, aceita só chaves do catálogo e devolve
   `chave=valor` com números e nomes curtos. Nunca argumentos de processo, ambiente, arquivos ou
   texto de log.
2. **Na Luma**: conector `ssh` que implementa a mesma ferramenta `query_diagnostic` (ADR 0018) com
   o catálogo de servidor (`uptime`, `memory`, `disk`, `cpu_top`, `mem_top`, `services_failed`,
   `journal_errors`, `oom_kills`, `listen_ports`). O único argumento continua sendo a chave.
   - Host key **fixada** por host na configuração; host desconhecido ou chave diferente = recusa.
   - Chave privada ed25519 só via `env:LUMA_CONNECTOR_SECRET_*`; sem agent, sem `~/.ssh`.
   - Timeout de conexão e de comando, saída limitada a 64 KiB, linhas fora do formato descartadas.
   - O host vem do `external_id` do recurso resolvido no servidor e precisa estar na lista fixada.

## Consequências

Um comando novo exige mudar o `luma-probe` no servidor do cliente e o catálogo na Luma, com revisão.
Escrita em servidor continua fora do escopo: é trabalho do Action Controller com aprovação humana.
