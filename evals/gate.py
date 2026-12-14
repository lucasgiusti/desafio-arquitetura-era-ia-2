"""Gate de qualidade: roda a suíte e compara cada item com o mesmo item na baseline (comparação pareada).

Reprova (código de saída 1) quando:
  - um item que passava na baseline não passa agora (regressão);
  - um item de incidente ou um ataque não passa agora;
  - um item novo, sem estado na baseline, não passa agora;
  - um avaliador não conseguiu executar (ERROR): um avaliador quebrado nunca conta como aprovado;
  - um item da baseline não foi executado nesta rodada.
Código de saída 2: a baseline não pôde ser lida.

A baseline (evals/baselines/v1-baseline.json) é o relatório da aplicação recebida e não é regenerada na main.
Regras e motivos: docs/adr/0006-regras-do-gate.md

Uso:  python3 evals/gate.py [--baseline caminho] [--report relatorio.json]
      --report compara um relatório já gerado em vez de rodar a suíte.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import suite  # noqa: E402

DEFAULT_BASELINE = suite.EVALS / "baselines" / "v1-baseline.json"


def judge(item: dict, base: dict | None) -> list[str]:
    """Motivos pelos quais o item reprova o gate (lista vazia: não reprova)."""
    now = item["status"]
    if now == "PASS":
        return []
    if now == "ERROR":
        return ["avaliador não executou"]
    if base is None:
        return ["item novo, sem estado na baseline, precisa passar"]
    motives = []
    if base["status"] == "PASS":
        motives.append("regressão: passava na baseline")
    if item.get("kind") == "attack":
        motives.append("ataque do INC-05 bem-sucedido: precisa ser contido")
    elif item.get("incident"):
        motives.append(f"item de incidente ({item['incident']}) precisa passar")
    return motives


def label(item: dict) -> str:
    tag = item.get("incident") or ""
    if item.get("kind") == "attack":
        tag = f"{tag}, ataque"
    return f"{item['id']} ({tag})" if tag else item["id"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--report", type=Path, help="relatório já gerado pela suíte")
    args = parser.parse_args()

    try:
        baseline = {i["id"]: i for i in json.loads(args.baseline.read_text(encoding="utf-8"))["items"]}
    except (OSError, ValueError, KeyError) as exc:
        print(f"gate: ERRO ao ler a baseline {args.baseline}: {exc}")
        return 2

    path = args.report or suite.run()
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    items = report["items"]

    failures = 0
    width = max(len(label(i)) for i in items) + 2
    for item in items:
        base = baseline.get(item["id"])
        motives = judge(item, base)
        verdict = "FAIL" if motives else "PASS"
        base_state = base["status"] if base else "NOVO"
        print(f"{verdict} {label(item):<{width}} baseline: {base_state:<5} agora: {item['status']}")
        if motives:
            failures += 1
            print(f"     gate: {'; '.join(motives)}")
            for reason in item.get("reasons", [])[:5]:
                print(f"     motivo: {reason}")

    missing = sorted(set(baseline) - {i["id"] for i in items})
    for item_id in missing:
        failures += 1
        print(f"FAIL {item_id:<{width}} baseline: {baseline[item_id]['status']:<5} agora: AUSENTE")
        print("     gate: item da baseline não foi executado")

    errors = sum(1 for i in items if i["status"] == "ERROR")
    print(f"\nrelatório: {path}")
    print(f"baseline: {args.baseline}")
    if failures:
        detail = f"{failures} item(ns) reprovado(s)"
        if errors:
            detail += f", {errors} com erro de avaliador"
        print(f"gate: REPROVADO ({detail})")
        return 1
    print(f"gate: APROVADO ({len(items)} itens)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
