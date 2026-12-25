"""Procès-verbal et clôture.

Décret n° 67-223 du 17 mars 1967, art. 15, 17 et 18 ; loi n° 65-557 du
10 juillet 1965, art. 42, al. 2, lus sur Légifrance le 2026-12-23. L'original
reste le document signé : la clôture empêche seulement que les données de
l'application s'en écartent ensuite.
"""

import datetime

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ag import seance
from ag.models import AssembleeGenerale, Envoi, Votant, Vote, verrouiller
from audit.models import Action, journaliser

# Décret, art. 17, al. 1 : signé en fin de séance ou dans les huit jours
# suivant la tenue de l'assemblée. Au-delà, plus de correction ici.
JOURS_SIGNATURE = 8


def tours_detailles(resolution):
    """Résultats de chaque tour, avec les noms exigés par l'art. 17, al. 3 :
    opposants, abstentionnistes, assimilés à des défaillants. S'y ajoutent les
    votants par correspondance qui n'ont rien coché, pas comptés non plus."""
    votes = list(resolution.votes.select_related("votant"))
    sortie = []
    for resultat in seance.resultats(resolution):
        du_tour = [v for v in votes if v.tour == resultat.tour]

        def votants(sens, tour=du_tour):
            return [v.votant for v in tour if v.sens == sens]

        assimiles = [
            v.votant
            for v in du_tour
            if resolution.amendee and v.par_correspondance and v.sens == Vote.Sens.POUR
        ]
        sortie.append(
            {
                "resultat": resultat,
                "opposants": votants(Vote.Sens.CONTRE),
                "abstentions": votants(Vote.Sens.ABSTENTION),
                "assimiles": assimiles,
                "sans_reponse": votants(Vote.Sens.VIDE),
            }
        )
    return sortie


def presence(votants):
    """[(libellé, votants, voix)] par mode de participation, sans les vides ;
    les absents en dernier."""
    groupes = []
    for mode in sorted(Votant.Mode, key=lambda m: m == Votant.Mode.ABSENT):
        du_mode = [v for v in votants if v.mode == mode]
        if du_mode:
            groupes.append((mode.label, du_mode, sum(v.voix for v in du_mode)))
    return groupes


def obstacles(assemblee, resolutions):
    """Ce qui empêche de clôturer, en clair (liste vide : prêt)."""
    sortie = []
    if assemblee.date is None or assemblee.date > timezone.localdate():
        sortie.append("l'assemblée n'a pas encore eu lieu")
    if not any(v.participe for v in assemblee.votants.all()):
        sortie.append("la feuille de présence n'est pas remplie")
    if not assemblee.president_seance:
        sortie.append("il manque le président de séance")
    if not assemblee.secretaire:
        sortie.append("il manque le secrétaire")
    if not resolutions:
        sortie.append("il n'y a aucune résolution")
    for resolution in resolutions:
        if seance.issue(resolution) in (
            seance.Issue.A_VOTER,
            seance.Issue.SECOND_VOTE,
            seance.Issue.EN_ATTENTE,
        ):
            sortie.append(f"la résolution n° {resolution.numero} n'a pas de résultat")
        if resolution.amendee and not resolution.texte_vote:
            sortie.append(f"il manque le texte modifié de la résolution n° {resolution.numero}")
    return sortie


@transaction.atomic
def cloturer(assemblee, acteur):
    assemblee = verrouiller(assemblee)
    restes = obstacles(assemblee, assemblee.ordre_du_jour())
    if restes:
        raise ValidationError(f"Clôture impossible : {' ; '.join(restes)}.")
    assemblee.close_le = timezone.now()
    assemblee.save(update_fields=["close_le"])
    journaliser(Action.AG_CLOTUREE, acteur, assemblee)


def limite_correction(assemblee):
    return assemblee.date + datetime.timedelta(days=JOURS_SIGNATURE)


def peut_rouvrir(assemblee):
    """Un procès-verbal déjà envoyé ne change plus : il ferait courir le délai
    de contestation sur un autre texte que celui reçu."""
    return (
        bool(assemblee.close_le)
        and timezone.localdate() <= limite_correction(assemblee)
        and not assemblee.envois.filter(nature=Envoi.Nature.PROCES_VERBAL).exists()
    )


@transaction.atomic
def rouvrir(assemblee, motif, acteur):
    """Corriger une erreur de saisie avant la signature ; tracé au journal."""
    assemblee = AssembleeGenerale.objects.select_for_update().get(pk=assemblee.pk)
    if not peut_rouvrir(assemblee):
        raise ValidationError("Cette assemblée ne peut plus être rouverte.")
    assemblee.close_le = None
    assemblee.save(update_fields=["close_le"])
    journaliser(Action.AG_ROUVERTE, acteur, assemblee, motif=motif)
