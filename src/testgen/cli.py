# ============================================================================
# src/testgen/cli.py
#
# Command line:
#
#   testgen samples/IPv4_valid.py is_valid_IPv4 --objective "..."   # 1 function
#   testgen mon_projet/                                             # projet entier
#   testgen --doctor                                                # vérifie l'installation
# ============================================================================

import argparse
import importlib.util
import sys
from datetime import datetime
from pathlib import Path

from testgen.extract import extract_function
from testgen.llm import generate_tests, preflight
from testgen.loop import run_loop
from testgen.project import run_project
from testgen.prompt import build_instruction
from testgen.report import (STATUS_LABELS, report_print, save_project_report,
                            save_report)
from testgen.runner import SandboxUnavailable, docker_available, lancer_tests


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="testgen",
        description="Generates, runs and self-corrects pytest tests with a LOCAL "
                    "language model (Ollama). Code never leaves this machine.",
    )
    parser.add_argument("target", nargs="?",
                        help="Python file or directory (project mode)")
    parser.add_argument("function", nargs="?",
                        help="function name or Class.method (omit for project mode)")
    parser.add_argument("--objective", "--objectif", default="",
                        help="what the function should do (single function only; "
                             "otherwise: the docstring)")
    parser.add_argument("--max-iterations", "--max-retries", type=int, default=3,
                        help="max test runs per function, including self-correction "
                             "rounds (1 = no self-correction, default: 3)")
    parser.add_argument("--output", default="generated",
                        help="folder for generated tests and reports (default: generated)")
    parser.add_argument("--include-private", action="store_true",
                        help="project mode: also test _private functions")
    parser.add_argument("--unsafe-no-sandbox", action="store_true",
                        help="run generated tests directly on this machine instead of "
                             "in Docker (DANGEROUS: AI-written code is untrusted)")
    parser.add_argument("--see-instructions", action="store_true",
                        help="single function: display the prompt without calling the model")
    parser.add_argument("--doctor", action="store_true",
                        help="check the installation (model, Docker, pytest-cov) and exit")
    return parser


def _doctor() -> int:
    ok = True

    try:
        print(f"[ok]   Modèle     : {preflight()}")
    except RuntimeError as error:
        ok = False
        print(f"[FAIL] Modèle     : {error}")

    docker_ok, raison = docker_available()
    if docker_ok:
        print("[ok]   Docker     : démon disponible (exécution isolée possible)")
    else:
        ok = False
        print(f"[FAIL] Docker     : {raison}")

    if importlib.util.find_spec("pytest_cov"):
        print("[ok]   pytest-cov : installé")
    else:
        print("[warn] pytest-cov : absent en local (couverture ignorée hors Docker)")

    return 0 if ok else 1


def _sandbox(args) -> str:
    if args.unsafe_no_sandbox:
        print("ATTENTION : --unsafe-no-sandbox, les tests générés s'exécutent "
              "directement sur cette machine.", file=sys.stderr)
        return "none"
    return "docker"


def _single_function(args, sandbox: str) -> int:
    try:
        function = extract_function(args.target, args.function)
    except (OSError, ValueError, SyntaxError) as error:
        print(f"Error : {error}", file=sys.stderr)
        return 2

    instruction = build_instruction(function, args.objective)
    if args.see_instructions:
        print(instruction)
        return 0

    folder = Path(args.output)
    folder.mkdir(parents=True, exist_ok=True)
    test_file = folder / f"test_{function.qualified_name.replace('.', '_')}.py"

    def run(path: Path):
        return lancer_tests(
            function.path, path, sandbox=sandbox,
            ligne_debut=function.lineno, ligne_fin=function.end_lineno,
        )

    outcome = run_loop(
        function, args.objective, generate_tests(instruction), test_file,
        generate=generate_tests, run=run, max_iterations=args.max_iterations,
    )
    print(f"Tests écrits dans {test_file}")
    report_print(function, outcome.final)
    print(f"Iterations : {len(outcome.attempts)} | stop : {outcome.stop_reason}")
    print(f"JSON Report : {save_report(function, outcome.final, folder, outcome=outcome)}")
    return 0


def _project(args, sandbox: str, model: str) -> int:
    target = Path(args.target)
    if not target.exists():
        print(f"Error : {target} n'existe pas.", file=sys.stderr)
        return 2

    def run(function, path: Path):
        return lancer_tests(
            function.path, path, sandbox=sandbox,
            ligne_debut=function.lineno, ligne_fin=function.end_lineno,
        )

    counter = {"n": 0}

    def progress(message: str) -> None:
        counter["n"] += 1
        print(f"[{counter['n']}] {message}", flush=True)

    output = Path(args.output)
    reports = run_project(
        target, output, generate=generate_tests, run=run,
        max_iterations=args.max_iterations,
        include_private=args.include_private, on_progress=progress,
    )

    meta = {
        "target": str(target), "model": model,
        "sandbox": "Docker (sans réseau)" if sandbox == "docker"
                   else "directe sur la machine (NON isolée)",
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    md, js = save_project_report(reports, output, meta)

    print("\n=== Synthèse ===")
    for status, label in STATUS_LABELS.items():
        n = sum(1 for r in reports if r.status == status)
        if n:
            print(f"  {label} : {n}")
    print(f"Rapport : {md}\nJSON    : {js}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.doctor:
        return _doctor()
    if not args.target:
        parser.error("indiquer un fichier ou un dossier (ou --doctor)")
    if args.function is None and args.objective:
        parser.error("--objective ne s'applique qu'à une fonction précise")

    sandbox = _sandbox(args)

    try:
        if args.see_instructions and args.function:
            return _single_function(args, sandbox)  # aucun appel au modèle
        model = preflight()
        print(f"Modèle : {model}")
        if args.function:
            return _single_function(args, sandbox)
        return _project(args, sandbox, model)
    except SandboxUnavailable as error:
        print(f"Erreur d'isolation : {error}", file=sys.stderr)
        return 2
    except (RuntimeError, ValueError) as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
