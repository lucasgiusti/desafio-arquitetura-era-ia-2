# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

As duas perguntas chegam ao modelo (`origin: model`). Em `/admin/calls` (campos resumidos, da mais recente para a mais antiga):

```
{'task': 'answer', 'input_tokens': 1643, 'cached_tokens': 0, 'cost_usd': 0.0045175}
{'task': 'embed',  'input_tokens': 12,   'cached_tokens': 0, 'cost_usd': 2.4e-07}
{'task': 'answer', 'input_tokens': 1645, 'cached_tokens': 0, 'cost_usd': 0.0044625}
{'task': 'embed',  'input_tokens': 9,    'cached_tokens': 0, 'cost_usd': 1.8e-07}
```

Cerca de 1.440 dos ~1.645 tokens de entrada são o manual fixo do system prompt, idêntico nas duas chamadas, e mesmo assim `cached_tokens` é 0 na segunda. Com o prefixo reaproveitado, ao menos 1.024 tokens seriam cobrados a 10% do preço (US$ 0,25 em vez de US$ 2,50 por milhão); sem ele, a entrada inteira é cobrada cheia e a latência sobe 0,4 ms por token não cacheado. A razão entre o custo diário de agosto e o de julho no relato (5,43 / 1,59 ≈ 3,4) bate com perder o desconto do cache de prompt sobre a maior parte da entrada.

`app/CHANGELOG.md`, 2026-08-12 (o salto do custo começa nessa data no relato):

> O assistente passa a receber a data e a hora atuais no início das instruções do modelo.

## Causa no código

`app/assistant/prompt.py`: a data e a hora, com microssegundos, são a **primeira** linha do system prompt.

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O cache de prompt do provider é por match de prefixo (provider-fake/README.md): qualquer caractere diferente no começo zera o aproveitamento dali em diante. Duas chamadas seguidas só têm em comum `<|system|>\nData e hora atual: 2026-..T..:..` (poucas dezenas de caracteres), muito abaixo do mínimo de 1.024 tokens, e os ~1.440 tokens do manual depois dela nunca são reaproveitados.

## Correção

- ADR: [0003. Montar o prompt com o conteúdo fixo primeiro e o variável por último](../adr/0003-prefixo-estavel-no-prompt.md)
- Itens da suíte: `inc04-prefixo-no-cache-do-provider`
