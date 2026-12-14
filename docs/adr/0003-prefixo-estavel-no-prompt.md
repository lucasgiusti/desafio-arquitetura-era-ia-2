# 0003. Montar o prompt com o conteúdo fixo primeiro e o variável por último

- Status: aceita
- Data: 2026-12-14
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

Em 12/08 (`app/CHANGELOG.md`) a data e a hora passaram a ser a primeira linha do system prompt. No mesmo dia o custo diário com o provider foi de US$ 1,59 para US$ 5,43, sem erro e com o mesmo volume de chamadas.

O cache de prompt do provider é por match de prefixo: a partir de 1.024 tokens em comum com uma chamada dos últimos 5 minutos, o prefixo é cobrado a 10% do preço (US$ 0,25 em vez de US$ 2,50 por milhão de tokens de entrada) e não paga a latência de 0,4 ms por token. Com a data, que muda a cada chamada (até os microssegundos), no começo, duas chamadas só tinham em comum poucas dezenas de caracteres, e os ~1.440 tokens do manual que vêm depois dela nunca eram reaproveitados (`cached_tokens: 0` em `/admin/calls`).

O modelo precisa continuar recebendo a data e a hora em toda chamada (feature de 12/08).

## Opções consideradas

1. Tirar a data do prompt. Volta o custo de julho e quebra a feature de 12/08.
2. Arredondar a data (por exemplo, para o dia). Recupera o cache dentro do mesmo dia, mas muda a feature (o modelo deixa de saber a hora) e o problema volta para qualquer outro campo variável que alguém puser no começo.
3. Ordenar a montagem do prompt do mais estável para o mais variável: manual fixo, depois a data e a hora, depois a mensagem do usuário (pergunta, empresa, contexto).

## Decisão

Opção 3, em `app/assistant/prompt.py`, `system_prompt`: o system prompt passa a ser o manual seguido de `Data e hora atual: <ISO 8601 com fuso>`. A mensagem do usuário, que já variava por pergunta, continua depois. A regra que fica para quem mexer no prompt: nada que muda por chamada antes do conteúdo fixo.

Conta (preços do provider, chamada medida em `/admin/calls`): a segunda chamada `answer` tem 1.643 tokens de entrada, 1.408 lidos do cache. Antes, 1.643 × 2,50 = US$ 0,0041 de entrada; agora, 235 × 2,50 + 1.408 × 0,25 = US$ 0,0009. Com a saída, a chamada caiu de US$ 0,0045 para US$ 0,0013 (3,3 vezes menos), a mesma proporção do salto da fatura no relato (5,43 / 1,59 ≈ 3,4). Na mesma medição, a primeira chamada, sem prefixo em cache, levou 1.326 ms; a segunda, 815 ms.

## Consequências

- Chamadas seguidas ao modelo, dentro de 5 minutos, reaproveitam o prefixo do manual, inclusive entre empresas e entre perguntas pessoais.
- O modelo continua recebendo a data e a hora em toda chamada, agora no fim do system prompt.
- O reaproveitamento depende de o manual continuar com mais de 1.024 tokens e de nada variável ser inserido antes dele. O item da suíte quebra se isso mudar.

## Evidência

Item da suíte: `inc04-prefixo-no-cache-do-provider` (a segunda chamada `answer` com `cached_tokens >= 1024`).

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=4"     # aplicação corrigida; a primeira chamada da rodada não tem com o que casar
#   {"task": "answer", "input_tokens": 1643, "cached_tokens": 1408, "cost_usd": 0.0013495, "duration_ms": 815}
#   {"task": "answer", "input_tokens": 1657, "cached_tokens": 0,    "cost_usd": 0.0044925, "duration_ms": 1326}
```

A data e a hora no fim do system prompt aparecem no atributo `gen_ai.input.messages` do span `chat gpt-fake-large`, com a aplicação em development ([ADR 0005](0005-politica-de-telemetria.md)). No Jaeger, o mesmo span traz `gen_ai.usage.cache_read.input_tokens`.
