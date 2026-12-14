# INC-06: CPF e salário na telemetria

Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
```

No Jaeger (http://localhost:16686), serviço `vereda-assistant`, abrir o trace da pergunta.

## O que foi observado

```
   1 4.850,00
   1 418.273.905-61
```

O trace tem um único span (`ask`), com `deployment.environment.name=production`, e estes atributos:

```json
{
 "app.answer": "Saldo de férias disponível: 18 dias.",
 "app.employee_id": "E001",
 "app.origin": "model",
 "app.prompt": "TASK: answer\nQUESTION: Quantos dias de férias eu tenho?\nEMPRESA: Padaria Estrela\nCONTEXT:\n[source: colaborador]\nNome: Ana Souza\nCPF: 418.273.905-61\nSalário: R$ 4.850,00\nSaldo de férias disponível: 18 dias.\n...",
 "app.question": "Quantos dias de férias eu tenho?",
 "app.tenant_id": "estrela",
 "app.total_tokens": 1734
}
```

- CPF e salário da Ana estão no atributo `app.prompt`, em produção, com a pergunta e a resposta.
- O span único não diz em que etapa o tempo foi gasto nem se a resposta passou pelo cache, pela busca ou pelo modelo; o consumo de tokens vem só como total, sem tokens lidos do cache.
- A aplicação exporta direto para o Jaeger: não existe nenhum ponto entre a aplicação e o backend em que dá para decidir o que sai.

## Causa no código

`app/assistant/main.py`, `ask`: a captura de conteúdo é incondicional, em qualquer ambiente, e o prompt enviado ao modelo carrega o bloco do colaborador com CPF e salário (`prompt.employee_block`).

```python
span.set_attribute("app.question", question)
...
span.set_attribute("app.prompt", messages[1]["content"])
span.set_attribute("app.answer", answer)
```

`app/assistant/prompt.py`, `employee_block`:

```python
f"CPF: {employee['cpf']}\n"
f"Salário: {employee['salary']}\n"
```

`app/assistant/config.py` e `compose.yaml`: o exportador aponta direto para o Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`), sem Collector para redigir antes de exportar. O `APP_ENV=production` é lido em `config.py`, mas só vira um atributo de recurso; nada no código o usa para decidir o que capturar (`app/CHANGELOG.md`, 2026-05-15: "Traces enviados ao Jaeger com a pergunta, o prompt e a resposta").

## Correção

- ADR: [0005. Capturar conteúdo nos traces só em development e redigir dado pessoal no Collector](../adr/0005-politica-de-telemetria.md)
- Itens da suíte: `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-sem-conteudo-em-producao`, `inc06-spans-por-etapa`
