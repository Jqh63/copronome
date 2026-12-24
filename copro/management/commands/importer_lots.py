"""Crée les bâtiments, lots et tantièmes depuis un tableau TSV lu sur l'entrée standard.

Colonnes : numero, batiment, type (logement, parking, cave, local, autre), puis
une colonne « <nom de la clé>|<base> » par clé de répartition ; case vide ou 0 =
lot hors de la clé. Aucune colonne de personne : toute autre colonne est refusée,
les copropriétaires se saisissent à part.

Tout ou rien, sur une base sans lot. Sans --appliquer, contrôle seul.

    manage.py importer_lots [--appliquer] < lots.tsv
"""

import csv
import sys

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from copro.models import Batiment, CleRepartition, Lot, Tantieme

FIXES = ["numero", "batiment", "type"]


def _valider(objet, ou, **options):
    try:
        objet.full_clean(**options)
    except ValidationError as erreur:
        raise CommandError(f"{ou} : {' '.join(erreur.messages)}") from erreur


def _entier(texte, ou):
    if not (texte.isascii() and texte.isdigit()):
        raise CommandError(f"{ou} : nombre entier attendu, lu « {texte} ».")
    return int(texte)


def _cles(entetes):
    cles = []
    for entete in entetes:
        nom, barre, base = entete.rpartition("|")
        if not barre:
            raise CommandError(f"Colonne « {entete} » refusée : attendu « <clé>|<base> ».")
        cle = CleRepartition(nom=nom.strip(), base=_entier(base.strip(), f"Clé « {nom} »"))
        _valider(cle, f"Clé « {nom} »")
        cle.save()
        cles.append(cle)
    return cles


def importer(flux):
    """Enregistre le tableau ; rend (nombre de lots, clés). À appeler dans une transaction."""
    if Lot.objects.exists():
        raise CommandError("La base contient déjà des lots : import refusé.")
    lignes = [[c.strip() for c in ligne] for ligne in csv.reader(flux, delimiter="\t") if any(ligne)]
    if not lignes or lignes[0][:3] != FIXES:
        raise CommandError(f"Première ligne attendue : {', '.join(FIXES)}, puis les clés.")
    if len(lignes) == 1:
        raise CommandError("Aucun lot dans le tableau.")
    cles = _cles(lignes[0][3:])
    batiments = {b.nom: b for b in Batiment.objects.all()}
    totaux = dict.fromkeys(cles, 0)
    for n, ligne in enumerate(lignes[1:], start=2):
        ou = f"Ligne {n}"
        if len(ligne) != len(lignes[0]):
            raise CommandError(f"{ou} : {len(ligne)} colonnes, {len(lignes[0])} attendues.")
        numero, nom, genre = ligne[:3]
        if nom not in batiments:
            batiment = Batiment(nom=nom, ordre=len(batiments))
            _valider(batiment, ou)
            batiment.save()
            batiments[nom] = batiment
        lot = Lot(numero=numero, batiment=batiments[nom], type=genre)
        _valider(lot, ou)
        lot.save()
        for cle, texte in zip(cles, ligne[3:], strict=True):
            valeur = _entier(texte or "0", f"{ou}, clé « {cle} »")
            if valeur:
                Tantieme.objects.create(lot=lot, cle=cle, valeur=valeur)
                totaux[cle] += valeur
    for cle, total in totaux.items():
        if total != cle.base:
            raise CommandError(f"Clé « {cle} » : {total} tantièmes attribués, {cle.base} attendus.")
    return len(lignes) - 1, cles


class Command(BaseCommand):
    help = "Importe les lots et leurs tantièmes depuis un tableau TSV (entrée standard, base sans lot)."

    def add_arguments(self, parser):
        parser.add_argument("--appliquer", action="store_true", help="Enregistrer (sinon : contrôle seul)")

    def handle(self, *args, appliquer=False, **options):
        with transaction.atomic():
            nombre, cles = importer(sys.stdin)
            if not appliquer:
                transaction.set_rollback(True)
        verbe = "importés" if appliquer else "prêts (relancer avec --appliquer)"
        self.stdout.write(f"{nombre} lots {verbe}, {len(cles)} clés complètes")
