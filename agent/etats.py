"""Photographie des données métier, pour savoir ce qu'un geste a changé.

Comparer deux photographies voit tout, y compris les écritures en masse
(`update`, `bulk_create`) qui n'émettent aucun signal. Une instance = une
copropriété : quelques milliers de lignes, relues en une fraction de seconde.
"""

import json

from django.apps import apps
from django.core import serializers
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models

APPS = ("copro", "acces", "incidents", "documents", "echeances", "agenda", "eau", "ag")
# Lien iCal personnel : jamais touché par l'agent.
EXCLUS = {"agenda.jetonagenda"}


def modeles():
    for app in APPS:
        for modele in apps.get_app_config(app).get_models():
            if modele._meta.label_lower not in EXCLUS:
                yield modele


def photographier():
    """{(modèle, pk): champs}, valeurs telles que le JSON les rendra."""
    lignes = {}
    for modele in modeles():
        for ligne in serializers.serialize("python", modele._base_manager.order_by("pk")):
            champs = json.loads(json.dumps(ligne["fields"], cls=DjangoJSONEncoder))
            lignes[(ligne["model"], ligne["pk"])] = champs
    return lignes


def comparer(avant, apres):
    return [
        {"modele": cle[0], "pk": cle[1], "avant": avant.get(cle), "apres": apres.get(cle)}
        for cle in sorted(avant.keys() | apres.keys())
        if avant.get(cle) != apres.get(cle)
    ]


def fichiers_crees(etats):
    """Fichiers écrits par les lignes créées."""
    noms = []
    for etat in etats:
        if etat["avant"] is not None:
            continue
        for champ in apps.get_model(etat["modele"])._meta.concrete_fields:
            if isinstance(champ, models.FileField) and etat["apres"][champ.name]:
                noms.append(etat["apres"][champ.name])
    return noms
