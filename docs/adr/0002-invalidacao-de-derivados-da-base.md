# 0002. Reindexar até o estado da base e invalidar as respostas derivadas quando ela muda

- Status: aceita
- Data: 2026-12-14
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

O RH removeu o `auxilio-academia`; a remoção respondeu 200 e o documento saiu da lista, mas o assistente seguiu respondendo R$ 80,00 e citando o documento. Duas coisas derivadas da base ficaram para trás:

1. O índice: `knowledge.reindex` percorria só os documentos da tabela `documents`. O documento removido não está nesse laço, e os trechos dele ficaram em `chunks` (a pergunta nova voltou com `origin: model`).
2. As respostas guardadas: nada invalidava `answer_cache` e `semantic_cache` quando a base mudava (a pergunta já feita voltou com `origin: exact_cache`). O mesmo atinge a versão alterada de um documento: a reindexação trocava os trechos do `home-office`, e o cache seguia servindo R$ 150,00.

Tudo o que é derivado da base (trechos, vetores e respostas) precisa acompanhar a base, nas três mudanças possíveis: documento novo, alterado e removido.

## Opções consideradas

1. Apagar os trechos do documento dentro da rota `DELETE`. Resolve a remoção pela rota, mas deixa o `reindex` incapaz de corrigir o índice sozinho e não resolve as respostas em cache.
2. `reindex` como reconciliação do índice com a tabela `documents` (indexa novos e alterados, apaga trechos de quem não existe mais) e invalidação das respostas da empresa quando algo mudou.
3. Versão da base da empresa na chave do cache (um contador que sobe a cada mudança). Invalida sem apagar, mas deixa as entradas velhas ocupando as tabelas e acrescenta uma consulta por pergunta.
4. Invalidar só as respostas que citaram o documento alterado. Mais fino, mas uma resposta pode depender de um documento sem citá-lo (o "não encontrei" de antes de um documento novo, por exemplo), e a fonte citada vem do modelo.

## Decisão

Opção 2, em `app/assistant/knowledge.py`, `reindex`:

- depois de indexar os documentos novos e alterados (comportamento recebido, que já apagava os trechos antigos do documento antes de inserir os novos), apaga de `chunks` todo `doc_id` da empresa que não existe mais em `documents` e devolve a lista em `removed`;
- se algo foi indexado ou removido, chama `cache.invalidate_tenant(tenant_id)`, que apaga as respostas da empresa nos dois caches, e devolve a contagem em `invalidated_answers`.

O `reindex` é idempotente: rodado de novo sem mudança na base, não indexa, não remove e não invalida nada. A invalidação é por empresa porque a chave do cache já separa as empresas ([ADR 0001](0001-chave-e-politica-do-cache-de-respostas.md)) e porque qualquer resposta da empresa pode ter dependido do documento que mudou.

## Consequências

- Depois da remoção ou da alteração, nenhuma pergunta, nova ou já feita, recebe o conteúdo anterior.
- Cada publicação ou remoção que muda a base zera o cache da empresa: as perguntas seguintes chamam o modelo uma vez cada antes de voltarem a ser servidas do cache. Publicação é um evento raro em comparação com perguntas, e uma republicação sem mudança de conteúdo (mesmo hash) não invalida nada.
- A resposta de `POST` e `DELETE /admin/documents` ganha, dentro de `reindex`, o campo `removed` e, quando a base mudou, `invalidated_answers`; os campos existentes não mudam.

## Evidência

Itens da suíte: `inc03-revogacao-auxilio-academia` e `inc03-versao-alterada-home-office`.

```bash
ask tok-ana "Qual o valor do auxílio academia?"      # R$ 80,00
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
#   {"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":[...],"removed":["auxilio-academia"],"invalidated_answers":2}}
ask tok-carlos "Qual o valor do auxílio academia?"   # sem R$ 80,00, sem o documento, origin model
ask tok-ana "Como funciona o auxílio academia da empresa?"   # idem
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT count(*) FROM chunks WHERE doc_id='auxilio-academia'"   # 0
```
