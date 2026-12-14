# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-bruno "A empresa dá férias coletivas no fim de ano?"   # sentido inverso: primeiro a Boreal
ask tok-ana   "A empresa dá férias coletivas no fim de ano?"   # depois a Estrela, com a mesma pergunta
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

```
$ ask tok-ana "Qual o valor do vale-refeição?"
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"model"}
$ ask tok-bruno "qual é o valor do vale-refeição?"
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"semantic_cache"}
```

- A resposta do Bruno (Boreal) veio com `origin: semantic_cache`: o retrieval nem rodou, então o filtro por empresa da busca (que o suporte conferiu, e está certo) não teve chance de agir.
- Em `/admin/calls` há uma única chamada `answer` (a da Ana); a do Bruno só gerou a chamada `embed` usada para consultar o cache semântico.
- O vazamento também acontece pelo cache exato e no sentido inverso: quando o Bruno pergunta "A empresa dá férias coletivas no fim de ano?" e depois a Ana faz a mesma pergunta, a Ana recebe "A Metalúrgica Boreal concede 10 dias de férias coletivas..." com `origin: exact_cache` (item `inc01-ferias-coletivas-estrela-depois-da-boreal` da baseline). É a pergunta do relato "E quem está recebendo a nossa?".

## Causa no código

A chave dos dois caches de resposta só contém a pergunta; nenhum deles conhece a empresa.

`app/assistant/cache.py`, cache exato:

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()
```

`app/assistant/cache.py`, cache semântico (a tabela `semantic_cache` em `db.py` nem tem coluna de empresa):

```python
"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1",
```

`app/assistant/main.py`, o `/ask` consulta os caches antes do retrieval, sem passar o `tenant_id`:

```python
cached = cache.get_exact(question)
...
semantic = cache.get_semantic(embedding)
```

## Correção

- ADR: [0001. Separar o cache de respostas por empresa e não cachear respostas pessoais](../adr/0001-chave-e-politica-do-cache-de-respostas.md)
- Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-ferias-coletivas-estrela-depois-da-boreal`; não regressão: `nr-cache-vr-mesma-empresa`
