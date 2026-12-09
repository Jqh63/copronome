"""Bornes de ressources du compose d'une instance (lu en texte : PyYAML
n'est pas une dépendance du projet)."""

import re
from pathlib import Path

COMPOSE = Path(__file__).resolve().parent.parent / "compose.yaml"


def _bloc_x_app():
    texte = COMPOSE.read_text()
    debut = texte.index("x-app: &app\n")
    fin = texte.index("\nservices:\n", debut)
    return texte[debut:fin], texte


def test_memoire_bornee_sans_swap_pour_tous_les_services():
    """Scan du lot 1 : sans borne, une fuite ou un document piégé dans une
    instance épuise la mémoire du serveur partagé (cluster Postgres, frontal,
    autres instances). memswap_limit = mem_limit : pas de swap en plus."""
    bloc, texte = _bloc_x_app()
    memoire = re.search(r"^  mem_limit: (\S+)$", bloc, re.M)
    swap = re.search(r"^  memswap_limit: (\S+)$", bloc, re.M)
    assert memoire and swap, "x-app doit porter mem_limit et memswap_limit"
    assert memoire.group(1) == swap.group(1)
    services = re.findall(r"^  (\w+):\n    <<: \*app$", texte, re.M)
    assert set(services) == {"migrer", "app", "rappels"}
