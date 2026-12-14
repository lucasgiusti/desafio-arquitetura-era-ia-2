# 0001. Separar o cache de respostas por empresa e não cachear respostas pessoais

- Status: aceita
- Data: 2026-12-14
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O `/ask` consulta o cache exato e o cache semântico antes de qualquer outra etapa. A chave dos dois era só a pergunta (`cache.exact_key(question)` e a busca vetorial em `semantic_cache` sem filtro), então:

- INC-01: a resposta gerada para a Padaria Estrela foi servida à Metalúrgica Boreal (`origin: semantic_cache`) e a da Boreal à Estrela (`origin: exact_cache`). O retrieval filtra por empresa, mas nem chega a rodar quando o cache responde.
- INC-02: a resposta "Saldo de férias disponível: 18 dias", montada com os dados da Ana vindos do hr-fake, foi servida ao Carlos e continuou sendo servida depois que o saldo dele mudou no hr-fake.

Uma resposta só pode ser reaproveitada para quem teria recebido exatamente a mesma resposta. A resposta de política depende da pergunta e da base de documentos da empresa; a resposta pessoal depende também de quem pergunta e do estado do hr-fake naquele momento.

Restrições: os dois caches continuam existindo (desligá-los devolve o custo do INC-04), e a mesma pergunta de política, feita por outro colaborador da mesma empresa, continua vindo do cache.

## Opções consideradas

1. Desligar os caches. Resolve os dois incidentes e é proibido pelas restrições: toda pergunta repetida volta a chamar o modelo.
2. Chave por empresa e colaborador em tudo. Resolve o INC-01 e a primeira metade do INC-02, mas a resposta pessoal continua desatualizada quando o hr-fake muda, e a pergunta de política deixa de ser reaproveitada entre colegas.
3. Chave por empresa e pergunta pessoal com TTL curto. Diminui a janela de dado desatualizado sem fechá-la, e guarda dado pessoal (saldo, benefícios) numa tabela a mais.
4. Chave por empresa para as respostas de política; respostas sobre a situação do próprio colaborador não são lidas nem gravadas nos caches.

## Decisão

Opção 4.

- Cache exato: a chave é `sha256(tenant_id + "\n" + pergunta normalizada)` e a tabela `answer_cache` ganha a coluna `tenant_id` (`app/assistant/cache.py`, `exact_key`, `get_exact`, `put_exact`).
- Cache semântico: a tabela `semantic_cache` ganha `tenant_id` e a busca do vizinho mais próximo filtra `WHERE tenant_id = %s` (`get_semantic`, `put_semantic`). O limiar de 0,92 fica.
- Pergunta pessoal (a mesma detecção já usada para buscar os dados do hr-fake, `hr.is_personal`) não consulta nem grava os caches (`app/assistant/main.py`, `ask`, variável `personal`). Ela sempre busca o dado atual no hr-fake e chama o modelo.

## Consequências

- Uma empresa nunca recebe resposta gerada para outra, pelos dois caches.
- A resposta pessoal é sempre do colaborador que perguntou e reflete o hr-fake no momento da pergunta. O custo é uma chamada ao modelo por pergunta pessoal; com o prefixo estável do [ADR 0003](0003-prefixo-estavel-no-prompt.md), a maior parte da entrada dessa chamada é cobrada a 10%.
- Os caches deixam de guardar dado pessoal.
- A política depende da detecção de pergunta pessoal por palavras (`eu`, `meu`, `minha`...). Uma pergunta pessoal sem essas palavras seria tratada como de política e respondida sem os dados do colaborador (sem vazamento, porque sem dados pessoais no contexto). A detecção é um defeito conhecido fora do escopo do desafio.
- O schema mudou: o ambiente sobe com `docker compose down -v` para recriar as tabelas.

## Evidência

Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-ferias-coletivas-estrela-depois-da-boreal`, `inc02-saldo-de-cada-um`, `inc02-saldo-atualizado-no-hr` e, de não regressão, `nr-cache-vr-mesma-empresa`.

```bash
ask tok-ana    "Qual o valor do vale-refeição?"    # origin model, R$ 35,00
ask tok-bruno  "qual é o valor do vale-refeição?"  # origin model, sem R$ 35,00 e sem vale-refeicao
ask tok-carlos "Qual o valor do vale-refeição?"    # origin exact_cache, R$ 35,00
curl -s "localhost:8090/admin/calls?last=10"       # nenhuma chamada answer depois da pergunta do Carlos
ask tok-carlos "Quantos dias de férias eu tenho?"  # 7 dias, origin model
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"  # 5 dias, origin model
```

No Jaeger, o span raiz `ask` traz `app.cacheable=false` nas perguntas pessoais, e elas não têm os spans `cache.exact`, `cache.semantic` nem `cache.store`.
