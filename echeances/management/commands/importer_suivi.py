"""Saisit l'identité de la copropriété et des échéances depuis un JSON lu sur
l'entrée standard, avec les contrôles des formulaires de l'app.

    {"copropriete": {"nom": "...", "commune": "...", "code_insee": "99999"},
     "echeances": [{"titre": "...", "type": "assurance", "prochaine_le": "2027-01-31",
                    "periodicite_mois": 12, "rappel_jours": 60}]}

Les deux parties sont facultatives. Rien de déjà saisi n'est modifié : une
identité différente, ou une échéance de même titre (même close), refuse tout.
Bâtiment et partie commune ne se fixent que dans l'app. Tout ou rien ; sans
--appliquer, contrôle seul.

    manage.py importer_suivi [--appliquer] < suivi.json
"""

import json
import sys

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from audit.models import Action, journaliser
from copro.models import Copropriete
from copro.views import IdentiteForm
from echeances.forms import EcheanceForm
from echeances.models import Echeance

CHAMPS_IDENTITE = {"nom", "commune", "code_insee", "adresse", "immatriculation"}
CHAMPS_ECHEANCE = {
    "titre",
    "type",
    "prochaine_le",
    "periodicite_mois",
    "rappel_jours",
    "reference",
    "notes",
}


def _objet(valeur, champs, ou):
    if not isinstance(valeur, dict):
        raise CommandError(f"{ou} : objet JSON attendu.")
    if inconnus := valeur.keys() - champs:
        raise CommandError(f"{ou} : champs refusés : {', '.join(sorted(map(ascii, inconnus)))}.")
    for champ, v in valeur.items():
        entier = champ in ("periodicite_mois", "rappel_jours")
        if type(v) is not (int if entier else str) or (not entier and not v.isprintable()):
            attendu = "nombre entier" if entier else "texte imprimable"
            raise CommandError(f"{ou} : champ « {champ} » : {attendu} attendu.")
    return valeur


def _valide(form, ou):
    if not form.is_valid():
        details = "; ".join(f"{c} : {' '.join(m)}" for c, m in form.errors.items())
        raise CommandError(f"{ou} : {details}")
    return form


def importer(texte):
    """Enregistre ; rend les lignes du compte rendu. À appeler dans une transaction."""
    try:
        racine = json.loads(texte)
    except (ValueError, RecursionError) as erreur:
        raise CommandError("JSON attendu sur l'entrée standard.") from erreur
    if not isinstance(racine, dict) or not racine or racine.keys() - {"copropriete", "echeances"}:
        raise CommandError("Attendu : « copropriete » et/ou « echeances », rien d'autre.")
    rendu = []
    if "copropriete" in racine:
        fiche = _objet(racine["copropriete"], CHAMPS_IDENTITE, "Copropriété")
        actuelle = Copropriete.courante()
        form = _valide(IdentiteForm(fiche, instance=actuelle), "Copropriété")
        if actuelle is None:
            copropriete = form.save()
            changes = {c: ["", str(form.cleaned_data[c])] for c in form.changed_data}
            journaliser(
                Action.COPROPRIETE_MODIFIEE,
                acteur_nom="administration du serveur",
                objet=copropriete,
                champs=changes,
            )
            rendu.append(f"copropriété « {copropriete} »")
        elif form.has_changed():
            raise CommandError("Copropriété déjà saisie avec d'autres valeurs : la modifier dans l'app.")
        else:
            rendu.append("copropriété déjà saisie, identique")
    echeances = racine.get("echeances", [])
    if not isinstance(echeances, list):
        raise CommandError("« echeances » : liste attendue.")
    for n, brut in enumerate(echeances, start=1):
        ou = f"Échéance {n}"
        form = _valide(EcheanceForm({"rappel_jours": 30} | _objet(brut, CHAMPS_ECHEANCE, ou)), ou)
        if Echeance.objects.filter(titre__iexact=form.cleaned_data["titre"]).exists():
            raise CommandError(f"{ou} : « {form.cleaned_data['titre']} » existe déjà.")
        e = form.save()
        rendu.append(f"{e.prochaine_le:%d/%m/%Y} {e.titre} (rappel le {e.date_rappel():%d/%m/%Y})")
    return rendu


class Command(BaseCommand):
    help = "Saisit l'identité et des échéances (JSON sur l'entrée standard)."

    def add_arguments(self, parser):
        parser.add_argument("--appliquer", action="store_true", help="Enregistrer (sinon : contrôle seul)")

    def handle(self, *args, appliquer=False, **options):
        with transaction.atomic():
            rendu = importer(sys.stdin.read())
            if not appliquer:
                transaction.set_rollback(True)
        for ligne in rendu:
            self.stdout.write(ligne)
        self.stdout.write("enregistré" if appliquer else "contrôle seul : rien d'enregistré (--appliquer)")
