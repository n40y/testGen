# ============================================================================
# src/testgen/report.py
# 
# Affiche le résultat des tests dans le terminal et l'enregistre en JSON.
# ============================================================================

import json
from dataclasses import asdict
from pathlib import Path

from testgen.extract import ExtractedFunction
from testgen.runner import ResultatTests


def report_print(function: ExtractedFunction, result: ResultatTests) -> None:
    """
    Displays the test results (passed / failed) in the terminal.
    """
    print(f"=== Report : {function.qualified_name} "
          f"({function.module}.py, lines {function.lineno}-{function.end_lineno}) ===")

    if result.expire:
        print("Maximum time limit exceeded: execution interrupted "
              "(infinite loop possible in a test or in the code).")
        return

    if not result.collecte_ok:
        print("The generated tests are not executable "
              "(syntax error, import error, or no tests).")
        print("Final lines of the pytest output:")
        print("\n".join(result.sortie.splitlines()[-15:]))
        return

    print(f"Tests : {result.tests_total} | succeed : {result.reussis} | "
          f"Failures : {result.echoues} | errors : {result.erreurs} | "
          f"Ignored : {result.ignores}")

    if result.couverture_fonction is not None:
        print(f"Function coverage : {result.couverture_fonction:.0f} %")
    if result.couverture is not None:
        print(f"File cover        : {result.couverture:.0f} %")

    problemes = [ligne for ligne in result.sortie.splitlines()
                 if ligne.startswith(("FAILED", "ERROR"))]
    for ligne in problemes:
        print(f"  {ligne}")

    if result.echoues or result.erreurs:
        print("Tests are failing: either a real bug in the code OR an incorrect test. "
              "To be checked by hand.")
    else:
        print("All tests pass: this is not proof that the code "
              "is correct (mutation testing will be required).")


def save_report(function: ExtractedFunction, result: ResultatTests,
                dossier: str | Path = "generated", outcome=None) -> Path:
    """
    Save the result as JSON and return the file path.
    """
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"rapport_{function.qualified_name.replace('.', '_')}.json"

    contenu = {
        "function": function.qualified_name,
        "module": function.module,
        "lines": [function.lineno, function.end_lineno],
        "collecte_ok": result.collecte_ok,
        "result": asdict(result),
    }
    if outcome is not None:
        contenu["stop_reason"] = outcome.stop_reason
        contenu["iterations"] = [
            {
                "number": a.number,
                "total": a.result.tests_total,
                "passed": a.result.reussis,
                "failed": a.result.echoues,
                "errors": a.result.erreurs,
                "collecte_ok": a.result.collecte_ok,
                "failed_tests": a.failed_tests,
            }
            for a in outcome.attempts
        ]
    chemin.write_text(json.dumps(contenu, indent=2, ensure_ascii=False),
                      encoding="utf-8")
    return chemin


# ---------------------------------------------------------------------------
# Rapport de projet (plusieurs fonctions)
# ---------------------------------------------------------------------------

STATUS_LABELS = {
    "ok": "✅ OK",
    "bug_suspect": "🐞 Échecs conservés (bug suspect)",
    "to_check": "⚠️ À vérifier (limite d'itérations)",
    "not_runnable": "❌ Tests inutilisables",
    "error": "⛔ Erreur",
    "skipped": "⏭️ Ignoré",
}


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _assertion_lines(sortie: str, limit: int = 6) -> list[str]:
    return [l.rstrip() for l in sortie.splitlines() if l.startswith("E ")][:limit]


def build_project_markdown(reports, meta: dict) -> str:
    """
    Markdown summary of a project run: counts, one row per function, and the
    details a human must review (suspect failures).
    """
    counts: dict[str, int] = {}
    for r in reports:
        counts[r.status] = counts.get(r.status, 0) + 1

    lines = [
        "# Rapport testGen", "",
        f"- Cible : `{meta.get('target', '?')}`",
        f"- Modèle : {meta.get('model', '?')}",
        f"- Exécution des tests : {meta.get('sandbox', '?')}",
        f"- Date : {meta.get('date', '?')}",
        f"- Fonctions traitées : {len(reports)}", "",
        "## Synthèse", "",
    ]
    for status, label in STATUS_LABELS.items():
        if counts.get(status):
            lines.append(f"- {label} : {counts[status]}")

    lines += ["", "## Détail par fonction", "",
              "| Fichier | Fonction | Statut | Réussis / échecs / erreurs | Couv. fonction | Itérations |",
              "|---|---|---|---|---|---|"]
    for r in reports:
        if r.outcome:
            f = r.outcome.final
            counts_cell = f"{f.reussis} / {f.echoues} / {f.erreurs}"
            cov = f"{f.couverture_fonction:.0f} %" if f.couverture_fonction is not None else "n/a"
            iterations = str(len(r.outcome.attempts))
        else:
            counts_cell, cov, iterations = "-", "-", "-"
        lines.append(f"| {_cell(r.file)} | `{_cell(r.function)}` | "
                     f"{STATUS_LABELS[r.status]} | {counts_cell} | {cov} | {iterations} |")

    review = [r for r in reports if r.status in ("bug_suspect", "to_check")]
    if review:
        lines += ["", "## À examiner à la main", "",
                  "Un test qui échoue peut révéler un vrai bug **ou** être lui-même "
                  "erroné : seule une relecture humaine tranche.", ""]
        for r in review:
            f = r.outcome.final
            lines.append(f"### `{r.function}` ({r.file})")
            lines += [f"- {name}" for name in r.outcome.attempts[-1].failed_tests]
            details = _assertion_lines(f.sortie)
            if details:
                lines += ["", "```text", *details, "```"]
            lines.append("")

    problems = [r for r in reports if r.status in ("error", "skipped", "not_runnable")]
    if problems:
        lines += ["## Non traités", ""]
        for r in problems:
            lines.append(f"- `{r.function}` ({r.file}) : {r.detail or STATUS_LABELS[r.status]}")
        lines.append("")

    lines += ["---", "Tous les tests passent ≠ code correct : la qualité réelle des tests "
              "n'est pas encore mesurée (tests de mutation prévus)."]
    return "\n".join(lines) + "\n"


def save_project_report(reports, output_dir: str | Path, meta: dict) -> tuple[Path, Path]:
    """
    Writes REPORT.md and report.json into output_dir; returns both paths.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    md = output_dir / "REPORT.md"
    md.write_text(build_project_markdown(reports, meta), encoding="utf-8")

    data = {
        "meta": meta,
        "functions": [
            {
                "file": r.file, "function": r.function, "status": r.status,
                "detail": r.detail,
                "stop_reason": r.outcome.stop_reason if r.outcome else None,
                "iterations": [
                    {"number": a.number, "passed": a.result.reussis,
                     "failed": a.result.echoues, "errors": a.result.erreurs,
                     "failed_tests": a.failed_tests}
                    for a in (r.outcome.attempts if r.outcome else [])
                ],
            }
            for r in reports
        ],
    }
    js = output_dir / "report.json"
    js.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return md, js
