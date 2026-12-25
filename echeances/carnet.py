"""Carnet d'entretien : une vue des échéances que le conseil syndical y inscrit.

Rien ne se saisit deux fois : le carnet se lit dans les échéances et leurs
réalisations. Textes lus par l'API Légifrance le 2026-12-25 :

- loi n° 65-557, art. 18 I : le syndic établit le carnet et le tient « à
  disposition des copropriétaires » ;
- décret n° 2001-477 du 30 mai 2001, art. 2 : un chapitre par bâtiment ;
- art. 3 : adresse de l'immeuble, identité du syndic en exercice, références
  des contrats d'assurance et date d'échéance ;
- art. 4 (version du 2017-01-01) : année des travaux importants et entreprises,
  assurances dommages ouvrage en cours, contrats d'entretien et de maintenance
  et leur échéance, travaux jugés nécessaires par le diagnostic technique
  global, échéancier du programme pluriannuel de travaux.

Les contrôles faits s'y ajoutent (le décret fixe un minimum). Ne sortent jamais
d'ici les notes ni l'auteur d'une réalisation : ils s'écrivent pour le conseil.
"""

from dataclasses import dataclass, field

from django.shortcuts import render

from acces.droits import ECRIRE, LIRE, batiments_visibles, exige, peut
from copro.models import Batiment, Copropriete
from echeances.models import Echeance

Type = Echeance.Type


@dataclass
class Chapitre:
    batiment: Batiment | None
    travaux_faits: list = field(default_factory=list)
    travaux_prevus: list = field(default_factory=list)
    assurances: list = field(default_factory=list)
    contrats: list = field(default_factory=list)
    controles: list = field(default_factory=list)  # (échéance, dernière réalisation ou None)


def chapitres(utilisateur):
    """Parties communes à toute la copropriété d'abord, puis un chapitre par
    bâtiment qui a au moins une ligne."""
    ids = batiments_visibles(utilisateur, LIRE, "carnet")
    if ids == set():
        return []
    echeances = Echeance.objects.filter(au_carnet=True, type__in=Echeance.TYPES_CARNET)
    if ids is not None:
        echeances = echeances.filter(batiment_id__in=ids) | echeances.filter(batiment__isnull=True)
    trouves = {}
    for e in echeances.select_related("batiment", "partie_commune").prefetch_related("realisations"):
        chapitre = trouves.setdefault(e.batiment_id, Chapitre(e.batiment))
        faites = list(e.realisations.all())  # la plus récente d'abord
        if e.type == Type.CONTROLE:
            chapitre.controles.append((e, faites[0] if faites else None))
        elif e.type == Type.TRAVAUX:
            chapitre.travaux_faits += [(e, r) for r in faites]
            if e.active:
                chapitre.travaux_prevus.append(e)
        elif e.active:
            (chapitre.assurances if e.type == Type.ASSURANCE else chapitre.contrats).append(e)
    for chapitre in trouves.values():
        chapitre.travaux_faits.sort(key=lambda ligne: ligne[1].realisee_le, reverse=True)
    return sorted(
        trouves.values(),
        key=lambda c: (c.batiment is not None, c.batiment and (c.batiment.ordre, c.batiment.nom)),
    )


@exige(LIRE, "carnet")
def page(request):
    return render(
        request,
        "echeances/carnet.html",
        {
            "fiche": Copropriete.courante(),
            "chapitres": chapitres(request.user),
            "peut_inscrire": peut(request.user, ECRIRE, "echeances"),
        },
    )
