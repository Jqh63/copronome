"""Première saisie des propriétaires, depuis un tableau collé dans l'application.

Une ligne par propriétaire et par lot, colonnes séparées par des tabulations
(ce que donne un copier-coller depuis un tableur). Tout ou rien, et seulement
pour des lots sans propriétaire connu : une vente passe par `changer`.

Le tableau porte des données personnelles : il ne passe ni par le canal
d'exploitation ni par un fichier du serveur, seulement par cette page.
"""

import csv
import datetime
import io
import re
from collections import defaultdict
from fractions import Fraction

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from audit.models import Action, journaliser
from copro.models import Detention, Lot, Personne
from copro.proprietaires import Nature, Titre, ouvrir, verifier_titres

OBLIGATOIRES = ("lot", "nom", "depuis")
COLONNES = (
    "lot",
    "nom",
    "prenom",
    "type",
    "email",
    "telephone",
    "adresse",
    "nature",
    "part",
    "depuis",
)
COORDONNEES = {"email": "email", "telephone": "telephone", "adresse": "adresse_postale"}
ERREURS_MAX = 20


def lire_part(texte):
    """« 1/2 » -> Fraction ; vide = 1."""
    if not texte:
        return Fraction(1)
    lu = re.fullmatch(r"([0-9]{1,6})\s*/\s*([0-9]{1,6})", texte)
    if not lu and texte != "1":
        raise ValidationError(f"Part « {texte} » : écrivez par exemple 1/2.")
    numerateur, denominateur = (int(lu[1]), int(lu[2])) if lu else (1, 1)
    if not 0 < numerateur <= denominateur:
        raise ValidationError(f"Part « {texte} » : attendue entre 0 et 1.")
    return Fraction(numerateur, denominateur)


def _date(texte):
    for forme in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            date = datetime.datetime.strptime(texte, forme).date()
        except ValueError:
            continue
        if date > timezone.localdate():
            raise ValidationError(f"Date « {texte} » dans le futur.")
        return date
    raise ValidationError(f"Date « {texte} » : écrivez JJ/MM/AAAA.")


def _nature(texte, part):
    if not texte:
        return Nature.PLEINE_PROPRIETE if part == 1 else Nature.INDIVISION
    natures = {slugify(libelle): valeur for valeur, libelle in Nature.choices}
    try:
        return natures[slugify(texte.replace("_", "-"))]
    except KeyError:
        raise ValidationError(f"Nature « {texte} » : {', '.join(Nature.labels)}.") from None


def _type(texte):
    genre = slugify(texte) or Personne.Type.PHYSIQUE
    if genre not in Personne.Type.values:
        raise ValidationError(f"Type « {texte} » : physique ou morale.")
    return genre


def _lignes(texte):
    lecteur = csv.reader(io.StringIO(texte, newline=""), delimiter="\t")
    try:
        lignes = [[c.strip() for c in ligne] for ligne in lecteur]
    except csv.Error:
        raise ValidationError("Tableau illisible : copiez-le depuis un tableur.") from None
    lignes = [(n, ligne) for n, ligne in enumerate(lignes, start=1) if any(ligne)]
    if not lignes:
        raise ValidationError("Le tableau est vide.")
    entetes = [slugify(e) for e in lignes[0][1]]
    if inconnues := [e for e in entetes if e not in COLONNES]:
        raise ValidationError(f"Colonnes inconnues : {', '.join(inconnues)}. Voir la liste ci-dessus.")
    if manquantes := [c for c in OBLIGATOIRES if c not in entetes]:
        raise ValidationError(f"Colonnes manquantes en première ligne : {', '.join(manquantes)}.")
    if len(set(entetes)) != len(entetes):
        raise ValidationError("Une colonne est présente deux fois.")
    if len(lignes) == 1:
        raise ValidationError("Aucune ligne sous les noms de colonnes.")
    for n, ligne in lignes[1:]:
        if any(ligne[len(entetes) :]):
            raise ValidationError(f"Ligne {n} : plus de cases que de noms de colonnes.")
        # Un tableur n'écrit pas toujours les cases vides de fin de ligne.
        cases = (ligne + [""] * len(entetes))[: len(entetes)]
        yield n, (dict.fromkeys(COLONNES, "") | dict(zip(entetes, cases, strict=True)))


class _Personnes:
    """Une fiche par (type, nom, prénom) : ses coordonnées peuvent n'être
    écrites qu'une fois, mais jamais se contredire (homonymes ou faute)."""

    def __init__(self):
        self.fiches = {}

    def trouver(self, ligne):
        genre = _type(ligne["type"])
        nom, prenom = " ".join(ligne["nom"].split()), " ".join(ligne["prenom"].split())
        cle = (genre, nom.casefold(), prenom.casefold())
        personne = self.fiches.get(cle) or Personne(type=genre, nom=nom, prenom=prenom)
        for colonne, champ in COORDONNEES.items():
            valeur, connue = ligne[colonne], getattr(personne, champ)
            if valeur and connue and valeur != connue:
                raise ValidationError(
                    f"{personne} a deux valeurs différentes pour « {colonne} ». "
                    "Si ce sont deux personnes, distinguez-les par le prénom."
                )
            if valeur:
                setattr(personne, champ, valeur)
        personne.full_clean()
        personne.save()
        self.fiches[cle] = personne
        return personne


def _enregistrer(texte):
    """[(lot, titres, date)] enregistrés, ou ValidationError avec chaque ligne fautive."""
    lots = {lot.numero: lot for lot in Lot.objects.select_for_update().order_by("pk")}
    occupes = set(Detention.objects.values_list("lot__numero", flat=True))
    personnes, par_lot, erreurs = _Personnes(), defaultdict(list), []
    for n, ligne in _lignes(texte):
        try:
            lot = lots.get(ligne["lot"])
            if lot is None:
                raise ValidationError(f"Lot « {ligne['lot']} » inconnu.")
            if lot.numero in occupes:
                raise ValidationError(f"Le lot {lot.numero} a déjà un propriétaire : utilisez « Changer ».")
            part = lire_part(ligne["part"])
            titre = Titre(personnes.trouver(ligne), _nature(ligne["nature"], part), part)
            par_lot[lot].append((titre, _date(ligne["depuis"])))
        except ValidationError as erreur:
            erreurs.append(f"Ligne {n} : {' '.join(erreur.messages)}")
    resultat = []
    # Les totaux ne se jugent que si toutes les lignes sont lues.
    for lot, entrees in par_lot.items() if not erreurs else ():
        titres, dates = [t for t, _ in entrees], {d for _, d in entrees}
        try:
            verifier_titres(titres)
            if len(dates) > 1:
                raise ValidationError("une seule date « depuis » par lot (la plus récente).")
        except ValidationError as erreur:
            erreurs.append(f"Lot {lot.numero} : {' '.join(erreur.messages)}")
            continue
        [date] = dates
        ouvrir(lot, date, titres)
        resultat.append((lot, titres, date))
    if erreurs:
        reste = len(erreurs) - ERREURS_MAX
        raise ValidationError(erreurs[:ERREURS_MAX] + ([f"… et {reste} autres."] if reste > 0 else []))
    return resultat


def importer(texte, acteur, appliquer=False):
    """Contrôle le tableau et, si `appliquer`, l'enregistre. Rend le résultat à
    montrer : [(lot, titres, date)]."""
    with transaction.atomic():
        resultat = _enregistrer(texte)
        if appliquer:
            journaliser(
                Action.PROPRIETAIRES_IMPORTES,
                acteur=acteur,
                lots=len(resultat),
                personnes=len({t.personne.pk for _, titres, _ in resultat for t in titres}),
            )
        else:
            transaction.set_rollback(True)
    return resultat
