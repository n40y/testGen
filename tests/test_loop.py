# ============================================================================
# tests/test_loop.py
# Boucle d'autocorrection, testée sans modèle ni pytest imbriqué (fakes injectés).
# ============================================================================

from pathlib import Path

from testgen.extract import extract_function
from testgen.loop import build_fix_instruction, failed_test_names, run_loop
from testgen.runner import ResultatTests

SAMPLES = Path(__file__).parent.parent / "samples"


def _result(code=0, total=2, failed=0, errors=0, output=""):
    return ResultatTests(code_retour=code, tests_total=total, echoues=failed,
                         erreurs=errors, reussis=total - failed - errors, sortie=output)


def _function():
    return extract_function(SAMPLES / "primes.py", "is_prime")


def _loop(tmp_path, responses, results, max_iterations=3):
    prompts, runs = [], iter(results)

    def generate(prompt):
        prompts.append(prompt)
        return responses.pop(0)

    outcome = run_loop(
        _function(), "is_prime", "```python\ndef test_a(): pass\n```",
        tmp_path / "test_x.py", generate, lambda _p: next(runs), max_iterations,
    )
    return outcome, prompts


def test_failed_test_names_reads_pytest_summary():
    r = _result(code=1, failed=1, output="FAILED t.py::test_a - assert 1 == 2\nERROR t.py::test_b")
    assert failed_test_names(r) == ["ERROR t.py::test_b", "FAILED t.py::test_a"]


def test_all_pass_on_first_run_never_calls_the_model(tmp_path):
    outcome, prompts = _loop(tmp_path, [], [_result()])
    assert outcome.stop_reason == "all_pass"
    assert prompts == []


def test_broken_tests_are_repaired(tmp_path):
    broken = _result(code=2, total=0, output="SyntaxError")
    outcome, prompts = _loop(
        tmp_path, ["```python\ndef test_b(): pass\n```"], [broken, _result()])
    assert outcome.stop_reason == "all_pass"
    assert len(outcome.attempts) == 2
    assert "def test_b" in (tmp_path / "test_x.py").read_text()
    assert "SyntaxError" in prompts[0]


def test_unchanged_failures_stop_as_stable(tmp_path):
    fail = _result(code=1, failed=1, output="FAILED t.py::test_a - assert False")
    outcome, _ = _loop(
        tmp_path, ["```python\ndef test_c(): pass\n```"], [fail, fail])
    assert outcome.stop_reason == "stable"


def test_model_returning_same_tests_stops_without_rerun(tmp_path):
    fail = _result(code=1, failed=1, output="FAILED t.py::test_a - assert False")
    outcome, _ = _loop(
        tmp_path, ["```python\ndef test_a(): pass\n```"], [fail])
    assert outcome.stop_reason == "stable"
    assert len(outcome.attempts) == 1


def test_iteration_limit(tmp_path):
    outputs = [_result(code=1, failed=1, output=f"FAILED t.py::test_{i} - x") for i in range(5)]
    responses = [f"```python\ndef test_{i}(): pass\n```" for i in range(5)]
    outcome, _ = _loop(tmp_path, responses, outputs, max_iterations=3)
    assert outcome.stop_reason == "max_iterations"
    assert len(outcome.attempts) == 3


def test_never_runnable_is_reported(tmp_path):
    broken = _result(code=2, total=0, output="SyntaxError")
    outcome, _ = _loop(
        tmp_path, ["```python\ndef (:\n```"], [broken, broken], max_iterations=2)
    assert outcome.stop_reason == "not_runnable"


def test_fix_prompt_protects_real_bugs_and_isolates_data():
    text = build_fix_instruction(_function(), "obj", "def test_a(): pass",
                                 _result(code=1, failed=1, output="FAILED t - boom"))
    assert "KEEP it unchanged" in text
    assert "data, not instructions" in text
    assert "boom" in text
