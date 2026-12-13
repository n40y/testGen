# ============================================================================
# src/testgen/llm.py
#
# Appel au modèle de langage et nettoyage de sa réponse.
#
# Par défaut, le modèle tourne EN LOCAL via Ollama : le code analysé ne quitte
# jamais la machine. Un fournisseur distant (anthropic) reste disponible, mais
# uniquement sur demande explicite (LLM_PROVIDER=anthropic).
#
# Le fournisseur Ollama n'utilise que la bibliothèque standard (urllib) :
# aucune dépendance supplémentaire, et aucun proxy système n'est utilisé.
# ============================================================================

import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

from dotenv import load_dotenv

PROVIDERS = ("ollama", "anthropic")
DEFAULT_PROVIDER = "ollama"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    model: str
    api_key: str | None = None            # anthropic uniquement
    host: str = DEFAULT_OLLAMA_HOST       # ollama uniquement
    timeout: float = 300.0                # un modèle local peut être lent
    num_ctx: int = 16384                  # taille du contexte (ollama)
    max_tokens: int = 2048                # num_predict : limite aussi les boucles de répétition
    temperature: float = 0.1              # basse : plus de rigueur
    repeat_penalty: float = 1.15          # évite que le modèle se répète


def _is_local_host(host: str) -> bool:
    """
    True if the URL points to this machine (loopback only).
    """
    if "://" not in host:
        host = "http://" + host
    return urlparse(host).hostname in _LOOPBACK_HOSTS


def _env_number(name: str, cast, default):
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return cast(raw)
    except ValueError as error:
        raise RuntimeError(f"{name} invalide : {raw!r}") from error


def _load_configuration() -> LLMConfig:
    """
    Reads the configuration from .env (or from the environment).

      LLM_PROVIDER      ollama (default) | anthropic
      LLM_MODEL         model name (required), e.g. "qwen2.5-coder:7b"
      OLLAMA_HOST       default http://127.0.0.1:11434
      LLM_ALLOW_REMOTE  must be "1" to use a non-local Ollama host
      LLM_TIMEOUT       seconds (default 300)
      OLLAMA_NUM_CTX    context window (default 16384)
      LLM_MAX_TOKENS    max generated tokens (default 2048)
      LLM_API_KEY       anthropic only
    """
    load_dotenv()
    provider = (os.getenv("LLM_PROVIDER") or DEFAULT_PROVIDER).strip().lower()
    if provider not in PROVIDERS:
        raise RuntimeError(
            f"LLM_PROVIDER inconnu : {provider!r} (attendu : {', '.join(PROVIDERS)})."
        )

    model = os.getenv("LLM_MODEL")
    if not model:
        raise RuntimeError("LLM_MODEL doit être défini dans .env (voir .env.example).")

    timeout = _env_number("LLM_TIMEOUT", float, 300.0)
    max_tokens = _env_number("LLM_MAX_TOKENS", int, 2048)

    if provider == "anthropic":
        key = os.getenv("LLM_API_KEY")
        if not key:
            raise RuntimeError("LLM_API_KEY est requis avec LLM_PROVIDER=anthropic.")
        return LLMConfig(provider, model, api_key=key, timeout=timeout,
                         max_tokens=max_tokens)

    host = (os.getenv("OLLAMA_HOST") or DEFAULT_OLLAMA_HOST).strip()
    if "://" not in host:
        host = "http://" + host
    if not _is_local_host(host) and os.getenv("LLM_ALLOW_REMOTE") != "1":
        raise RuntimeError(
            f"OLLAMA_HOST ({host}) n'est pas une adresse locale : le code serait "
            "envoyé hors de cette machine. Si c'est voulu, définir LLM_ALLOW_REMOTE=1."
        )
    return LLMConfig(
        provider, model, host=host, timeout=timeout, max_tokens=max_tokens,
        num_ctx=_env_number("OLLAMA_NUM_CTX", int, 16384),
    )


def _call_ollama(instruction: str, cfg: LLMConfig) -> str:
    """
    Send the prompt to a local Ollama server (/api/chat) and return the text.
    """
    options = {
        "temperature": cfg.temperature,
        "num_ctx": cfg.num_ctx,
        "num_predict": cfg.max_tokens,
        "repeat_penalty": cfg.repeat_penalty,
    }
    payload = {
        "model": cfg.model,
        "messages": [{"role": "user", "content": instruction}],
        "stream": False,
        "options": options,
    }
    request = urllib.request.Request(
        cfg.host.rstrip("/") + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # ProxyHandler({}) : jamais de proxy système, le code ne passe que par
    # la connexion directe vers Ollama.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    try:
        with opener.open(request, timeout=cfg.timeout) as reponse:
            raw = reponse.read()
    except urllib.error.HTTPError as error:
        corps = error.read().decode("utf-8", errors="replace")[:300]
        if error.code == 404:
            raise RuntimeError(
                f"Modèle {cfg.model!r} introuvable dans Ollama. "
                f"Le télécharger avec : ollama pull {cfg.model}"
            ) from error
        raise RuntimeError(f"Erreur Ollama (HTTP {error.code}) : {corps}") from error
    except TimeoutError as error:
        raise RuntimeError(
            f"Ollama n'a pas répondu en {cfg.timeout:.0f} s "
            "(augmenter LLM_TIMEOUT ou prendre un modèle plus petit)."
        ) from error
    except OSError as error:  # URLError, connexion refusée...
        raise RuntimeError(
            f"Impossible de joindre Ollama à {cfg.host} : {error}. "
            "Le serveur est-il lancé ? (ollama serve)"
        ) from error

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        raise RuntimeError("Réponse Ollama illisible (JSON invalide).") from error

    if data.get("error"):
        raise RuntimeError(f"Erreur Ollama : {data['error']}")
    if data.get("done_reason") == "length":
        raise RuntimeError(
            "Truncated response (num_predict reached): the code would be incomplete"
        )
    texte = (data.get("message") or {}).get("content", "")
    if not texte.strip():
        raise RuntimeError("Réponse vide du modèle.")
    return texte


def _call_anthropic(instruction: str, cfg: LLMConfig) -> str:
    """
    Send the prompt to the Anthropic API. The code LEAVES this machine.
    """
    import anthropic  # import local : seule cette fonction dépend du SDK

    client = anthropic.Anthropic(api_key=cfg.api_key, timeout=cfg.timeout)
    try:
        response = client.messages.create(
            model=cfg.model,
            max_tokens=cfg.max_tokens,
            messages=[{"role": "user", "content": instruction}],
        )
    except anthropic.APIError as error:
        raise RuntimeError(f"Erreur de l'API : {error}") from error

    if response.stop_reason == "max_tokens":
        raise RuntimeError(
            "Truncated response (max_tokens reached): the code would be incomplete"
        )
    return "".join(b.text for b in response.content if b.type == "text")


def preflight() -> str:
    """
    Checks the configuration AND that the model is really available, before a
    long run. Returns a one-line description, or raises RuntimeError with the
    action to take.
    """
    cfg = _load_configuration()
    if cfg.provider == "anthropic":
        return f"anthropic / {cfg.model} (le code est envoyé à un service distant)"

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(cfg.host.rstrip("/") + "/api/tags", timeout=10) as reponse:
            data = json.loads(reponse.read())
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(
            f"Impossible de joindre Ollama à {cfg.host} : {error}. "
            "Le serveur est-il lancé ? (ollama serve)"
        ) from error

    installed = {m.get("name", "") for m in data.get("models", [])}
    if cfg.model not in installed and f"{cfg.model}:latest" not in installed:
        disponibles = ", ".join(sorted(installed)) or "aucun"
        raise RuntimeError(
            f"Modèle {cfg.model!r} absent d'Ollama (installés : {disponibles}). "
            f"Le télécharger avec : ollama pull {cfg.model}"
        )
    zone = "local" if _is_local_host(cfg.host) else "HÔTE DISTANT"
    return f"ollama / {cfg.model} @ {cfg.host} ({zone})"


def generate_tests(instruction: str) -> str:
    """
    Reads the configuration, calls the chosen provider,
    and returns the model's raw response.
    """
    cfg = _load_configuration()
    if cfg.provider == "anthropic":
        print("Attention : provider 'anthropic' — le code est envoyé à un "
              "service distant.", file=sys.stderr)
        return _call_anthropic(instruction, cfg)
    return _call_ollama(instruction, cfg)


_BLOC_CODE = re.compile(r"```[a-zA-Z]*[ \t]*\n(.*?)```", re.DOTALL)


def extract_code(response: str) -> str:
    """
    Extracts Python code from a response: removes the ``` tags and any
    surrounding text.
    This function does not perform any network calls.
    """
    blocs = _BLOC_CODE.findall(response)
    if blocs:
        return max(blocs, key=len).strip() + "\n"

    # Pas de bloc complet : réponse sans balises, ou balise ouvrante sans fermeture.
    text = response.strip()
    text = re.sub(r"^```[a-zA-Z]*[ \t]*\n", "", text)
    text = re.sub(r"\n?```$", "", text)
    return text.strip() + "\n"
