"""Calcul des majorités : fonctions pures, en nombres entiers.

Source unique des seuils. Loi n° 65-557 du 10 juillet 1965, articles lus sur
Légifrance le 2026-12-23 :

- art. 24 I : majorité des voix exprimées des présents, représentés ou votants
  par correspondance (une abstention n'est pas une voix exprimée) ;
- art. 25 : majorité des voix de tous les copropriétaires ;
- art. 25-1 : rejeté à l'art. 25 mais au moins le tiers de ces voix : second
  vote immédiat à la majorité de l'art. 24 ;
- art. 26 : majorité des membres du syndicat représentant au moins les deux
  tiers des voix ;
- art. 26-1 : rejeté à l'art. 26 mais approuvé par la moitié des membres
  présents, représentés ou votant par correspondance, représentant au moins
  le tiers de toutes les voix : second vote immédiat à la majorité de
  l'art. 25 (sans nouvelle passerelle 25-1 : décret n° 67-223, art. 19-1).
"""

from dataclasses import dataclass

from ag.models import Majorite


@dataclass(frozen=True)
class Decompte:
    """Voix et nombre de copropriétaires. `*_total` : tout le syndicat,
    absents compris ; `participants` : présents, représentés, par
    correspondance (sans les votants assimilés à des défaillants)."""

    voix_pour: int
    voix_contre: int
    voix_abstention: int
    membres_pour: int
    participants: int
    voix_total: int
    membres_total: int


def adoptee(majorite, d):
    if majorite == Majorite.ARTICLE_24:
        return d.voix_pour > d.voix_contre
    if majorite == Majorite.ARTICLE_25:
        return 2 * d.voix_pour > d.voix_total
    if majorite == Majorite.ARTICLE_26:
        return 2 * d.membres_pour > d.membres_total and 3 * d.voix_pour >= 2 * d.voix_total
    if majorite == Majorite.UNANIMITE:
        return d.membres_total > 0 and d.membres_pour == d.membres_total and d.voix_pour == d.voix_total
    raise ValueError(f"Aucun vote pour la majorité {majorite!r}.")


def majorite_du_second_vote(majorite, d):
    """Majorité du second vote immédiat, ou None s'il n'est pas ouvert."""
    if adoptee(majorite, d) or 3 * d.voix_pour < d.voix_total:
        return None
    if majorite == Majorite.ARTICLE_25:
        return Majorite.ARTICLE_24
    if majorite == Majorite.ARTICLE_26 and d.membres_pour and 2 * d.membres_pour >= d.participants:
        return Majorite.ARTICLE_25
    return None
