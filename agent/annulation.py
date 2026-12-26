"""Annule un geste de l'agent : remet chaque ligne dans son état d'avant.

Tout ou rien, et refusé dès que quelqu'un a changé ces lignes depuis, ou s'en
est servi : l'annulation n'efface jamais le travail d'un autre. Dans les
journaux en ajout seul, la ligne reste en base et disparaît des écrans
(audit.models.LigneAnnulee). Un mail parti reste parti.
"""

from datetime import timedelta

from django.apps import apps
from django.core import serializers
from django.core.files.storage import default_storage
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, RestrictedError
from django.utils import timezone

from agent.etats import fichiers_crees, photographier
from agent.execution import Refus, compte_agent, transaction_isolee
from agent.models import DUREE_JOURS, Geste
from audit.models import Action, LigneAnnulee, SansAnnulees, journaliser

JOURNAUX = {"incidents.evenement", "echeances.realisation", "eau.releve"}


def _references(modele, pk):
    """Lignes qui pointent vers celle-ci : {(modèle, pk)}."""
    trouvees = set()
    # Relations sans nom inverse (« + ») comprises, sauf les tables de liaison.
    for relation in modele._meta.get_fields(include_hidden=True):
        if not (relation.auto_created and relation.is_relation and not relation.concrete):
            continue
        autre = relation.related_model
        if autre._meta.auto_created:
            continue
        pks = autre._base_manager.filter(**{relation.field.name: pk}).values_list("pk", flat=True)
        trouvees |= {(autre._meta.label_lower, p) for p in pks}
    return trouvees


def _defaire_creations(crees):
    for cle in crees:
        for autre in _references(apps.get_model(cle[0]), cle[1]) - crees:
            if not LigneAnnulee.objects.filter(modele=autre[0], objet_id=autre[1]).exists():
                raise Refus(f"{cle[0]} n° {cle[1]} a servi depuis ({autre[0]} n° {autre[1]}).")
    restants = {cle for cle in crees if cle[0] not in JOURNAUX}
    avance = True
    while restants and avance:
        avance = False
        for cle in sorted(restants):
            modele = apps.get_model(cle[0])
            if _references(modele, cle[1]):
                continue
            modele._base_manager.filter(pk=cle[1]).delete()
            restants.discard(cle)
            avance = True
    # Ce qui reste est un journal, ou une ligne qu'un journal retient.
    masques = restants | {cle for cle in crees if cle[0] in JOURNAUX}
    for modele, pk in sorted(masques):
        if not isinstance(apps.get_model(modele)._default_manager, SansAnnulees):
            raise Refus(f"{modele} n° {pk} est retenu par un journal.")
        LigneAnnulee.objects.create(modele=modele, objet_id=pk)
    return masques


def _remettre(etat):
    ligne = {"model": etat["modele"], "pk": etat["pk"], "fields": etat["avant"]}
    for objet in serializers.deserialize("python", [ligne]):
        objet.save()  # enregistrement brut : ni date automatique, ni contrôle rejoué


def annuler(numero, appliquer=False):
    """Rend (geste, lignes masquées). Sans `appliquer`, contrôle seul."""
    utilisateur = compte_agent()
    with transaction_isolee():
        geste = Geste.objects.select_for_update().filter(pk=numero).first()
        if geste is None:
            raise Refus(f"geste n° {numero} inconnu, ou de plus de {DUREE_JOURS} jours.")
        if geste.annule_le:
            raise Refus(f"geste n° {numero} déjà annulé.")
        depart = photographier()
        attendu = dict(depart)
        for etat in geste.etats:
            cle = (etat["modele"], etat["pk"])
            if depart.get(cle) != etat["apres"]:
                raise Refus(f"{cle[0]} n° {cle[1]} a changé depuis : annulez d'abord ce qui a suivi.")
            if cle[0] == "eau.releve" and etat["apres"]["corrige"]:
                raise Refus("la correction d'un relevé d'eau se défait par une nouvelle correction.")
            attendu[cle] = etat["avant"]
        crees = {(e["modele"], e["pk"]) for e in geste.etats if e["avant"] is None}
        try:
            with transaction.atomic():
                masques = _defaire_creations(crees)
                for etat in geste.etats:
                    if etat["avant"] is not None:
                        _remettre(etat)
        except (ProtectedError, RestrictedError, IntegrityError) as erreur:
            raise Refus("d'autres données dépendent de ce geste.") from erreur
        for cle in masques:
            attendu[cle] = depart[cle]
        if photographier() != {cle: champs for cle, champs in attendu.items() if champs is not None}:
            raise Refus("l'état d'avant ne se retrouve pas à l'identique.")
        if not appliquer:
            transaction.set_rollback(True)
            return geste, masques
        geste.annule_le = timezone.now()
        geste.save(update_fields=["annule_le"])
        journaliser(Action.AGENT_ANNULATION, acteur=utilisateur, objet=geste)
        masquees = [e for e in geste.etats if (e["modele"], e["pk"]) in masques]
        gardes = set(fichiers_crees(masquees))
        for nom in fichiers_crees(geste.etats):
            if nom not in gardes:
                transaction.on_commit(lambda nom=nom: default_storage.delete(nom))
    return geste, masques


def purger(maintenant=None):
    """Oublie les états de plus de DUREE_JOURS et efface les fichiers retirés
    qu'ils gardaient. Rend le nombre de gestes oubliés."""
    limite = (maintenant or timezone.now()) - timedelta(days=DUREE_JOURS)
    nombre = 0
    for geste in Geste.objects.filter(cree_le__lt=limite):
        with transaction.atomic():
            if not geste.annule_le:
                for nom in geste.fichiers:
                    transaction.on_commit(lambda nom=nom: default_storage.delete(nom))
            geste.delete()
        nombre += 1
    return nombre
