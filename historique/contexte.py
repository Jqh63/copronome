"""Dit à la base qui fait le geste en cours, et depuis quelle page."""

import uuid
from contextlib import contextmanager

from django.db import DatabaseError, connection

NOMS = ("geste", "acteur", "origine")


def _declarer(*valeurs):
    with connection.cursor() as curseur:
        appels = ", ".join(f"set_config('copronome.{nom}', %s, false)" for nom in NOMS)
        curseur.execute(f"SELECT {appels}", valeurs)  # noqa: S608 — noms fixes ci-dessus


@contextmanager
def geste(acteur, origine):
    """Réunit les écritures du bloc en un geste ; rend son identifiant."""
    identifiant = uuid.uuid4().hex
    if connection.vendor != "postgresql":
        yield identifiant
        return
    _declarer(identifiant, str(acteur.pk) if acteur is not None else "", origine[:100])
    try:
        yield identifiant
    finally:
        # La connexion sert ensuite à quelqu'un d'autre : à défaut de l'effacer,
        # on la ferme (transaction en échec : le retour arrière efface).
        if not connection.needs_rollback:
            try:
                _declarer("", "", "")
            except DatabaseError:
                connection.close()


class HistoriqueGestes:
    """Une requête qui écrit = un geste, au nom du compte connecté."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.geste = None
        try:
            return self.get_response(request)
        finally:
            if request.geste is not None:
                request.geste.__exit__(None, None, None)

    def process_view(self, request, vue, args, kwargs):
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return
        acteur = request.user if request.user.is_authenticated else None
        # Le nom de la page, jamais son adresse : elle peut porter un jeton.
        en_cours = geste(acteur, request.resolver_match.view_name or "")
        en_cours.__enter__()
        request.geste = en_cours
