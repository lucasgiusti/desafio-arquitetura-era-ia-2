# 0005. Capturar conteúdo nos traces só em development e redigir dado pessoal no Collector

- Status: aceita
- Data: 2026-12-14
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

A auditoria do DPO achou CPF e salário nos traces de produção do Jaeger, ao qual todo o time de engenharia tem acesso e que guarda dados por semanas. A causa: desde 15/05 o span `ask` grava a pergunta, o prompt inteiro (com o bloco do colaborador: nome, CPF, salário, saldo e benefícios) e a resposta, em qualquer ambiente, e a aplicação exporta direto para o Jaeger. O suporte, por outro lado, precisa ver o que o assistente recebeu para investigar reclamações, e o trace com um único span não dizia em que etapa a resposta foi produzida nem quanto do prompt veio do cache do provider.

Duas necessidades legítimas e opostas, e um terceiro fato: a decisão de o que capturar está no código da aplicação, que muda; alguém pode capturar por engano amanhã.

## Opções consideradas

1. Nunca capturar conteúdo. Atende o DPO e deixa o suporte sem o que investigar.
2. Capturar sempre e redigir na aplicação. Um único ponto, no mesmo código que já errou; qualquer atributo novo escapa da redação.
3. Captura decidida pelo ambiente na aplicação, e redação no OpenTelemetry Collector, entre a aplicação e qualquer backend, em todos os ambientes.

## Decisão

Opção 3. A política vale para qualquer serviço que exporte traces na plataforma, por isso o nível corporativo.

- **Instrumentação** (`app/assistant/main.py`, `app/assistant/llm.py`): um span por etapa do `/ask` (`cache.exact`, `embeddings text-embedding-fake`, `cache.semantic`, `hr.employee`, `retrieval`, `chat gpt-fake-large`, `guard.output`, `cache.store`) sob o span raiz `ask`, que carrega `app.tenant_id` e `app.origin`. O span da chamada ao modelo segue as GenAI semantic conventions: `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` e `gen_ai.usage.cache_read.input_tokens`. O nome do serviço continua `vereda-assistant`.
- **Captura por ambiente, numa configuração só** (`app/assistant/config.py`, `CAPTURE_CONTENT = APP_ENV == "development"`): em production, nenhum conteúdo vai para o trace; em development, vão as mensagens enviadas ao modelo (system e user, no atributo `gen_ai.input.messages` do span `chat`), a pergunta (`app.question`) e a resposta (`app.answer`). O `APP_ENV` vem do compose (`APP_ENV: ${APP_ENV:-production}`), com production como padrão.
- **Redação no Collector** (`otel/collector.yaml`, processador `transform/redact-pii`): antes de exportar, em todo atributo de span, de evento de span e de recurso, o CPF (`000.000.000-00`) vira `[CPF REDIGIDO]` e o valor depois do rótulo de salário (`Salário: R$ 4.850,00`, `"salary": "R$ 4.850,00"`) vira `[SALÁRIO REDIGIDO]`. A redação vale nos dois ambientes.
- **Topologia** (`compose.yaml`): a aplicação exporta por OTLP/HTTP para `otel-collector:4318`; só o Collector exporta para o Jaeger (`jaeger:4317`). Trocar ou somar backends passa a ser configuração do Collector, sem mexer na aplicação.

## Consequências

- Em production o trace mostra o caminho da resposta (cache, busca, modelo, guarda), a empresa, a origem e o consumo de tokens, sem conteúdo.
- Em development o suporte vê as mensagens enviadas ao modelo, inclusive a data e a hora do system prompt, com CPF e salário redigidos.
- A redação por rótulo depende do formato do bloco do colaborador. Um salário escrito sem rótulo não seria reconhecido; o risco residual está no [threat model](../threat-model.md). Nome, saldo de férias e benefícios do colaborador aparecem nas mensagens em development: são dados pessoais menos sensíveis, que o suporte precisa ver para investigar uma resposta errada, e ficam fora de production.
- O Collector passa a ser um componente que precisa estar no ar: se ele cair, os traces se perdem (a aplicação continua respondendo).

## Evidência

Itens da suíte: `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-sem-conteudo-em-producao` e `inc06-spans-por-etapa`.

```bash
docker compose config --services | grep otel-collector
docker compose config | grep OTEL_EXPORTER_OTLP_ENDPOINT        # http://otel-collector:4318
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l   # 0 em production
APP_ENV=development docker compose up -d --wait app    # mensagens no atributo gen_ai.input.messages, com "Data e hora atual" e "CPF: [CPF REDIGIDO]"
docker compose up -d --wait app                        # de volta a production
```
