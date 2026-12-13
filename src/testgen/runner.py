# ============================================================================
# src/testgen/runner.py
# 
# Running a pytest test file against a target file          
# ============================================================================

"""
Utilisation de démonstration :

    python runner.py samples/my_file.py references/test_my_file.py
"""

# SÉCURITÉ :
#    Les tests générés par une IA sont du code NON FIABLE. Par défaut ils
#    s'exécutent dans un conteneur Docker : sans réseau, système de fichiers en
#    lecture seule, sans privilèges, avec limites mémoire / processus / temps.
#    Le mode "none" (exécution directe sur la machine) doit être demandé
#    explicitement : il cache les variables d'environnement mais n'empêche PAS
#    un test de lire des fichiers ou d'ouvrir une connexion réseau.


import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

# Variables d'environnement transmises au sous-processus (tout le reste est retiré).
VARIABLES_AUTORISEES = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG", "LC_ALL")

SANDBOX_MODES = ("docker", "none")
SANDBOX_IMAGE = "testgen-sandbox"
DOCKERFILE = Path(__file__).resolve().parents[2] / "Dockerfile.sandbox"


class SandboxUnavailable(RuntimeError):
    """Docker is required (default) but cannot be used."""


@dataclass
class ResultatTests:
    code_retour: int | None
    tests_total: int = 0
    reussis: int = 0
    echoues: int = 0
    erreurs: int = 0
    ignores: int = 0
    couverture: float | None = None           # pourcentage du fichier cible entier
    couverture_fonction: float | None = None  # pourcentage de la fonction ciblée
    expire: bool = False             # True si le délai maximal est dépassé
    sortie: str = ""                 # sortie brute de pytest, utile au débogage

    @property
    def collecte_ok(self) -> bool:
        """
        False if the test file fails to compile, fails to import,
        or contains no tests (pytest codes 2, 3, 4, and 5).
        """
        return not self.expire and self.code_retour not in (2, 3, 4, 5)


def _environnement_minimal() -> dict[str, str]:
    """
    Restricted environment: the subprocess sees neither API keys nor secrets.
    """
    env = {k: os.environ[k] for k in VARIABLES_AUTORISEES if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _lire_junit(chemin_xml: Path) -> tuple[int, int, int, int]:
    """
    Returns (total, failures, errors, ignored) from the JUnit report.
    """
    racine = ET.parse(chemin_xml).getroot()
    suite = racine if racine.tag == "testsuite" else racine.find("testsuite")
    if suite is None:
        return 0, 0, 0, 0
    return (
        int(suite.get("tests", 0)),
        int(suite.get("failures", 0)),
        int(suite.get("errors", 0)),
        int(suite.get("skipped", 0)),
    )


def _lire_couverture(
    chemin_json: Path,
    nom_fichier: str,
    ligne_debut: int | None = None,
    ligne_fin: int | None = None,
) -> tuple[float | None, float | None]:
    """
    Returns (file coverage, function coverage) as percentages.
    The second value is calculated only if the line range is provided.
    """
    if not chemin_json.exists():
        return None, None

    donnees = json.loads(chemin_json.read_text(encoding="utf-8"))
    fichier = donnees.get("totals", {}).get("percent_covered")

    if ligne_debut is None or ligne_fin is None:
        return fichier, None

    for chemin, infos in donnees.get("files", {}).items():
        if Path(chemin).name != nom_fichier:
            continue
        executees = [n for n in infos.get("executed_lines", [])
                     if ligne_debut <= n <= ligne_fin]
        manquantes = [n for n in infos.get("missing_lines", [])
                      if ligne_debut <= n <= ligne_fin]
        total = len(executees) + len(manquantes)
        if total:
            return fichier, 100 * len(executees) / total

    return fichier, None


def docker_available() -> tuple[bool, str]:
    """
    (True, "") if the Docker daemon answers, else (False, reason).
    """
    if shutil.which("docker") is None:
        return False, "Docker n'est pas installé (commande 'docker' introuvable)."
    try:
        p = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                           capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, f"Docker ne répond pas : {error}"
    if p.returncode != 0:
        return False, "Le démon Docker ne répond pas (Docker Desktop est-il lancé ?)."
    return True, ""


def ensure_sandbox_image() -> None:
    """
    Builds the sandbox image once (needs network for pip, at build time only).
    """
    present = subprocess.run(["docker", "image", "inspect", SANDBOX_IMAGE],
                             capture_output=True)
    if present.returncode == 0:
        return
    if not DOCKERFILE.exists():
        raise SandboxUnavailable(f"Dockerfile introuvable : {DOCKERFILE}")
    print(f"Construction de l'image {SANDBOX_IMAGE} (une seule fois)...",
          file=sys.stderr)
    build = subprocess.run(
        ["docker", "build", "-q", "-t", SANDBOX_IMAGE, "-f", str(DOCKERFILE),
         str(DOCKERFILE.parent)],
        capture_output=True, text=True,
    )
    if build.returncode != 0:
        raise SandboxUnavailable(
            "Échec de la construction de l'image Docker :\n" + build.stderr[-500:]
        )


def _pytest_args(test_name: str, stem: str, with_cov: bool, xml: str, cov: str):
    args = ["-m", "pytest", test_name, "-p", "no:cacheprovider", f"--junitxml={xml}"]
    if with_cov:
        args += [f"--cov={stem}", f"--cov-report=json:{cov}"]
    return args


def docker_command(workdir: Path, name: str, pytest_args: list[str]) -> list[str]:
    """
    The `docker run` command: no network, read-only root, no capabilities,
    no privilege escalation, bounded memory / CPU / processes.
    """
    return [
        "docker", "run", "--rm", "--name", name,
        "--network", "none",
        "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--pids-limit", "128", "--memory", "512m", "--cpus", "1",
        "-v", f"{workdir}:/app:rw", "-w", "/app",
        "-e", "PYTHONDONTWRITEBYTECODE=1",
        SANDBOX_IMAGE, "python", *pytest_args,
    ]


def lancer_tests(
    fichier_cible: str | Path,
    fichier_test: str | Path,
    delai: int = 30,
    ligne_debut: int | None = None,
    ligne_fin: int | None = None,
    sandbox: str = "docker",
) -> ResultatTests:
    """
    Copies the target (and the .py files next to it, which it may import) and
    the tests into a temporary directory, then runs pytest — in a Docker
    container by default (`sandbox="docker"`), or directly with
    `sandbox="none"` (unsafe for AI-generated tests).
    If `ligne_debut` and `ligne_fin` are provided (ExtractedFunction.lineno and
    end_lineno), coverage is also calculated for that specific function.
    """
    if sandbox not in SANDBOX_MODES:
        raise ValueError(f"sandbox inconnu : {sandbox!r} ({', '.join(SANDBOX_MODES)})")

    cible = Path(fichier_cible)
    test = Path(fichier_test)

    use_docker = sandbox == "docker"
    if use_docker:
        ok, raison = docker_available()
        if not ok:
            raise SandboxUnavailable(
                raison + " Lancer Docker, ou accepter le risque avec "
                "--unsafe-no-sandbox (exécution directe sur cette machine)."
            )
        ensure_sandbox_image()

    with tempfile.TemporaryDirectory(prefix="testgen_") as dossier:
        dossier = Path(dossier)
        for voisin in cible.resolve().parent.glob("*.py"):
            if voisin.name != test.name and not voisin.name.startswith("test_"):
                shutil.copy2(voisin, dossier / voisin.name)
        shutil.copy2(cible, dossier / cible.name)
        shutil.copy2(test, dossier / test.name)

        rapport_xml = dossier / "result.xml"
        rapport_cov = dossier / "coverage.json"

        # Dans l'image, pytest-cov est installé. En local, la couverture est
        # facultative : on la saute si le plugin manque plutôt que d'échouer.
        with_cov = use_docker or importlib.util.find_spec("pytest_cov") is not None
        args = _pytest_args(test.name, cible.stem, with_cov,
                            rapport_xml.name, rapport_cov.name)

        if use_docker:
            dossier.chmod(0o777)  # l'utilisateur du conteneur doit pouvoir écrire
            name = f"testgen-{uuid.uuid4().hex[:12]}"
            commande = docker_command(dossier, name, args)
            env = None
        else:
            commande = [sys.executable, *args]
            env = _environnement_minimal()

        try:
            processus = subprocess.run(
                commande, cwd=dossier, env=env,
                capture_output=True, text=True, timeout=delai,
            )
        except subprocess.TimeoutExpired:
            if use_docker:  # tuer le conteneur, pas seulement le client docker
                subprocess.run(["docker", "kill", name], capture_output=True)
            return ResultatTests(
                code_retour=None,
                expire=True,
                sortie=f"Time limit of {delai} exceeded : execution interrupted.",
            )

        resultat = ResultatTests(
            code_retour=processus.returncode,
            sortie=processus.stdout + processus.stderr,
        )

        if rapport_xml.exists():
            total, echecs, erreurs, ignores = _lire_junit(rapport_xml)
            resultat.tests_total = total
            resultat.echoues = echecs
            resultat.erreurs = erreurs
            resultat.ignores = ignores
            resultat.reussis = total - echecs - erreurs - ignores

        resultat.couverture, resultat.couverture_fonction = _lire_couverture(
            rapport_cov, cible.name, ligne_debut, ligne_fin
        )
        return resultat


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage : python runner.py <target_file.py> <test_file.py>")
        sys.exit(1)

    r = lancer_tests(sys.argv[1], sys.argv[2])
    print(f"Collection OK : {r.collecte_ok}")
    print(f"Time limit exceeded : {r.expire}")
    print(f"Total : {r.tests_total} | succeed : {r.reussis} | "
          f"Faileds : {r.echoues} | errors : {r.erreurs} | ignored : {r.ignores}")
    print(f"Total coverage : {r.couverture if r.couverture is not None else 'n/a'} %")
    print("--- pytest output ---")
    print(r.sortie)
