"""Propriétaires des lots : vente, succession, correction d'une erreur.

Un changement ferme les droits en cours la veille et en ouvre de nouveaux à la
date donnée : l'historique reste, et la feuille de présence d'une assemblée se
lit à sa date. Le journal, en ajout seul, ne reçoit jamais un nom ni une
coordonnée (seulement des numéros de fiche) : la purge doit pouvoir les effacer.
"""

import datetime
from dataclasses import dataclass
from fractions import Fraction

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.models import Action, journaliser
from copro.models import Detention, Lot, Personne

Nature = Detention.Nature
VEILLE = datetime.timedelta(days=1)


@dataclass(frozen=True)
class Titre:
    """Droit d'une personne sur un lot, avant enregistrement."""

    personne: Personne
    nature: str
    part: Fraction


def verifier_titres(titres):
    """Les droits réunis font la pleine propriété du lot, ni plus ni moins."""
    if not titres:
        raise ValidationError("Indiquez au moins un propriétaire.")
    if len({(t.personne.pk, t.nature) for t in titres}) != len(titres):
        raise ValidationError("La même personne est indiquée deux fois avec le même droit.")
    if any(t.nature == Nature.PLEINE_PROPRIETE and t.part != 1 for t in titres):
        raise ValidationError("À plusieurs, le droit de chacun est « Indivision », avec sa part.")

    def total(*natures):
        return sum((t.part for t in titres if t.nature in natures), Fraction(0))

    entiere = total(Nature.PLEINE_PROPRIETE, Nature.INDIVISION)
    usufruit, nue = total(Nature.USUFRUIT), total(Nature.NUE_PROPRIETE)
    if usufruit != nue:
        raise ValidationError(f"L'usufruit ({usufruit}) et la nue-propriété ({nue}) doivent être égaux.")
    if entiere + usufruit != 1:
        raise ValidationError(f"Les parts font {entiere + usufruit} au lieu de 1.")


def _verrouiller(lots):
    # Toujours dans le même ordre : deux changements croisés ne se bloquent pas.
    return list(Lot.objects.select_for_update().filter(pk__in=[lot.pk for lot in lots]).order_by("pk"))


def ouvrir(lot, date, titres):
    for titre in titres:
        Detention.objects.create(
            personne=titre.personne,
            lot=lot,
            nature=titre.nature,
            quote_part_numerateur=titre.part.numerator,
            quote_part_denominateur=titre.part.denominator,
            debut=date,
        )


@transaction.atomic
def changer(lots, date, titres, acteur):
    """Donne ces lots à de nouveaux propriétaires à partir de `date`. Tout ou rien."""
    verifier_titres(titres)
    if date > timezone.localdate():
        raise ValidationError("La date est dans le futur : enregistrez le changement une fois l'acte signé.")
    for lot in _verrouiller(lots):
        detentions = list(lot.detentions.all())
        if any(d.debut >= date or (d.fin is not None and d.fin >= date) for d in detentions):
            raise ValidationError(
                f"Lot {lot.numero} : un changement est déjà enregistré à cette date ou après."
            )
        sortants = [d for d in detentions if d.fin is None]
        for detention in sortants:
            detention.fin = date - VEILLE
            detention.save(update_fields=["fin"])
        ouvrir(lot, date, titres)
        journaliser(
            Action.PROPRIETAIRES_CHANGES,
            acteur=acteur,
            objet=lot,
            date=date.isoformat(),
            personnes_avant=sorted({d.personne_id for d in sortants}),
            personnes_apres=sorted({t.personne.pk for t in titres}),
        )


def dernier_changement(lot):
    """(date, droits ouverts ce jour-là, droits fermés la veille), ou None."""
    detentions = list(lot.detentions.select_related("personne"))
    if not detentions:
        return None
    date = max(d.debut for d in detentions)
    ouverts = [d for d in detentions if d.debut == date]
    if any(d.fin is not None for d in ouverts):
        return None
    return date, ouverts, [d for d in detentions if d.fin == date - VEILLE]


@transaction.atomic
def annuler_dernier(lot, date, acteur):
    """Défait le changement du `date` affiché : les propriétaires d'avant le
    redeviennent. Refusé si un autre changement est passé entre-temps."""
    [lot] = _verrouiller([lot])
    changement = dernier_changement(lot)
    if changement is None or changement[0] != date:
        raise ValidationError("Ce changement n'est plus le dernier : relisez la page.")
    _, ouverts, fermes = changement
    for detention in ouverts:
        detention.delete()
    for detention in fermes:
        detention.fin = None
        detention.save(update_fields=["fin"])
    journaliser(
        Action.PROPRIETAIRES_ANNULES,
        acteur=acteur,
        objet=lot,
        date=date.isoformat(),
        personnes_avant=sorted({d.personne_id for d in ouverts}),
        personnes_apres=sorted({d.personne_id for d in fermes}),
    )


def supprimable(personne):
    """Une fiche créée par erreur, sans aucun lien : les autres relèvent de la purge."""
    return not (
        personne.detentions.exists()
        or personne.occupations.exists()
        or personne.affectation_set.exists()
        or personne.envois_ag.exists()
    )


@transaction.atomic
def supprimer(personne, acteur):
    personne = Personne.objects.select_for_update().get(pk=personne.pk)
    if not supprimable(personne):
        raise ValidationError(
            "Cette personne a ou a eu un lot, un compte ou un courrier d'assemblée : sa fiche se garde."
        )
    journaliser(Action.PERSONNE_SUPPRIMEE, acteur=acteur, personne=personne.pk)
    personne.delete()
