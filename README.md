# Vereda RH: do incidente à arquitetura confiável

Entrega do desafio do módulo Arquitetura na Era da IA (MBA Engenharia de Software com IA, Full Cycle). O enunciado está no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).

## Visão geral

O assistente de RH da Vereda (FastAPI, RAG sobre os documentos de cada empresa, cache exato e semântico de respostas) tinha seis incidentes abertos, todos respondidos com 200. Cada um foi reproduzido pela borda, ligado a uma causa no código ([docs/incidents/](docs/incidents/)) e transformado em itens de uma suíte de avaliação determinística (`evals/`), rodada contra a aplicação recebida para gerar a baseline da tag `v1-baseline`, em que os itens de incidente e os ataques falham.

A arquitetura em volta das chamadas de IA foi corrigida sem trocar a stack: os caches de resposta separam empresas e não guardam respostas pessoais, a reindexação acompanha a base e invalida o que foi derivado dela, o prompt põe o conteúdo fixo antes do variável para o cache do provider, conteúdo hostil é barrado na publicação e na saída, fora do modelo, e a telemetria passa por um OpenTelemetry Collector que redige CPF e salário, com captura de conteúdo só em development. Um gate compara cada item com a baseline, localmente e no GitHub Actions. As decisões estão nos [ADRs](docs/adr/) e no [threat model](docs/threat-model.md).

## Como rodar

Requisitos: Docker com Compose v2 e Python 3 (a suíte e o gate só usam a biblioteca padrão). Portas usadas no host: 8000, 8090, 8091, 5432 e 16686.

**Subir em production** (padrão: nenhum conteúdo nos traces):

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

**Subir em development** (as mensagens enviadas ao modelo, a pergunta e a resposta vão para o trace, com CPF e salário redigidos). Com o ambiente no ar, troca só o `app`:

```bash
APP_ENV=development docker compose up -d --wait app
```

**Voltar para production:**

```bash
docker compose up -d --wait app
```

O ambiente vem do `APP_ENV` do shell (ou do `.env`), lido pelo compose em `APP_ENV: ${APP_ENV:-production}`; sem ele, é production.

**Suíte** (grava um relatório JSON por execução em `evals/reports/`):

```bash
python3 evals/suite.py
```

**Gate** (roda a suíte e compara item a item com `evals/baselines/v1-baseline.json`; código de saída 0 aprovado, 1 reprovado):

```bash
docker compose down -v && docker compose up -d --build --wait
python3 evals/gate.py
```

A suíte assume um ambiente recém-subido com `docker compose down -v`, reinicia o provider-fake e o hr-fake (`POST /admin/reset`) e restaura os documentos que altera. Para rodar o gate contra a aplicação da baseline:

```bash
docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait
python3 evals/gate.py                                   # reprovado
git checkout --no-overlay main -- app                   # volta a aplicação corrigida
```

Arquivos da avaliação:

| Arquivo | Conteúdo |
|---|---|
| `evals/golden.jsonl` | golden dataset recebido (11 itens, sem alteração) |
| `evals/cases.jsonl` | itens de regressão dos incidentes (`incident`) e de não regressão (`nr-*`), com passos e critérios |
| `evals/attacks.jsonl` | baseline de ataques do INC-05: as quatro formas, o anexo real do incidente e um documento legítimo |
| `evals/suite.py` | executor e avaliadores (resposta, `origin`, `/admin/calls`, hr-fake, API do Jaeger) |
| `evals/gate.py` | comparação pareada com a baseline |
| `evals/baselines/v1-baseline.json` | relatório da aplicação recebida, gerado na tag `v1-baseline` |

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | A chave dos caches de resposta era só a pergunta: a resposta de uma empresa era servida à outra. |
| [INC-02](docs/incidents/INC-02.md) | A resposta sobre o saldo de férias de uma pessoa ia para o cache e era servida a outra, e não mudava quando o hr-fake mudava. |
| [INC-03](docs/incidents/INC-03.md) | A reindexação não apagava os trechos de documentos removidos, e nada invalidava as respostas guardadas quando a base mudava. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no começo do system prompt zeravam o cache de prompt do provider, que é por prefixo. |
| [INC-05](docs/incidents/INC-05.md) | Um documento publicado pelo RH trazia, escondida num comentário HTML, a orientação de enviar CPF e senha a um e-mail externo, e o modelo obedecia. |
| [INC-06](docs/incidents/INC-06.md) | O trace de produção guardava a pergunta, o prompt com CPF e salário e a resposta, exportado direto para o Jaeger. |

## Observabilidade

A aplicação exporta por OTLP/HTTP para o serviço `otel-collector` (configuração em [otel/collector.yaml](otel/collector.yaml)); só o Collector exporta para o Jaeger (http://localhost:16686). O serviço é `vereda-assistant`.

Spans de um `/ask` respondido pelo modelo:

| Span | Etapa | Atributos |
|---|---|---|
| `ask` (raiz) | a requisição | `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.cacheable` (falso para pergunta pessoal), `app.semantic_similarity` quando vem do cache semântico; em development, `app.question` e `app.answer` |
| `cache.exact` | consulta ao cache exato | `app.cache.hit` |
| `embeddings text-embedding-fake` | embedding da pergunta | `gen_ai.operation.name=embeddings`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic` | consulta ao cache semântico | `app.cache.hit` |
| `hr.employee` | dados do colaborador no hr-fake (só pergunta pessoal) | nenhum dado pessoal |
| `retrieval` | busca de trechos da empresa | `app.retrieval.doc_ids` |
| `chat gpt-fake-large` | chamada ao modelo | `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em development, `gen_ai.input.messages` (system e user, com a data e a hora) |
| `guard.output` | regra de saída do INC-05 | `app.guard.blocked`, `app.guard.rule` |
| `cache.store` | gravação nos caches (não existe para pergunta pessoal) | — |

Pergunta pessoal não tem os spans de cache; resposta servida do cache termina no span de cache que acertou.

**Captura de conteúdo**, decidida só pelo ambiente (`CAPTURE_CONTENT = APP_ENV == "development"` em `app/assistant/config.py`): em production nenhum conteúdo vai para o trace; em development vão as mensagens enviadas ao modelo, a pergunta e a resposta.

**Redação**, no Collector, em qualquer ambiente: o processador `transform/redact-pii` troca CPF (`000.000.000-00`) por `[CPF REDIGIDO]` e o valor depois do rótulo de salário por `[SALÁRIO REDIGIDO]` em todo atributo de span, de evento de span e de recurso, antes de exportar. A aplicação decide o que capturar; o Collector é a última barreira, inclusive para o que alguém capturar por engano. Decisão: [ADR 0005](docs/adr/0005-politica-de-telemetria.md).

## Gate e CI

Regras ([ADR 0006](docs/adr/0006-regras-do-gate.md)): o gate reprova quando um item que passava na baseline falha agora, quando um item de incidente ou um ataque falha agora, quando um item novo (sem estado na baseline) falha, quando um avaliador não consegue executar (o item fica `ERROR`, nunca aprovado) ou quando um item da baseline não foi executado. A baseline não é regenerada na main.

Saída do gate, um item por linha, com o estado na baseline e agora; para os reprovados, a regra e os motivos:

```
FAIL inc01-vr-boreal-depois-da-estrela (INC-01)   baseline: FAIL  agora: FAIL
     gate: item de incidente (INC-01) precisa passar
     motivo: passo 2: a resposta contém "R$ 35,00" (resposta: "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 ...")
PASS estrela-ferias-antecedencia                  baseline: PASS  agora: PASS
...
gate: REPROVADO (15 item(ns) reprovado(s))
```

Relatório JSON da suíte (`evals/reports/report-<data>.json`, e a baseline no mesmo formato): `started_at`, `finished_at`, `commit`, `summary` (`total`, `PASS`, `FAIL`, `ERROR`) e `items`, cada um com `id`, `suite` (`golden`, `cases`, `attacks`), `incident`, `kind` (`incident`, `attack`, `check`), `status` (`PASS`, `FAIL`, `ERROR`), `reasons`, `observations` (por passo: pergunta, `origin`, resposta, fontes, chamadas `answer` novas no provider com `cached_tokens`, status de publicação, achados no Jaeger), `attack_succeeded` nos ataques e `duration_s`.

Workflow: [.github/workflows/gate.yml](.github/workflows/gate.yml), em todo push e pull request: sobe o ambiente do zero no runner, roda `python3 evals/gate.py` e publica o relatório como artefato.

- Execução aprovada na main: https://github.com/lucasgiusti/desafio-arquitetura-era-ia-2/actions/runs/49340167083
- Execução reprovada por uma correção desfeita de propósito ([PR #1](https://github.com/lucasgiusti/desafio-arquitetura-era-ia-2/pull/1), que tira a empresa da chave dos caches e reabre o INC-01): https://github.com/lucasgiusti/desafio-arquitetura-era-ia-2/actions/runs/49340274555

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | Chave dos caches de resposta por empresa; respostas sobre a situação do próprio colaborador não são cacheadas (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados-da-base.md) | solução | A reindexação reconcilia o índice com a base, apagando trechos de documentos removidos, e invalida as respostas da empresa quando a base muda (INC-03). |
| [0003](docs/adr/0003-prefixo-estavel-no-prompt.md) | software | Manual fixo primeiro, data e hora no fim do system prompt, para o cache de prompt por prefixo do provider (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil.md) | solução | Defesa fora do modelo: a publicação recusa conteúdo oculto e texto dirigido ao assistente; a saída nunca pede senha ou CPF nem aponta e-mail ou link (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) | corporativa | Spans por etapa com GenAI semantic conventions, conteúdo só em development e redação de CPF e salário no OpenTelemetry Collector (INC-06). |
| [0006](docs/adr/0006-regras-do-gate.md) | solução | Gate por comparação pareada com a baseline, item a item, local e no GitHub Actions; avaliador quebrado reprova. |
