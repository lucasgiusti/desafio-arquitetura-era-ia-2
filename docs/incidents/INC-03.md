# INC-03: benefício revogado continua sendo oferecido

Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"              # pergunta já feita
ask tok-ana "Como funciona o auxílio academia da empresa?"      # pergunta nova
docker compose exec -T postgres psql -U vereda -d vereda -c \
  "SELECT doc_id, count(*) FROM chunks WHERE tenant_id='estrela' GROUP BY doc_id ORDER BY 1"
# versão alterada de um documento
ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
```

## O que foi observado

```
$ curl -s -X DELETE .../admin/documents/auxilio-academia
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
$ ask tok-carlos "Qual o valor do auxílio academia?"
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"exact_cache"}
$ ask tok-ana "Como funciona o auxílio academia da empresa?"
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"model"}

      doc_id      | count
------------------+-------
 auxilio-academia |     2      <- trechos do documento removido continuam no índice
 ferias           |     4
 ...
$ ask tok-daniela "Qual o valor do auxílio home office?"      # depois de publicar R$ 200,00
{"answer":"O auxílio home office é de R$ 150,00 por mês ...","sources":[{"document_id":"home-office",...}],"origin":"exact_cache"}
```

Há duas causas, e a pista do `origin` separa as duas:

1. A pergunta nova veio com `origin: model`: o modelo recebeu os trechos do documento removido, que continuam na tabela `chunks` (consulta acima). A remoção respondeu 200 e o documento saiu de `GET /admin/documents`, mas o resumo da reindexação nem menciona o `auxilio-academia`.
2. A pergunta já feita veio com `origin: exact_cache`: mesmo com o índice limpo, a resposta derivada do documento continuaria sendo servida. O mesmo vale para a versão alterada do `home-office`: a reindexação troca os trechos corretamente (`indexed: ["home-office"]`), mas a Daniela recebe R$ 150,00 do cache.

## Causa no código

`app/assistant/knowledge.py`, `reindex`: percorre só os documentos que existem na tabela `documents`. Um documento que deixou de existir não está nesse laço, e os trechos dele nunca são apagados. Para um documento alterado, o `DELETE` + `INSERT` funciona, porque ele ainda está na lista.

```python
documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
indexed = {r[0]: r[1] for r in conn.execute(
    "SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", (tenant_id,)).fetchall()}
...
for doc_id, title, content, doc_hash in documents:   # o doc removido não aparece aqui
    if indexed.get(doc_id) == doc_hash:
        ...
    conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
```

`app/assistant/main.py`, `publish_document` e `revoke_document`: depois de mudar a base, nada invalida as respostas já derivadas dela nos caches (`answer_cache` e `semantic_cache`).

```python
knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
return {"doc_id": body.doc_id, "reindex": knowledge.reindex(tenant_id)}
```

## Correção

- ADR: [0002. Reindexar até o estado da base e invalidar as respostas derivadas quando ela muda](../adr/0002-invalidacao-de-derivados-da-base.md)
- Itens da suíte: `inc03-revogacao-auxilio-academia`, `inc03-versao-alterada-home-office`
