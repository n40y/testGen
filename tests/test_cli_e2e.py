# ============================================================================
# tests/test_cli_e2e.py
# Flux complet : CLI -> (faux) Ollama -> vrai pytest -> rapport.
# Seul le modèle et Docker sont simulés ; l'exécution des tests est réelle.
# ============================================================================

import json

import pytest

from testgen import cli

PROJECT = '''
def add(a, b):
    """Return a + b."""
    return a + b


def half(x):
    """Return x divided by 2, as a float."""
    return x // 2
'''

GOOD = "```python\nfrom calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n```"
BUG_CATCHING = ("```python\nfrom calc import half\n\n"
                "def test_half():\n    assert half(3) == 1.5\n```")


def _answer(prompt):
    return BUG_CATCHING if "def half(" in prompt else GOOD


@pytest.fixture
def calc_project(tmp_path):
    (tmp_path / "calc.py").write_text(PROJECT, encoding="utf-8")
    return tmp_path


def test_project_mode_end_to_end(fake_ollama, calc_project, capsys):
    fake_ollama(_answer)
    out = calc_project / "out"
    code = cli.main([str(calc_project), "--unsafe-no-sandbox", "--output", str(out)])
    assert code == 0

    report = (out / "REPORT.md").read_text(encoding="utf-8")
    assert "`add`" in report and "✅ OK" in report
    assert "`half`" in report and "bug suspect" in report
    assert "E assert 1 == 1.5" in report or "assert 1 == 1.5" in report

    data = json.loads((out / "report.json").read_text(encoding="utf-8"))
    status = {f["function"]: f["status"] for f in data["functions"]}
    assert status == {"add": "ok", "half": "bug_suspect"}
    assert "NON isolée" in data["meta"]["sandbox"]


def test_single_function_mode_end_to_end(fake_ollama, calc_project, capsys):
    fake_ollama(_answer)
    out = calc_project / "out"
    code = cli.main([str(calc_project / "calc.py"), "add", "--unsafe-no-sandbox",
                     "--output", str(out), "--objective", "Return a + b."])
    assert code == 0
    assert "stop : all_pass" in capsys.readouterr().out
    assert (out / "test_add.py").exists()


def test_default_mode_needs_docker_and_says_so(fake_ollama, calc_project, monkeypatch, capsys):
    fake_ollama(_answer)
    from testgen import runner
    monkeypatch.setattr(runner, "docker_available", lambda: (False, "Docker absent."))
    code = cli.main([str(calc_project), "--output", str(calc_project / "out")])
    assert code == 2
    err = capsys.readouterr().err
    assert "Docker absent." in err and "--unsafe-no-sandbox" in err


def test_model_down_fails_fast_with_actionable_message(monkeypatch, calc_project, capsys):
    from testgen import llm
    monkeypatch.setattr(llm, "load_dotenv", lambda: None)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:1")
    code = cli.main([str(calc_project), "--unsafe-no-sandbox"])
    assert code == 2
    assert "ollama serve" in capsys.readouterr().err


def test_doctor_reports_model_and_docker(fake_ollama, monkeypatch, capsys):
    fake_ollama(_answer)
    from testgen import runner
    monkeypatch.setattr(cli, "docker_available", lambda: (False, "Docker absent."))
    code = cli.main(["--doctor"])
    out = capsys.readouterr().out
    assert code == 1
    assert "[ok]   Modèle" in out and "(local)" in out
    assert "[FAIL] Docker" in out


def test_objective_is_rejected_in_project_mode(calc_project):
    with pytest.raises(SystemExit):
        cli.main([str(calc_project), "--objective", "x"])
