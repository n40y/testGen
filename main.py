# ============================================================================
# main.py
#
# Point d'entrée pratique, sans installation :
#
#   python main.py samples/IPv4_valid.py is_valid_IPv4 --objective "..."
#   python main.py mon_projet/
#   python main.py --doctor
#
# Une fois installé (pip install -e .), la commande « testgen » fait la même chose.
# ============================================================================

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from testgen.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
