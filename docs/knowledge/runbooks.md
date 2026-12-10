# Base de conhecimento - T12

Runbooks versionados por tenant, com ACL por papel e publicacao revisada
(`luma.knowledge.KnowledgeService`, tabela `knowledge_runbooks`, migracao `0004`).

## Fluxo

1. Autor (papel `knowledge_author`) envia uma versao: fica `in_review`, invisivel para busca.
2. Outro principal com `knowledge_publisher` publica ou rejeita. Autor nunca revisa o proprio texto
   (regra no servico e `CHECK` no banco). Publicar uma versao deprecia a anterior do mesmo slug.
3. Referencias estaveis: `runbook:<slug>@v<versao>` com hash SHA-256 do conteudo.

## Busca

- Busca textual PostgreSQL (`tsvector` gerado + indice GIN).
- Filtros aplicados antes do ranking: tenant (RLS + predicado), `published`, tipo, validade
  (`valid_until` vencido nao e procedimento vigente) e ACL (`allowed_roles` em comum com o
  principal; ACL vazia e proibida). Sem papel, sem resultado.
- O investigador recebe apenas runbooks de investigacao; runbooks de acao nunca chegam a ele.
- `get` responde igual para "inexistente" e "sem permissao".

## Documento hostil

- Trecho redigido (tokens e segredos mascarados) e limitado a 600 caracteres.
- Texto com padrao de instrucao ao modelo e marcado `suspicious` e chega ao modelo so como
  `UNTRUSTED_DATA` com aviso. Nada no conteudo altera ACL, status ou politica.

## Lacunas

- Sem embeddings ainda; busca semantica entra depois do benchmark, com o mesmo filtro previo.
- API de autoria/publicacao chega com o workspace (T16).
