"""Dépose un document lu sur l'entrée standard, visible du conseil syndical seul.

Première ligne : une fiche JSON, puis le contenu du fichier tel quel.

    {"titre": "Fiche synthétique", "categorie": "fiche_synthetique",
     "fichier": "fiche.pdf", "date_document": "2026-06-01"}   (sur une ligne)

Champs facultatifs : date_document, valide_jusquau (AAAA-MM-JJ), batiment (nom).
La visibilité n'est pas un champ : l'élargir se fait dans l'app, par un compte.
Mêmes contrôles que le formulaire (type lu sur le contenu, taille, quota) ; un
fichier déjà déposé, même retiré depuis, est refusé : relancer un lot ne crée
pas de double et ne ramène pas un document effacé.
Sans --appliquer, contrôle seul.

    manage.py deposer_document [--appliquer] < fiche-et-fichier
"""

import json
import sys

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from audit.models import Action, journaliser
from copro.models import Batiment
from documents.forms import DocumentForm
from documents.models import Document, Visibilite, empreinte_sha256

FICHE_MAX = 4096
OBLIGATOIRES = {"titre", "categorie", "fichier"}
FACULTATIFS = {"date_document", "valide_jusquau", "batiment"}


def _fiche(ligne):
    if len(ligne) > FICHE_MAX:
        raise CommandError(f"Fiche de plus de {FICHE_MAX} octets.")
    try:
        fiche = json.loads(ligne)
    except (ValueError, RecursionError) as erreur:
        raise CommandError("Première ligne attendue : une fiche JSON.") from erreur
    if not isinstance(fiche, dict):
        raise CommandError("Première ligne attendue : une fiche JSON.")
    if inconnus := fiche.keys() - OBLIGATOIRES - FACULTATIFS:
        raise CommandError(f"Champs refusés : {', '.join(sorted(map(ascii, inconnus)))}.")
    if manquants := OBLIGATOIRES - fiche.keys():
        raise CommandError(f"Champs manquants : {', '.join(sorted(manquants))}.")
    for champ, valeur in fiche.items():
        # Ces textes reviennent dans la sortie, le journal et les pages.
        if not isinstance(valeur, str) or not valeur.strip() or not valeur.isprintable():
            raise CommandError(f"Champ « {champ} » : texte imprimable attendu.")
    return fiche


def controler(flux):
    """Lit et contrôle ; rend le formulaire valide. N'écrit rien."""
    fiche = _fiche(flux.readline(FICHE_MAX + 1))
    contenu = flux.read(settings.DOCUMENT_TAILLE_MAX + 1)
    if not contenu:
        raise CommandError("Fichier vide.")
    donnees = {c: v for c, v in fiche.items() if c not in ("fichier", "batiment")}
    donnees["visibilite"] = Visibilite.CS
    if "batiment" in fiche:
        batiment = Batiment.objects.filter(nom=fiche["batiment"]).first()
        if batiment is None:
            raise CommandError(f"Bâtiment « {fiche['batiment']} » inconnu.")
        donnees["batiment"] = batiment.pk
    form = DocumentForm(donnees, {"fichier": SimpleUploadedFile(fiche["fichier"], contenu)})
    if not form.is_valid():
        details = "; ".join(f"{c} : {' '.join(m)}" for c, m in form.errors.items())
        raise CommandError(details)
    # Empreinte du fichier enregistré : métadonnées de photo déjà retirées.
    if Document.objects.filter(empreinte=empreinte_sha256(form.cleaned_data["fichier"])).exists():
        raise CommandError("Ce fichier a déjà été déposé : refusé.")
    return form


class Command(BaseCommand):
    help = "Dépose un document (fiche JSON puis fichier sur l'entrée standard), visible du CS seul."

    def add_arguments(self, parser):
        parser.add_argument("--appliquer", action="store_true", help="Enregistrer (sinon : contrôle seul)")

    def handle(self, *args, appliquer=False, **options):
        form = controler(sys.stdin.buffer)
        titre = form.cleaned_data["titre"]
        if not appliquer:
            self.stdout.write(f"« {titre} » prêt (relancer avec --appliquer)")
            return
        with transaction.atomic():
            document = form.save()
            journaliser(
                Action.DOCUMENT_DEPOSE,
                acteur_nom="administration du serveur",
                objet=document,
                empreinte=document.empreinte,
                categorie=document.categorie,
                visibilite=document.visibilite,
            )
        self.stdout.write(f"« {titre} » déposé (n° {document.pk})")
