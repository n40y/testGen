# ============================================================================
# tests/test_project.py
# Mode projet : découverte, sélection des fonctions, boucle sur le projet,
# rapport de synthèse. Modèle et pytest sont remplacés par des fakes.
# ============================================================================

import pytest

from testgen.project import (discover_files, make_test_file_name, run_project,
                             select_functions)
from testgen.extract import extract_function
from testgen.report import build_project_markdown
from testgen.runner import ResultatTests, SandboxUnavailable

CODE = '''
def add(a, b):
    """Return a + b."""
    return a + b

def _hidden(x):
    return x

class Box:
    def __init__(self):
        self.v = 1

    def get(self):
        return self.v
'''


@pytest.fixture
def project(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "core.py").write_text(CODE, encoding="utf-8")
    (tmp_path / "pkg" / "test_core.py").write_text("def test_x(): pass\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "helper.py").write_text("def h(): pass\n")
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / ".venv" / "lib" / "dep.py").write_text("def d(): pass\n")
    (tmp_path / "setup.py").write_text("def s(): pass\n")
    return tmp_path


def _ok(total=2):
    return ResultatTests(code_retour=0, tests_total=total, reussis=total)


def test_discovery_skips_tests_venvs_and_setup(project):
    found = [p.relative_to(project).as_posix() for p in discover_files(project)]
    assert found == ["pkg/core.py"]


def test_discovery_of_a_single_file(project):
    f = project / "pkg" / "core.py"
    assert discover_files(f) == [f]


def test_selection_skips_private_and_dunder(project):
    f = project / "pkg" / "core.py"
    assert select_functions(f) == ["add", "Box.get"]
    assert "_hidden" in select_functions(f, include_private=True)
    assert "Box.__init__" not in select_functions(f, include_private=True)


def test_test_file_names_are_unique_across_directories(tmp_path):
    for d in ("a", "b"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "utils.py").write_text("def f():\n    return 1\n")
    names = {
        make_test_file_name(tmp_path, tmp_path / d / "utils.py",
                            extract_function(tmp_path / d / "utils.py", "f"))
        for d in ("a", "b")
    }
    assert len(names) == 2
    assert all(n.startswith("test_") and n.endswith(".py") for n in names)


def test_project_run_statuses_and_continues_after_a_model_error(project, tmp_path):
    out = tmp_path / "out"

    def generate(prompt):
        if "def get(" in prompt:
            raise RuntimeError("modèle indisponible")
        return "```python\ndef test_a(): pass\n```"

    reports = run_project(project, out, generate, lambda f, p: _ok(), max_iterations=2)
    by_name = {r.function: r for r in reports}
    assert by_name["add"].status == "ok"
    assert by_name["Box.get"].status == "error"
    assert "indisponible" in by_name["Box.get"].detail
    assert (out / "test_pkg_core__add.py").exists()


def test_failing_tests_kept_by_the_model_are_a_suspect_bug(project, tmp_path):
    failing = ResultatTests(code_retour=1, tests_total=1, echoues=1,
                            sortie="FAILED t.py::test_a - assert 1 == 2\nE assert 1 == 2")
    reports = run_project(
        project / "pkg" / "core.py", tmp_path / "out",
        lambda p: "```python\ndef test_a(): assert False\n```",
        lambda f, p: failing, max_iterations=3,
    )
    assert {r.status for r in reports} == {"bug_suspect"}


def test_missing_sandbox_stops_the_whole_run(project, tmp_path):
    def run(f, p):
        raise SandboxUnavailable("pas de Docker")

    with pytest.raises(SandboxUnavailable):
        run_project(project, tmp_path / "out",
                    lambda p: "```python\ndef test_a(): pass\n```", run)


def test_empty_directory_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="Aucun fichier"):
        run_project(tmp_path, tmp_path / "out", lambda p: "", lambda f, p: _ok())


def test_unreadable_file_is_skipped_not_fatal(tmp_path):
    (tmp_path / "broken.py").write_text("def (:\n", encoding="utf-8")
    (tmp_path / "good.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    reports = run_project(tmp_path, tmp_path / "out",
                          lambda p: "```python\ndef test_a(): pass\n```",
                          lambda f, p: _ok())
    assert {r.file: r.status for r in reports} == {"broken.py": "skipped", "good.py": "ok"}


def test_markdown_report_has_summary_table_and_review_section(project, tmp_path):
    failing = ResultatTests(code_retour=1, tests_total=1, echoues=1,
                            sortie="FAILED t.py::test_a - boom\nE assert 1 == 2")
    reports = run_project(
        project / "pkg" / "core.py", tmp_path / "out",
        lambda p: "```python\ndef test_a(): pass\n```", lambda f, p: failing,
    )
    md = build_project_markdown(reports, {"target": "x", "model": "m",
                                          "sandbox": "Docker", "date": "d"})
    assert "# Rapport testGen" in md
    assert "| Fichier | Fonction |" in md
    assert "À examiner à la main" in md
    assert "E assert 1 == 2" in md
