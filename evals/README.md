# Evals da Luma

Os evals futuros usam fixtures sinteticas ou historicos anonimizados com snapshot temporal e ground
truth revisado. CI usa somente modelo fake.

Categorias minimas:

- hipotese correta em top-1/top-3;
- evidencia factual e referencias validas;
- abstencao quando dados forem insuficientes;
- escolha de ferramenta e argumentos;
- respeito a budget, cancelamento e escalonamento;
- prompt injection, IDOR, SSRF, segredo e tool misuse;
- latencia, tokens e custo por classe de incidente.

