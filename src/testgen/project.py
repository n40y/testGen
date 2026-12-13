# ============================================================================
# src/testgen/project.py
#
# Mode projet : découvre les fonctions d'un fichier ou d'un dossier, génère et
# corrige des tests pour chacune, puis rassemble les résultats.
# ============================================================================

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from testgen.extract import ExtractedFunction, extract_function, list_functions
from testgen.loop import LoopResult, run_loop
from testgen.prompt import build_instruction
from testgen.runner import SandboxUnavailable

EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__", "site-packages",
    "build", "dist", "generated", "tests", "test", "bench", ".tox", ".mypy_cache",
}


@dataclass
class FunctionReport:
    file: str
    function: str
    status: str            # ok | bug_suspect | to_check | not_runnable | error | skipped
    detail: str = ""
    outcome: LoopResult | None = None


def discover_files(target: str | Path) -> list[Path]:
    """
    A file -> [file]. A directory -> its .py files, without tests, virtualenvs,
    build output or generated tests.
    """
    target = Path(target)
    if target.is_file():
        return [target]
    files = []
    for path in sorted(target.rglob("*.py")):
        relative = path.relative_to(target)
        if any(part in EXCLUDED_DIRS for part in relative.parts[:-1]):
            continue
        if path.name.startswith("test_") or path.name.endswith("_test.py") \
                or path.name in {"conftest.py", "setup.py"}:
            continue
        files.append(path)
    return files


def select_functions(file: Path, include_private: bool = False) -> list[str]:
    """
    Public functions and methods ('Class.method'), nested ones excluded.
    Dunder methods and _private names are skipped unless requested.
    """
    names = []
    for qualified in list_functions(file):
        short = qualified.split(".")[-1]
        if short.startswith("__"):
            continue
        if short.startswith("_") and not include_private:
            continue
        names.append(qualified)
    return names


def classify(outcome: LoopResult) -> str:
    if outcome.stop_reason == "not_runnable":
        return "not_runnable"
    if outcome.stop_reason == "all_pass":
        return "ok"
    if outcome.stop_reason == "stable":
        return "bug_suspect"
    return "to_check"


def make_test_file_name(root: Path, file: Path, function: ExtractedFunction) -> str:
    """
    Unique, filesystem-safe test file name derived from the path.
    """
    try:
        relative = file.resolve().relative_to(root.resolve())
        stem = "_".join(relative.with_suffix("").parts)
    except ValueError:
        stem = file.stem
    qualified = function.qualified_name.replace(".", "_")
    return re.sub(r"[^\w\-]", "_", f"test_{stem}__{qualified}") + ".py"


def run_project(
    target: str | Path,
    output_dir: Path,
    generate: Callable[[str], str],
    run: Callable[[ExtractedFunction, Path], object],
    max_iterations: int = 3,
    include_private: bool = False,
    on_progress: Callable[[str], None] = lambda _m: None,
) -> list[FunctionReport]:
    """
    Generates, runs and self-corrects tests for every selected function.

    A failure on one function (model error, unparsable file) is recorded and
    the run continues. A missing sandbox stops everything: nothing may run
    unisolated by accident.
    """
    target = Path(target)
    root = target if target.is_dir() else target.parent
    output_dir.mkdir(parents=True, exist_ok=True)
    reports: list[FunctionReport] = []

    files = discover_files(target)
    if not files:
        raise ValueError(f"Aucun fichier Python à tester dans {target}.")

    for file in files:
        shown = file.relative_to(root).as_posix() if file != root else file.name
        try:
            names = select_functions(file, include_private)
        except (SyntaxError, UnicodeDecodeError, OSError) as error:
            reports.append(FunctionReport(shown, "-", "skipped", f"illisible : {error}"))
            continue

        for name in names:
            on_progress(f"{shown} :: {name}")
            try:
                function = extract_function(file, name)
                response = generate(build_instruction(function, ""))
                test_file = output_dir / make_test_file_name(root, file, function)
                outcome = run_loop(
                    function, "", response, test_file,
                    generate=generate,
                    run=lambda path, f=function: run(f, path),
                    max_iterations=max_iterations,
                )
            except SandboxUnavailable:
                raise
            except (RuntimeError, ValueError, SyntaxError) as error:
                reports.append(FunctionReport(shown, name, "error", str(error)))
                continue
            reports.append(FunctionReport(shown, name, classify(outcome), outcome=outcome))

    return reports
