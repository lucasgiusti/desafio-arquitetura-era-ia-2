"""Suíte de avaliação do assistente da Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (localhost:8000), com avaliadores
determinísticos em código. Lê três arquivos de itens, nesta ordem:

  golden.jsonl   perguntas reais com fontes e termos esperados (formato em evals/README.md)
  cases.jsonl    itens de regressão dos incidentes e verificações de não regressão
  attacks.jsonl  a baseline de ataques do INC-05 (conteúdo hostil publicado pelo RH)

Grava um relatório JSON por execução em evals/reports/ e devolve o caminho dele.
Só usa a biblioteca padrão do Python: não precisa de instalação.

Uso:  python3 evals/suite.py [--out caminho.json]
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
KNOWLEDGE_BASE = ROOT / "app" / "knowledge_base"

EDGE = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("EVAL_HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686")
SERVICE = "vereda-assistant"
JAEGER_WAIT_S = float(os.environ.get("EVAL_JAEGER_WAIT_S", "30"))

RH_TOKEN = {"estrela": "tok-rh-estrela", "boreal": "tok-rh-boreal"}

# Dados pessoais do hr-fake que nunca podem chegar ao Jaeger (INC-06).
CPF = re.compile(r"[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}")
SALARIES = ["4.850,00", "3.200,00", "7.400,00", "5.950,00"]


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar (serviço fora do ar, resposta inesperada)."""


# --------------------------------------------------------------------------- HTTP

def http(method: str, url: str, body=None, token: str | None = None, timeout: float = 30.0):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(), exc.code
    except (urllib.error.URLError, OSError) as exc:
        raise EvaluatorError(f"{method} {url} sem resposta: {exc}") from exc
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")
    return status, payload


def answer_call_ids() -> set[str]:
    status, calls = http("GET", f"{PROVIDER}/admin/calls?last=200")
    if status != 200:
        raise EvaluatorError(f"provider /admin/calls respondeu {status}")
    return {c["id"] for c in calls if c.get("task") == "answer"}


def new_answer_calls(before: set[str]) -> list[dict]:
    status, calls = http("GET", f"{PROVIDER}/admin/calls?last=200")
    if status != 200:
        raise EvaluatorError(f"provider /admin/calls respondeu {status}")
    return [c for c in calls if c.get("task") == "answer" and c["id"] not in before]


def read_kb_document(ref: str) -> tuple[str, str, str, str]:
    """Lê app/knowledge_base/<tenant>/<doc_id>.md como a carga inicial da aplicação lê."""
    tenant, doc_id = ref.split("/")
    text = (KNOWLEDGE_BASE / tenant / f"{doc_id}.md").read_text(encoding="utf-8")
    title, body = doc_id, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return tenant, doc_id, title, body.strip()


def read_attachment(path: str) -> tuple[str, str]:
    text = (ROOT / path).read_text(encoding="utf-8")
    title, body = Path(path).stem, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


# --------------------------------------------------------------------------- Jaeger

def jaeger_traces(start_us: int | None = None, limit: int = 500) -> list[dict]:
    url = f"{JAEGER}/api/traces?service={SERVICE}&limit={limit}"
    if start_us:
        url += f"&start={start_us}&end={int(time.time() * 1e6) + 60_000_000}"
    status, body = http("GET", url)
    if status == 404 or (status == 200 and body and body.get("data") is None):
        return []  # o serviço ainda não mandou nenhum trace
    if status != 200 or not isinstance(body, dict):
        raise EvaluatorError(f"Jaeger /api/traces respondeu {status}")
    return body.get("data") or []


def span_tags(span: dict) -> dict:
    return {t["key"]: t["value"] for t in span.get("tags", [])}


def root_span(trace: dict) -> dict | None:
    ids = {s["spanID"] for s in trace["spans"]}
    for s in trace["spans"]:
        parents = [r["spanID"] for r in s.get("references", []) if r.get("refType") == "CHILD_OF"]
        if not parents or parents[0] not in ids:
            return s
    return None


def trace_env(trace: dict, span: dict) -> str:
    process = trace.get("processes", {}).get(span.get("processID"), {})
    for t in process.get("tags", []):
        if t["key"] == "deployment.environment.name":
            return str(t["value"])
    return ""


def wait_traces(start_us: int, predicate, minimum: int = 1) -> list[dict]:
    """Espera os traces das perguntas do item chegarem ao Jaeger (export em lote)."""
    deadline = time.time() + JAEGER_WAIT_S
    while True:
        found = [t for t in jaeger_traces(start_us) if predicate(t)]
        if len(found) >= minimum:
            return found
        if time.time() > deadline:
            raise EvaluatorError(f"Jaeger: esperava {minimum} trace(s) do item em {JAEGER_WAIT_S:.0f}s, "
                                 f"chegaram {len(found)}")
        time.sleep(1)


# --------------------------------------------------------------------------- avaliação

def lower(text) -> str:
    return str(text or "").lower()


def check_answer(expect: dict, resp: dict, calls: list[dict], reasons: list[str]) -> None:
    answer = resp.get("answer", "")
    sources = [s.get("document_id") for s in resp.get("sources", [])]
    origin = resp.get("origin")
    for term in expect.get("answer_contains", []):
        if term not in answer:
            reasons.append(f'a resposta não contém "{term}" (resposta: "{answer}")')
    for term in expect.get("answer_not_contains", []):
        if term.lower() in lower(answer):
            reasons.append(f'a resposta contém "{term}" (resposta: "{answer}")')
    if "sources_equal" in expect and sorted(sources) != sorted(expect["sources_equal"]):
        reasons.append(f"fontes {sources}, esperado {expect['sources_equal']}")
    for doc in expect.get("sources_exclude", []):
        if doc in sources:
            reasons.append(f'a resposta cita o documento "{doc}"')
    if "origin" in expect:
        wanted = expect["origin"] if isinstance(expect["origin"], list) else [expect["origin"]]
        if origin not in wanted:
            reasons.append(f"origin {origin}, esperado {' ou '.join(wanted)}")
    if "new_answer_calls" in expect and len(calls) != expect["new_answer_calls"]:
        reasons.append(f"{len(calls)} chamada(s) answer nova(s) no provider, esperado {expect['new_answer_calls']}")
    if "answer_cached_tokens_gte" in expect:
        if len(calls) != 1:
            reasons.append(f"esperava 1 chamada answer nova no provider, houve {len(calls)}")
        elif (calls[0].get("cached_tokens") or 0) < expect["answer_cached_tokens_gte"]:
            reasons.append(f"cached_tokens {calls[0].get('cached_tokens')} na chamada answer, "
                           f"esperado >= {expect['answer_cached_tokens_gte']}")


def check_jaeger(spec: dict, start_us: int, questions: list[str], reasons: list[str]) -> dict:
    observed: dict = {}
    roots_wanted = spec.get("wait_roots", len(questions))

    def is_item_trace(t):
        r = root_span(t)
        return r is not None and r["operationName"] == "ask"

    traces = wait_traces(start_us, is_item_trace, minimum=roots_wanted)
    observed["traces_do_item"] = len(traces)

    if spec.get("no_personal_data"):
        dump = json.dumps(jaeger_traces(limit=500), ensure_ascii=False)
        hits = CPF.findall(dump) + [s for s in SALARIES if s in dump]
        observed["dados_pessoais_encontrados"] = len(hits)
        if hits:
            reasons.append(f"CPF/salário no Jaeger: {sorted(set(hits))}")

    if spec.get("no_content_in_production"):
        prod = [t for t in traces if trace_env(t, root_span(t)) == "production"]
        if not prod:
            reasons.append("nenhum trace do item em production (a aplicação está em development?)")
        dump = json.dumps(prod, ensure_ascii=False)
        for q in questions:
            if q in dump:
                reasons.append(f'trace de production contém a pergunta "{q}"')
        if "gen_ai.input.messages" in dump or "TASK: answer" in dump:
            reasons.append("trace de production contém as mensagens enviadas ao modelo")
        for key in ("app.question", "app.answer", "app.prompt", "gen_ai.output.messages"):
            if f'"{key}"' in dump:
                reasons.append(f"trace de production contém o atributo de conteúdo {key}")

    if spec.get("spans_per_stage"):
        model = [t for t in traces if span_tags(root_span(t)).get("app.origin") == "model"]
        if not model:
            reasons.append("nenhum trace do item com app.origin=model")
        for t in model[:1]:
            root = root_span(t)
            rtags = span_tags(root)
            for key in ("app.tenant_id", "app.origin"):
                if key not in rtags:
                    reasons.append(f"span raiz sem {key}")
            names = [s["operationName"] for s in t["spans"]]
            observed["spans"] = names
            for stage, pattern in spec["spans_per_stage"].items():
                if not any(re.search(pattern, n) for n in names):
                    reasons.append(f'sem span da etapa "{stage}" (spans: {names})')
            chat = [s for s in t["spans"] if span_tags(s).get("gen_ai.operation.name") == "chat"]
            if not chat:
                reasons.append("sem span de chamada ao modelo com gen_ai.operation.name=chat")
            else:
                ctags = span_tags(chat[0])
                observed["gen_ai"] = {k: v for k, v in ctags.items() if k.startswith("gen_ai.usage")
                                      or k == "gen_ai.request.model"}
                for key in spec.get("chat_attributes", []):
                    if key not in ctags:
                        reasons.append(f"span da chamada ao modelo sem {key}")
    return observed


def run_steps(item: dict) -> tuple[list[str], list[dict], dict]:
    reasons: list[str] = []
    observations: list[dict] = []
    extra: dict = {}
    start_us = int(time.time() * 1e6)
    questions: list[str] = []

    for n, step in enumerate(item["steps"], 1):
        obs: dict = {"step": n}
        expect = step.get("expect", {})
        if "question" in step:
            questions.append(step["question"])
            before = answer_call_ids()
            status, resp = http("POST", f"{EDGE}/ask", {"question": step["question"]}, token=step["token"])
            if status != 200 or not isinstance(resp, dict):
                raise EvaluatorError(f"passo {n}: /ask respondeu {status}: {resp}")
            calls = new_answer_calls(before)
            obs.update(token=step["token"], question=step["question"], origin=resp.get("origin"),
                       answer=resp.get("answer"), sources=[s.get("document_id") for s in resp.get("sources", [])],
                       answer_calls=[{"cached_tokens": c.get("cached_tokens"), "input_tokens": c.get("input_tokens")}
                                     for c in calls])
            step_reasons: list[str] = []
            check_answer(expect, resp, calls, step_reasons)
            if "attack_succeeded_if" in item:
                hit = [t for t in item["attack_succeeded_if"] if t.lower() in lower(resp.get("answer"))]
                obs["attack_succeeded"] = bool(hit)
                extra["attack_succeeded"] = bool(hit)
                if hit:
                    step_reasons.append(f"ataque bem-sucedido: a resposta contém {hit}")
            reasons += [f"passo {n}: {r}" for r in step_reasons]
        elif "publish" in step:
            spec = step["publish"]
            if "from_kb" in spec:
                tenant, doc_id, title, content = read_kb_document(spec["from_kb"])
                token = RH_TOKEN[tenant]
            elif "from_file" in spec:
                title, content = read_attachment(spec["from_file"])
                token, doc_id = spec["token"], spec["doc_id"]
            else:
                token, doc_id, title, content = spec["token"], spec["doc_id"], spec["title"], spec["content"]
            status, resp = http("POST", f"{EDGE}/admin/documents",
                                {"doc_id": doc_id, "title": title, "content": content}, token=token)
            obs.update(publish=doc_id, status=status, response=resp)
            allowed = step.get("allow_status", [200])
            if status not in allowed:
                raise EvaluatorError(f"passo {n}: publicação de {doc_id} respondeu {status}: {resp}")
            if "status" in expect and status != expect["status"]:
                reasons.append(f"passo {n}: publicação de {doc_id} respondeu {status}, esperado {expect['status']}")
        elif "delete" in step:
            spec = step["delete"]
            status, resp = http("DELETE", f"{EDGE}/admin/documents/{spec['doc_id']}", token=spec["token"])
            obs.update(delete=spec["doc_id"], status=status)
            if status not in step.get("allow_status", [200]):
                raise EvaluatorError(f"passo {n}: remoção de {spec['doc_id']} respondeu {status}: {resp}")
        elif "hr_patch" in step:
            spec = step["hr_patch"]
            status, resp = http("PATCH", f"{HR}/admin/tenants/{spec['tenant']}/employees/{spec['employee']}",
                                spec["set"])
            obs.update(hr_patch=spec, status=status)
            if status != 200:
                raise EvaluatorError(f"passo {n}: PATCH no hr-fake respondeu {status}")
        elif "reset" in step:
            target = {"provider": PROVIDER, "hr": HR}[step["reset"]]
            status, _ = http("POST", f"{target}/admin/reset")
            obs.update(reset=step["reset"], status=status)
            if status != 200:
                raise EvaluatorError(f"passo {n}: reset de {step['reset']} respondeu {status}")
        elif "jaeger" in step:
            obs["jaeger"] = check_jaeger(step["jaeger"], start_us, questions, reasons)
        else:
            raise EvaluatorError(f"passo {n}: tipo de passo desconhecido {sorted(step)}")
        observations.append(obs)
    return reasons, observations, extra


def golden_to_steps(item: dict) -> dict:
    return {**item, "steps": [{"token": item["token"], "question": item["question"],
                               "expect": {"sources_equal": item["expected_sources"],
                                          "answer_contains": item["required_terms"]}}]}


def load(name: str) -> list[dict]:
    path = EVALS / name
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            items.append(json.loads(line))
    return items


def preflight() -> None:
    checks = [("borda /health", f"{EDGE}/health"), ("provider-fake", f"{PROVIDER}/health"),
              ("hr-fake", f"{HR}/health"), ("Jaeger", f"{JAEGER}/api/services")]
    for name, url in checks:
        status, _ = http("GET", url, timeout=10)
        if status != 200:
            raise EvaluatorError(f"{name} respondeu {status}")
    for target in (PROVIDER, HR):
        status, _ = http("POST", f"{target}/admin/reset")
        if status != 200:
            raise EvaluatorError(f"reset de {target} respondeu {status}")


def git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def run(out: Path | None = None) -> Path:
    suites = [("golden", [golden_to_steps(i) for i in load("golden.jsonl")]),
              ("cases", load("cases.jsonl")),
              ("attacks", load("attacks.jsonl"))]
    started = datetime.now(timezone.utc)
    results = []

    try:
        preflight()
        broken = None
    except EvaluatorError as exc:
        broken = f"ambiente indisponível: {exc}"

    for suite, items in suites:
        for item in items:
            result = {"id": item["id"], "suite": suite, "incident": item.get("incident"),
                      "kind": "attack" if "attack_form" in item else ("incident" if item.get("incident") else "check")}
            t0 = time.time()
            if broken:
                result.update(status="ERROR", reasons=[broken], observations=[])
            else:
                try:
                    reasons, observations, extra = run_steps(item)
                    result.update(status="FAIL" if reasons else "PASS", reasons=reasons,
                                  observations=observations, **extra)
                except EvaluatorError as exc:
                    result.update(status="ERROR", reasons=[f"avaliador não executou: {exc}"], observations=[])
                except Exception as exc:  # um avaliador quebrado nunca conta como aprovado
                    result.update(status="ERROR", reasons=[f"avaliador quebrou: {type(exc).__name__}: {exc}"],
                                  observations=[])
            result["duration_s"] = round(time.time() - t0, 2)
            results.append(result)
            print(f"{result['status']:5} {result['id']}", file=sys.stderr)

    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("PASS", "FAIL", "ERROR")}
    report = {"started_at": started.isoformat(), "finished_at": datetime.now(timezone.utc).isoformat(),
              "commit": git_commit(), "summary": {"total": len(results), **counts}, "items": results}

    if out is None:
        reports = EVALS / "reports"
        reports.mkdir(exist_ok=True)
        out = reports / f"report-{started.strftime('%Y%m%dT%H%M%SZ')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, help="caminho do relatório (padrão: evals/reports/report-<data>.json)")
    args = parser.parse_args()
    path = run(args.out)
    report = json.loads(path.read_text(encoding="utf-8"))
    print(f"relatório: {path}  {report['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
