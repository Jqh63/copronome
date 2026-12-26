"""Lecture de l'historique : un geste, et ce qu'il a changé en clair."""

from django.apps import apps
from django.db.models import Count, Max, Min

from historique.models import Ligne


def derniers(acteur=None):
    """Gestes du plus récent au plus ancien ; `numero` = sa première ligne."""
    lignes = Ligne.objects.order_by()
    if acteur is not None:
        lignes = lignes.filter(acteur_id=acteur.pk)
    return (
        lignes.values("geste", "origine", "acteur_id")
        .annotate(numero=Min("pk"), le=Min("cree_le"), nombre=Count("pk"), annulation=Max("annule"))
        .order_by("-numero")
    )


def _modeles():
    return {m._meta.db_table: m for m in apps.get_models(include_auto_created=True)}


def libelle(ligne):
    """« échéance « Extincteurs » » : de quoi reconnaître la ligne."""
    modele = _modeles().get(ligne.table_nom)
    etat = ligne.apres or ligne.avant or {}
    nom = next((etat[c] for c in ("titre", "nom", "numero", "username", "email") if etat.get(c)), None)
    genre = str(modele._meta.verbose_name) if modele else ligne.table_nom
    return f"{genre} « {nom} »" if nom else f"{genre} n° {ligne.objet_id}"


def _texte(v):
    """Absent et texte vide se lisent pareil ; 0 et « non » restent des valeurs."""
    if v is None or v == "":
        return "(vide)"
    return {True: "oui", False: "non"}[v] if isinstance(v, bool) else str(v)


def changements(ligne):
    """[(champ, avant, après)] pour les seuls champs qui diffèrent, textes prêts à lire."""
    modele = _modeles().get(ligne.table_nom)
    noms = {c.column: str(c.verbose_name) for c in modele._meta.concrete_fields} if modele else {}
    avant, apres = ligne.avant or {}, ligne.apres or {}
    return [
        (noms.get(c, c), _texte(avant.get(c)), _texte(apres.get(c)))
        for c in sorted(avant.keys() | apres.keys())
        if c != "id" and _texte(avant.get(c)) != _texte(apres.get(c))
    ]
