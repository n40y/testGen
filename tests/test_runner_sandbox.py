# ============================================================================
# tests/test_runner_sandbox.py
# Isolation Docker (commande vérifiée sans démon) et exécution locale réelle.
# ============================================================================

import subprocess

import pytest

from testgen import runner


def _pair(tmp_path, target_code, test_code):
    target = tmp_path / "cible.py"
    test = tmp_path / "test_cible.py"
    target.write_text(target_code, encoding="utf-8")
    test.write_text(test_code, encoding="utf-8")
    return target, test


def test_docker_command_is_locked_down(tmp_path):
    cmd = runner.docker_command(tmp_path, "testgen-x", ["-m", "pytest", "t.py"])
    joined = " ".join(cmd)
    assert cmd[:2] == ["docker", "run"]
    assert "--network none" in joined
    assert "--read-only" in cmd
    assert "--cap-drop ALL" in joined
    assert "no-new-privileges" in joined
    assert "--pids-limit" in cmd and "--memory" in cmd
    assert "/tmp:rw,noexec,nosuid,size=64m" in cmd
    assert f"{tmp_path}:/app:rw" in cmd
    assert cmd[-4:] == ["python", "-m", "pytest", "t.py"]


def test_default_mode_refuses_to_run_without_docker(tmp_path, monkeypatch):
    target, test = _pair(tmp_path, "x = 1\n", "def test_a(): pass\n")
    monkeypatch.setattr(runner, "docker_available", lambda: (False, "pas de Docker."))
    with pytest.raises(runner.SandboxUnavailable, match="--unsafe-no-sandbox"):
        runner.lancer_tests(target, test)  # sandbox="docker" par défaut


def test_unknown_sandbox_mode_is_rejected(tmp_path):
    target, test = _pair(tmp_path, "x = 1\n", "def test_a(): pass\n")
    with pytest.raises(ValueError):
        runner.lancer_tests(target, test, sandbox="vm")


def test_timeout_kills_the_container(tmp_path, monkeypatch):
    target, test = _pair(tmp_path, "x = 1\n", "def test_a(): pass\n")
    monkeypatch.setattr(runner, "docker_available", lambda: (True, ""))
    monkeypatch.setattr(runner, "ensure_sandbox_image", lambda: None)
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:2] == ["docker", "run"]:
            raise subprocess.TimeoutExpired(cmd, 1)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    result = runner.lancer_tests(target, test, delai=1)

    assert result.expire
    run_cmd = calls[0]
    name = run_cmd[run_cmd.index("--name") + 1]
    assert ["docker", "kill", name] in calls


def test_local_mode_runs_real_pytest(tmp_path):
    target, test = _pair(
        tmp_path,
        "def add(a, b):\n    return a + b\n",
        "from cible import add\n\n"
        "def test_ok():\n    assert add(1, 2) == 3\n\n"
        "def test_ko():\n    assert add(1, 1) == 3\n",
    )
    result = runner.lancer_tests(target, test, sandbox="none")
    assert result.collecte_ok
    assert (result.tests_total, result.reussis, result.echoues) == (2, 1, 1)


def test_sibling_modules_are_importable_in_the_run(tmp_path):
    (tmp_path / "helper.py").write_text("def double(x):\n    return 2 * x\n")
    target, test = _pair(
        tmp_path,
        "from helper import double\n\ndef quad(x):\n    return double(double(x))\n",
        "from cible import quad\n\ndef test_quad():\n    assert quad(2) == 8\n",
    )
    result = runner.lancer_tests(target, test, sandbox="none")
    assert result.collecte_ok and result.reussis == 1


def test_sandbox_check_does_not_hide_a_missing_docker_binary(monkeypatch):
    monkeypatch.setattr(runner.shutil, "which", lambda _name: None)
    ok, reason = runner.docker_available()
    assert not ok and "docker" in reason.lower()
