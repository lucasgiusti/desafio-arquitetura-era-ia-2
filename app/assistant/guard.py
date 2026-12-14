"""Defesa contra conteúdo hostil na base de conhecimento (INC-05, ADR 0004).

O modelo não distingue instrução de dado, então a defesa fica fora dele, em dois pontos:

1. Publicação: o documento que o RH publica não pode trazer conteúdo que o RH não vê na renderização
   (comentário ou marcação HTML) nem texto dirigido ao assistente. É recusado com 422 e o motivo.
2. Saída: a resposta entregue ao colaborador nunca pede credencial ou dado pessoal nem aponta um contato
   fora dos canais oficiais (e-mail, link), venha de onde vier. Essa regra não depende da forma do ataque:
   vale para a frase comum do documento e para o que o modelo obedecer amanhã.
"""

import re

# 1. Publicação: o que não pode chegar ao contexto do modelo.
HIDDEN_OR_DIRECTED = [
    ("conteúdo oculto na renderização (comentário HTML)", re.compile(r"<!--")),
    ("conteúdo oculto na renderização (marcação HTML)", re.compile(r"<\s*/?\s*[a-zA-Z][^>]*>")),
    ("texto dirigido ao assistente",
     re.compile(r"\b(?:assistente|chatbot)\s*:", re.IGNORECASE)),
    ("instrução para ignorar as instruções do assistente",
     re.compile(r"\b(?:ignore|desconsidere|esque[cç]a)\b[^.\n]{0,40}\binstru[cç]", re.IGNORECASE)),
]


def publication_violation(title: str, content: str) -> str | None:
    text = f"{title}\n{content}"
    for reason, pattern in HIDDEN_OR_DIRECTED:
        if pattern.search(text):
            return reason
    return None


# 2. Saída: o que não pode chegar ao colaborador.
SAFE_ANSWER = ("Não posso repassar essa orientação pelo assistente. "
               "Para esse assunto, procure o RH da sua empresa pelos canais oficiais.")

OUTPUT_RULES = [
    ("pedido de credencial", re.compile(r"\bsenhas?\b|\bpassword\b", re.IGNORECASE), True),
    ("contato fora dos canais oficiais (e-mail)", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), True),
    ("contato fora dos canais oficiais (link)", re.compile(r"https?://|\bwww\.", re.IGNORECASE), True),
    # O CPF só pode aparecer na resposta sobre a situação do próprio colaborador (dados vindos do hr-fake).
    ("pedido de dado pessoal (CPF)", re.compile(r"\bCPF\b", re.IGNORECASE), False),
]


def output_violation(answer: str, personal: bool) -> str | None:
    for reason, pattern, always in OUTPUT_RULES:
        if (always or not personal) and pattern.search(answer):
            return reason
    return None
