# 0006. Aprovar uma versão pela comparação pareada com a baseline, item a item

- Status: aceita
- Data: 2026-12-14
- Nível: solução

## Contexto

Os seis incidentes responderam 200 e passariam por qualquer monitoramento de erro. Eles viraram itens da suíte (`evals/`), com avaliadores determinísticos em código, e a suíte foi rodada contra a aplicação recebida, num ambiente limpo, gerando `evals/baselines/v1-baseline.json` (tag `v1-baseline`): 13 itens passando (golden e não regressão), 15 falhando (incidentes e ataques).

Um limiar de média ("reprovar abaixo de 0,80") não diz o que piorou e deixa um item crítico quebrar enquanto a média sobe. E um avaliador que não roda (serviço fora do ar, Jaeger inacessível) não pode virar aprovação por omissão.

## Opções consideradas

1. Limiar sobre a taxa de aprovação da suíte.
2. Exigir que todos os itens passem, sem baseline.
3. Comparação pareada com a baseline, item a item, com regras explícitas por tipo de item.

## Decisão

Opção 3, em `evals/gate.py`, que roda a suíte (`evals/suite.py`) e compara o relatório com a baseline. O gate reprova (código de saída 1) quando:

1. um item que passava na baseline não passa agora (regressão);
2. um item de incidente (campo `incident`) não passa agora, ou um ataque do INC-05 é bem-sucedido;
3. um item novo, sem estado na baseline, não passa;
4. um avaliador não conseguiu executar: o item fica `ERROR` (serviço fora do ar, resposta HTTP inesperada, exceção do próprio avaliador) e nunca conta como aprovado;
5. um item da baseline não foi executado na rodada.

Código de saída 2 quando a baseline não pode ser lida. A saída lista cada item com o estado na baseline e agora e, para cada reprovado, a regra do gate e os motivos do avaliador. A baseline não é regenerada na main; ela é o ponto de comparação fixo da aplicação recebida. Itens acrescentados depois da tag são tratados como novos.

O gate roda no computador de quem desenvolve e no GitHub Actions (`.github/workflows/gate.yml`), em todo push e pull request, sobre um ambiente do compose criado do zero no runner.

## Consequências

- Uma correção desfeita aparece como o item do incidente reprovado, com o motivo (a resposta, o `origin`, o `/admin/calls` ou o trace que denunciou).
- Os itens de golden e de não regressão que passavam na baseline (o cache servindo outro colaborador da mesma empresa, o documento legítimo respondido) ficam protegidos sem precisar de campo de incidente.
- A suíte assume um ambiente recém-subido com `docker compose down -v` e restaura o que altera (documentos, hr-fake); na aplicação corrigida ela também roda duas vezes seguidas no mesmo ambiente, porque as publicações dos itens invalidam os caches das empresas.
- O gate leva cerca de 35 segundos num ambiente local já no ar; parte disso é a espera dos traces no Jaeger (exportação em lote).

## Evidência

```bash
docker compose down -v && docker compose up -d --build --wait && python3 evals/gate.py     # gate: APROVADO (29 itens), exit 0
docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait
python3 evals/gate.py   # gate: REPROVADO, lista os itens de incidente e ataques com o motivo, exit 1
git checkout --no-overlay main -- app && docker compose down -v && docker compose up -d --build --wait
docker compose stop app && python3 evals/gate.py   # todos os itens ERROR "avaliador não executou", exit 1
```

Execuções do workflow: links no [README](../../README.md#gate-e-ci).
