"""Convocation et formulaire de vote par correspondance : délais et contrôles.

Décret n° 67-223 du 17 mars 1967 (art. 9, 9 bis, 11, 64, 64-1, 64-2) et loi
n° 65-557 du 10 juillet 1965 (art. 17-1 A), lus sur Légifrance le 2026-12-23.
Modèle de formulaire : annexe de l'arrêté du 2 juillet 2020 (JUSC2016025A,
JO du 3 juillet 2020) ; il peut être complété, aucune mention ne peut être
retirée (art. 1er).
"""

import datetime

from ag.models import Majorite

DELAI_JOURS = 21  # décret, art. 9, al. 3, sauf urgence ou délai plus long au règlement

# Loi, art. 25-1 et 26-1 : la même assemblée vote une seconde fois aussitôt.
# L'arrêté n'en dit rien ; une ligne « question associée » du modèle recueille
# ce second vote, sinon le votant par correspondance ne pourrait pas y répondre.
SECOND_VOTE_POSSIBLE = {Majorite.ARTICLE_25: "art. 25-1", Majorite.ARTICLE_26: "art. 26-1"}


def date_limite_envoi(date_assemblee):
    """Le délai court le lendemain de l'avis électronique ou de la première
    présentation du recommandé (décret, art. 64 et 64-1) : ce jour ne compte pas."""
    return date_assemblee - datetime.timedelta(days=DELAI_JOURS + 1)


def manques(assemblee, resolutions):
    """Ce qui empêche d'envoyer la convocation, en clair (liste vide : prête)."""
    sortie = []
    if not assemblee.date:
        sortie.append("la date")
    if not assemblee.heure:
        sortie.append("l'heure")
    if not assemblee.lieu:
        sortie.append("le lieu")
    if not assemblee.organisateur:
        sortie.append("qui convoque l'assemblée")
    if not assemblee.organisateur_adresse:
        sortie.append("l'adresse postale de l'organisateur")
    if not assemblee.organisateur_email:
        sortie.append("l'adresse électronique de l'organisateur")
    if not assemblee.consultation_pieces:
        sortie.append("où et quand consulter les justificatifs des charges")
    if not resolutions:
        sortie.append("au moins une résolution")
    sortie += [f"les « … » de la résolution n° {r.numero}" for r in resolutions if r.a_completer]
    return sortie


def lignes_du_formulaire(resolutions):
    """Résolutions soumises au vote, avec la référence du second vote possible."""
    votees = [r for r in resolutions if r.majorite != Majorite.SANS_VOTE]
    for resolution in votees:
        resolution.second_vote_possible = SECOND_VOTE_POSSIBLE.get(resolution.majorite)
    return votees
