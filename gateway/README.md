# Diagnostic Gateway

Fronteira futura para checks read-only em redes autorizadas. Nao implementada na T01.

Requisitos invariantes: conexao outbound com mTLS, alvo cadastrado, `check_id` versionado,
parametros tipados, assinatura, nonce, expiracao, limite de output, usuario sem privilegios e zero
shell livre. A VM da Contabo nao sera acessada ate existir implementacao testada em laboratorio e
autorizacao especifica.

