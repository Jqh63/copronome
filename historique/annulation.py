"""Annule un geste : remet chaque ligne dans son état d'avant (base.sql).

Tout ou rien, et refusé dès que quelqu'un a changé ces lignes depuis, ou s'en
est servi : l'annulation n'efface jamais le travail d'un autre. Elle est
elle-même un geste, qui s'annule. Un mail parti reste parti.
"""

from datetime import timedelta

from django.apps import apps
from django.core.files.storage import default_storage
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import FileField
from django.utils import timezone

from ag.models import AssembleeGenerale, Resolution, Votant
from audit.models import Action, journaliser
from historique.models import Ligne

# Un fichier retiré reste sur le disque ce temps-là, pour que le retrait s'annule.
FICHIERS_JOURS = 90


class Refus(Exception):
    """Demande refusée : rien n'a changé."""


def lignes_du_geste(numero):
    """Lignes du geste qui contient cette ligne d'historique (vide : inconnu)."""
    ligne = Ligne.objects.filter(pk=numero).first()
    return list(Ligne.objects.filter(geste=ligne.geste)) if ligne else []


def gestes_annules():
    """Identifiants des gestes défaits, une annulation annulée ne comptant plus."""
    defaits_par = {}
    for annule, geste in Ligne.objects.exclude(annule="").values_list("annule", "geste").distinct():
        defaits_par.setdefault(annule, set()).add(geste)

    def est_annule(geste):
        return any(not est_annule(autre) for autre in defaits_par.get(geste, ()))

    return {geste for geste in defaits_par if est_annule(geste)}


def _assemblees(lignes):
    """Assemblées dont ces lignes portent le contenu (les envois se notent aussi après clôture)."""
    ids, resolutions, votants = set(), set(), set()
    for ligne in lignes:
        etat = ligne.apres or ligne.avant or {}
        if ligne.table_nom == "ag_assembleegenerale":
            ids.add(ligne.objet_id)
        elif ligne.table_nom in ("ag_resolution", "ag_votant"):
            ids.add(etat.get("assemblee_id"))
        elif ligne.table_nom == "ag_vote":
            resolutions.add(etat.get("resolution_id"))
        elif ligne.table_nom == "ag_votant_personnes":
            votants.add(etat.get("votant_id"))
    ids |= set(Resolution.objects.filter(pk__in=resolutions).values_list("assemblee", flat=True))
    ids |= set(Votant.objects.filter(pk__in=votants).values_list("assemblee", flat=True))
    return ids


def _refuser_assemblee_close(lignes):
    for ligne in lignes:
        if ligne.table_nom == "ag_assembleegenerale" and ligne.avant and ligne.apres:
            if ligne.avant.get("close_le") != ligne.apres.get("close_le"):
                raise Refus("la clôture d'une assemblée se défait depuis sa page, avec un motif.")
    ids = _assemblees(lignes)
    # Verrou : une clôture en cours finit d'abord.
    if ids and any(a.close_le for a in AssembleeGenerale.objects.select_for_update().filter(pk__in=ids)):
        raise Refus("cette assemblée est clôturée : plus rien n'y change.")


def champs_fichier():
    """{table: colonnes de fichier}"""
    return {
        modele._meta.db_table: colonnes
        for modele in apps.get_models()
        if (colonnes := [c.column for c in modele._meta.concrete_fields if isinstance(c, FileField)])
    }


def fichiers(etats, table):
    """Fichiers nommés par ces états d'une table."""
    return {etat[c] for etat in etats if etat for c in champs_fichier().get(table, ()) if etat.get(c)}


def volume_sans_fiche():
    """Place des fichiers dont la fiche n'existe plus (dépôt annulé) et que la
    purge n'a pas encore effacés : sans elle, déposer puis annuler contourne le quota."""
    total = 0
    for table, colonnes in champs_fichier().items():
        cites = set()
        for etats in Ligne.objects.filter(table_nom=table).values_list("avant", "apres"):
            cites |= fichiers(etats, table)
        modele = next(m for m in apps.get_models() if m._meta.db_table == table)
        cites -= {nom for ligne in modele._base_manager.values_list(*colonnes) for nom in ligne}
        total += sum(default_storage.size(nom) for nom in cites if default_storage.exists(nom))
    return total


def _verifier_fichiers(lignes):
    for ligne in lignes:
        manquants = fichiers([ligne.avant], ligne.table_nom)
        if any(not default_storage.exists(nom) for nom in manquants):
            raise Refus("le fichier a été effacé pour de bon.")


def annuler(numero, acteur, appliquer=False, les_siens=False):
    """Rend les lignes remises. Sans `appliquer`, contrôle seul : tout est joué
    puis défait. `les_siens` : refuse le geste d'un autre. À appeler dans un
    `historique.contexte.geste`, qui signe l'annulation."""
    lignes = lignes_du_geste(numero)
    if not lignes:
        raise Refus(f"geste n° {numero} inconnu, ou de plus de 12 mois.")
    if les_siens and any(ligne.acteur_id != acteur.pk for ligne in lignes):
        raise Refus("ce geste est celui de quelqu'un d'autre.")
    if lignes[0].geste in gestes_annules():
        raise Refus(f"geste n° {numero} déjà annulé.")
    with transaction.atomic():
        _refuser_assemblee_close(lignes)
        _verifier_fichiers(lignes)
        try:
            with transaction.atomic(), connection.cursor() as curseur:
                curseur.execute("SELECT historique_annuler(%s)", [lignes[0].geste])
        except IntegrityError as erreur:
            raise Refus("d'autres données s'en servent depuis.") from erreur
        except DatabaseError as erreur:
            if getattr(erreur.__cause__, "sqlstate", "") != "P0001":  # RAISE de base.sql
                raise
            raise Refus(f"{erreur.__cause__.diag.message_primary}.") from erreur
        if appliquer:
            journaliser(Action.GESTE_ANNULE, acteur=acteur, geste=lignes[0].pk, lignes=len(lignes))
        else:
            transaction.set_rollback(True)
    return lignes


def purger():
    """Oublie l'historique de plus de 12 mois, et efface les fichiers retirés
    depuis plus de FICHIERS_JOURS. Rend (lignes oubliées, fichiers effacés)."""
    if connection.vendor != "postgresql":
        return 0, 0
    limite = timezone.now() - timedelta(days=FICHIERS_JOURS)
    a_effacer = set()
    for table, colonnes in champs_fichier().items():
        lignes = Ligne.objects.filter(table_nom=table)
        cites = {True: set(), False: set()}
        for cree_le, avant, apres in lignes.values_list("cree_le", "avant", "apres"):
            cites[cree_le < limite] |= fichiers([avant, apres], table)
        modele = next(m for m in apps.get_models() if m._meta.db_table == table)
        vivants = modele._base_manager.all()
        if table == "documents_document":
            vivants = vivants.filter(retire_le__isnull=True)
        en_service = {nom for ligne in vivants.values_list(*colonnes) for nom in ligne}
        a_effacer |= cites[True] - cites[False] - en_service
    effaces = [nom for nom in a_effacer if default_storage.exists(nom)]
    for nom in effaces:
        default_storage.delete(nom)
    with connection.cursor() as curseur:
        curseur.execute("SELECT historique_purger()")
        return curseur.fetchone()[0], len(effaces)


def effacer(table, pk):
    """L'effacement d'une fiche ou d'un compte vaut pour son historique."""
    if connection.vendor == "postgresql":
        with connection.cursor() as curseur:
            curseur.execute("SELECT historique_effacer(%s, %s)", [table, pk])
