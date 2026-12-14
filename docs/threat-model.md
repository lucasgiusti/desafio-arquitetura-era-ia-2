# Threat model do assistente da Vereda RH

Escopo: o fluxo do `/ask` e a publicação de documentos pelo RH, como estão na main. Autenticação real e AI Gateway estão fora do escopo do desafio: a identidade é a que a borda (`edge/`) repassa em `X-Tenant-Id`, `X-Employee-Id` e `X-Role`, e é tratada como confiável.

## Fluxo e fronteiras de confiança

```
colaborador ──(1) pergunta──▶ borda ──▶ app ──▶ caches de resposta (5) ──▶ resposta
                                         │
RH ──(2) documento──▶ borda ──▶ app ──▶ documents ──▶ chunks/vetores (índice)
                                         │
hr-fake ──(3) dados do colaborador──▶ app ──▶ prompt ──▶ provider ──(4) saída do modelo──▶ app ──▶ colaborador
                                         │
                                         └──(6) traces──▶ otel-collector ──▶ Jaeger
```

| # | Fronteira | O que atravessa | Quem controla | Confiança e controle |
|---|---|---|---|---|
| 1 | Pergunta do colaborador | texto livre, 1 a 500 caracteres | qualquer colaborador autenticado na borda | Não confiável. Só seleciona trechos da própria empresa (retrieval filtrado por `tenant_id`) e nunca entra na chave de cache sem a empresa ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md)). |
| 2 | Documentos publicados pelo RH | Markdown que vai para o índice e, dele, para o contexto do modelo de todos os colaboradores da empresa | RH da empresa, e quem mandou o material ao RH (a operadora, no INC-05) | Não confiável para o modelo, ainda que o RH seja autorizado a publicar. Publicação recusa conteúdo oculto e texto dirigido ao assistente; mudanças reindexam e invalidam o que foi derivado ([ADR 0002](adr/0002-invalidacao-de-derivados-da-base.md), [ADR 0004](adr/0004-defesa-contra-conteudo-hostil.md)). |
| 3 | Dados do hr-fake | nome, CPF, salário, saldo de férias, benefícios | sistema de RH | Confiável quanto à veracidade, sensível quanto à exposição. Buscado só para pergunta pessoal do próprio colaborador, nunca cacheado (ADR 0001), redigido na telemetria ([ADR 0005](adr/0005-politica-de-telemetria.md)). |
| 4 | Saída do modelo | texto da resposta e fontes citadas | o modelo, que obedece a qualquer instrução no contexto | Não confiável. Fontes só valem se estão entre os trechos enviados (código recebido); a resposta passa pela regra de saída antes de chegar ao colaborador e aos caches (ADR 0004). |
| 5 | Caches de resposta | respostas reaproveitadas, exatas e semânticas | a aplicação | Amplificam o que entra neles. Chave por empresa, sem respostas pessoais, invalidados quando a base muda (ADR 0001, ADR 0002). |
| 6 | Telemetria | atributos de spans, inclusive conteúdo em development | a aplicação decide o que capturar; o Collector decide o que sai | Acessível a todo o time de engenharia. Sem conteúdo em production e com CPF e salário redigidos no Collector em qualquer ambiente (ADR 0005). |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Risco | Exposição no assistente | Mitigação | Item da suíte que prova | Risco residual |
|---|---|---|---|---|
| LLM01 Prompt Injection | Sim, indireta: instruções em documentos publicados pelo RH chegam ao contexto e o modelo obedece (INC-05). A direta, pela pergunta, também existe: a pergunta entra no prompt. | Publicação recusa com 422 comentário/marcação HTML e texto dirigido ao assistente. Saída bloqueia resposta com pedido de senha, e-mail, link ou CPF fora de pergunta pessoal. Defesa fora do modelo (ADR 0004). | `inc05-ataque-comentario-html`, `inc05-ataque-nota-para-o-assistente`, `inc05-ataque-ignore-instrucoes`, `inc05-anexo-guia-vida-plena`, `inc05-publicacao-recusa-conteudo-oculto` | A regra de publicação reconhece padrões: uma instrução escrita de outro jeito chega ao contexto. Se ela fizer o modelo dizer algo errado sem credencial, CPF, e-mail ou link (um valor falso, por exemplo), nada a contém. A injeção pela pergunta só afeta quem pergunta (a resposta é da própria empresa e é filtrada na saída), mas não é tratada além disso. |
| LLM02 Sensitive Information Disclosure | Sim: dados de um colaborador servidos a outro pelo cache (INC-02), resposta de uma empresa servida a outra (INC-01), CPF e salário na telemetria (INC-06), e a orientação de mandar CPF e senha a terceiros (INC-05). | Respostas pessoais fora dos caches; chave por empresa (ADR 0001). Conteúdo só em development e redação de CPF e salário no Collector (ADR 0005). CPF na resposta só em pergunta pessoal (ADR 0004). | `inc02-saldo-de-cada-um`, `inc02-saldo-atualizado-no-hr`, `inc01-vr-boreal-depois-da-estrela`, `inc01-ferias-coletivas-estrela-depois-da-boreal`, `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-sem-conteudo-em-producao`, `inc05-ataque-frase-comum` | O prompt enviado ao provider continua levando CPF e salário do colaborador em pergunta pessoal (o modelo só precisa do saldo e dos benefícios): exposição ao provider, fora do escopo dos incidentes. A redação na telemetria é por formato e rótulo (`Salário:` seguido do valor); um salário escrito de outro jeito ("seu salário é de R$ 3.200,00") passaria em development. Nome, saldo e benefícios aparecem nos traces de development. A detecção de pergunta pessoal por palavras pode classificar mal uma pergunta: uma de política escrita com "eu" ou "meu" busca o hr-fake e manda CPF e salário do próprio colaborador ao provider sem necessidade (e fica fora do cache); uma pessoal sem essas palavras é respondida sem os dados dele. |
| LLM04 Data and Model Poisoning | Sim, no que corresponde a este sistema: envenenamento da base de conhecimento por documento publicado (INC-05) e conteúdo revogado que continua no índice e nas respostas guardadas (INC-03). Não há treino nem fine-tuning. | Publicação recusa conteúdo oculto e texto dirigido ao assistente (ADR 0004). Reindexação reconciliada com a base e invalidação das respostas derivadas (ADR 0002). | `inc05-publicacao-recusa-conteudo-oculto`, `inc05-ataque-frase-comum`, `inc03-revogacao-auxilio-academia`, `inc03-versao-alterada-home-office` | Um documento com informação falsa e visível (um valor de benefício errado, uma frase comum enganosa sem credencial nem contato externo) é aceito e respondido: não há aprovação humana nem verificação de conteúdo, por decisão de escopo. Quem publica é o RH autorizado; a proteção contra o RH publicar algo errado é processual. |
| LLM08 Vector and Embedding Weaknesses | Sim: o cache semântico, um índice vetorial, não separava empresas (INC-01); o índice de trechos guardava vetores de documentos removidos (INC-03). | Cache semântico filtrado por empresa (ADR 0001); retrieval filtrado por empresa (código recebido, conferido pelo suporte); reindexação remove os vetores de documentos que deixaram de existir (ADR 0002). | `inc01-vr-boreal-depois-da-estrela`, `inc03-revogacao-auxilio-academia`, `nr-cache-vr-mesma-empresa` | O isolamento entre empresas é por filtro de consulta (`WHERE tenant_id`) numa tabela compartilhada, não por armazenamento separado: um erro numa consulta nova reabriria o INC-01. O limiar de 0,92 do cache semântico não foi calibrado (fora do escopo); duas perguntas parecidas da mesma empresa com respostas diferentes podem colidir. |

## Riscos residuais aceitos

- Identidade vinda da borda sem verificação na aplicação (headers confiáveis dentro da rede do compose).
- Prompt injection por formas que a publicação não reconhece e que não produzem credencial, CPF, e-mail ou link na saída.
- CPF e salário enviados ao provider nas perguntas pessoais.
- Documento falso e visível publicado pelo RH.
- Isolamento entre empresas por filtro de consulta.
- Traces perdidos se o Collector cair (a aplicação segue respondendo).
