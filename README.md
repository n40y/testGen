# testgen (nom provisoire)

Générateur de tests automatisés assisté par IA, avec un accent sur les tests techniques et de sécurité.

> **Statut : prototype (partie 1).** Le projet est en construction. Cette version traite une seule fonction Python à la fois.

## Pourquoi ce projet

Une part importante du code produit avec l'aide d'IA contient des failles, et les développeurs doivent tout relire pour le comprendre et le vérifier. L'objectif de ce projet est de réduire ce travail : lire du code, comprendre ce qu'il doit faire, puis générer et **vérifier** des tests adaptés.


## Principe

Le modèle de langage (LLM) ne fait pas confiance à lui-même : chaque test généré est exécuté, et seuls les résultats mesurés comptent.

1. **Extraction** : le code d'une fonction est isolé avec le module `ast` de Python (nom, signature, docstring, code source).
2. **Consigne** : on construit une consigne contenant le code, l'objectif de la fonction et les catégories de tests attendues (cas normaux, cas limites, entrées invalides, entrées malveillantes).
3. **Génération** : le LLM renvoie uniquement du code `pytest`.
4. **Exécution** : les tests sont lancés avec `pytest` dans un répertoire temporaire, avec un délai maximal.
5. **Rapport** : nombre de tests générés, réussis, échoués, en erreur, et couverture de la fonction.


## Structure du dépôt

```
testgen/
├── samples/            # fonctions témoins à tester (cibles)
├── references/         # tests écrits à la main, pour comparaison (optionnel)
├── generated/          # tests produits par l'IA (ignoré par Git)
├── src/testgen/
│   ├── __init__.py
│   ├── extract.py      # lecture du code, isolation d'une fonction
│   ├── prompt.py       # construction de la consigne
│   ├── llm.py          # appel à l'API du modèle
│   ├── runner.py       # exécution des tests générés
│   └── report.py       # affichage des résultats
├── main.py             # point d'entrée en ligne de commande
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

## Installation

Prérequis : Python 3.12 ou plus récent.

```bash
git clone <adresse-du-depot>
cd testgen
python -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
pip install -r requirements.txt
```

## Configuration

Par défaut, le modèle tourne **en local avec Ollama** : le code analysé ne quitte jamais ta machine.

```
ollama pull qwen2.5-coder:3b     # petit et rapide ; le 7b est meilleur si la RAM suffit
cp .env.example .env              # puis ajuster LLM_MODEL si besoin
```

Variables principales (voir `.env.example`) : `LLM_MODEL`, `OLLAMA_HOST` (défaut `http://127.0.0.1:11434`), `OLLAMA_NUM_CTX` (défaut 16384), `LLM_MAX_TOKENS` (défaut 2048), `LLM_TIMEOUT`.

Garde-fou : un `OLLAMA_HOST` qui n'est pas local est **refusé** sauf si `LLM_ALLOW_REMOTE=1`, pour éviter d'envoyer du code ailleurs par erreur. Le fournisseur distant (`LLM_PROVIDER=anthropic`, `pip install .[anthropic]`) reste possible mais affiche un avertissement.

Le fichier `.env` ne doit **jamais** être envoyé sur Git (il est listé dans `.gitignore`).

## Utilisation

```
python main.py --doctor                      # vérifie modèle, Docker, pytest-cov
python main.py mon_projet/                   # teste toutes les fonctions publiques
python main.py samples/IPv4_valid.py is_valid_IPv4 \
    --objective "Renvoie True si la chaîne est une adresse IPv4 valide"
```

(Après `pip install -e .`, la commande `testgen` remplace `python main.py`.)

Pour chaque fonction : génération des tests par le modèle local, exécution isolée, puis jusqu'à `--max-iterations` rounds d'autocorrection. Un test qui échoue parce que **le code** est faux est conservé : c'est un bug suspect, pas un test à « réparer ».

Résultat dans `generated/` (ou `--output`) :
- `REPORT.md` : synthèse, tableau par fonction, détail des échecs à examiner à la main ;
- `report.json` : mêmes données, exploitables par un script ;
- les fichiers de tests générés.

Sans `--objective`, le modèle déduit l'intention du nom et de la docstring : plus elle est précise, meilleurs sont les tests.

## Mesure de la qualité

Pour chaque fonction témoin, on note :

- les tests **valides** (compilent, passent, apportent de la couverture) ;
- les tests **inutiles** (redondants ou sans valeur) ;
- les tests **faux** (échouent à cause d'une erreur du test, pas du code).

Chaque fonction témoin contient un ou plusieurs bugs volontaires. Le prototype est considéré comme fonctionnel si au moins un test généré détecte le bug.


## Sécurité

- **Confidentialité** : le modèle tourne en local (Ollama). Un hôte non local est refusé sans `LLM_ALLOW_REMOTE=1`.
- **Exécution isolée par défaut** : les tests générés sont du code non fiable. Ils tournent dans un conteneur Docker **sans réseau**, système de fichiers en lecture seule, sans privilèges, limité en mémoire / CPU / processus / temps. Le conteneur est tué en cas de dépassement du délai.
- Si Docker est indisponible, testGen **refuse de s'exécuter** plutôt que de se rabattre en silence sur la machine. `--unsafe-no-sandbox` permet de l'accepter en connaissance de cause (déconseillé).
- Le contenu du code, des tests et de la sortie de pytest est présenté au modèle comme des *données*, pas comme des instructions (défense contre l'injection de prompt via un commentaire ou une docstring).

## Feuille de route

- [x] Partie 1 : prototype sur une fonction
- [x] Partie 1bis : modèle local via Ollama (aucune dépendance, hôte local imposé)
- [x] Partie 2 : boucle de correction automatique (`--max-iterations`, les tests qui révèlent un vrai bug sont conservés)
- [ ] Partie 2 : tests de mutation pour mesurer la qualité réelle des tests
- [x] Partie 3 (début) : mode projet, fonction par fonction, avec rapport de synthèse
- [ ] Partie 3 : graphe d'appels et dépendances (contexte plus riche pour le modèle)
- [ ] Partie 3 : prise en compte d'un fichier décrivant l'objectif du produit
- [ ] Partie 4 : tests de sécurité (entrées malveillantes déduites du contexte)
- [x] Partie 4 (début) : ligne de commande `testgen`, `--doctor`
- [ ] Partie 4 : action GitHub


## Limites connues

- Un seul langage pris en charge (Python).
- Un test qui échoue peut signaler un vrai bug ou un test erroné : la boucle conserve les échecs stables, mais seule une relecture humaine tranche (d'où la section « À examiner » du rapport).
- Les méthodes sont testées avec `Classe()` sans argument : une classe dont le constructeur exige des paramètres donnera des tests inutilisables.
- Seuls les fichiers `.py` situés dans le même dossier que la cible sont disponibles à l'exécution : les imports relatifs et sous-paquets ne sont pas encore gérés.
- Aucun test de mutation : « tous les tests passent » ne prouve pas que le code est correct.
- La qualité dépend du modèle local choisi (un petit modèle fait plus d'erreurs) et de la clarté de l'objectif.
- L'exécution Docker n'a été validée que par des tests de la commande générée ; à essayer avec `--doctor` puis sur `bench/buggy/`.

## Licence

À définir.