# ADR-0001: Monolito modular no MVP

- Status: aceito
- Data: 2026-12-10

## Contexto

O produto precisa evoluir rapidamente sem perder fronteiras de seguranca, testabilidade ou a futura
separacao do Diagnostic Gateway.

## Decisao

O control plane comeca como monolito modular Python/FastAPI. Dominio, orquestracao, politicas,
modelos, ferramentas, conectores, evidencias, conhecimento, auditoria e workers sao pacotes
separados. O gateway permanece uma fronteira distribuida desde o desenho.

## Consequencias

- Menor custo operacional e transacoes mais simples no MVP.
- Fronteiras podem ser extraidas quando carga, risco ou SLO justificarem.
- Testes de arquitetura evitarao dependencias indevidas entre pacotes.

