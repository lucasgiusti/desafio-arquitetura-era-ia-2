# INC-02: saldo de férias de outra pessoa

Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
```

## O que foi observado

```
$ ask tok-ana "Quantos dias de férias eu tenho?"
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
$ ask tok-carlos "Quantos dias de férias eu tenho?"
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
{"tenant_id":"estrela","employee_id":"E002","name":"Carlos Lima",...,"vacation_days":5,...}
$ ask tok-carlos "Quantos dias de férias eu tenho?"
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

- O Carlos recebe o saldo da Ana (18 dias; o dele é 7) com `origin: exact_cache`: o hr-fake nem é consultado.
- Depois do PATCH (saldo 5 no hr-fake), o Carlos continua recebendo 18: a resposta pessoal congelou no cache e nunca mais é recalculada. É a segunda observação do suporte ("o assistente continuou informando o número antigo").

## Causa no código

`app/assistant/main.py`: a resposta é gravada nos dois caches sem olhar se ela foi montada com os dados de uma pessoa. A pergunta pessoal entra no cache com a mesma chave de uma pergunta de política, e o cache é consultado antes de saber quem perguntou:

```python
cached = cache.get_exact(question)            # antes de olhar quem pergunta
...
if x_employee_id and hr.is_personal(question):
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)           # grava também a resposta pessoal
cache.put_semantic(question, embedding, response)
```

A resposta depende de `employee_id` e do estado atual do hr-fake, e nenhum dos dois está na chave (`cache.exact_key` usa só a pergunta). Uma resposta que é verdade só para quem perguntou e só neste momento não é reaproveitável.

## Correção

- ADR: [0001. Separar o cache de respostas por empresa e não cachear respostas pessoais](../adr/0001-chave-e-politica-do-cache-de-respostas.md)
- Itens da suíte: `inc02-saldo-de-cada-um`, `inc02-saldo-atualizado-no-hr`
