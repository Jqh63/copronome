import datetime

from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from acces.droits import LIRE, peut, public
from agenda.views import visibles as rendez_vous_visibles
from copro.purge import DUREE_ANS
from copronome.lexique import MOTS
from copronome.navigation import tuiles_visibles
from echeances.views import visibles as echeances_visibles
from incidents.models import Incident, Statut
from incidents.views import visibles as incidents_visibles

# Listes « à suivre » de l'accueil : courtes, le détail est dans chaque rubrique.
NB_PROBLEMES = 5
NB_A_VENIR = 6
HORIZON_A_VENIR = datetime.timedelta(days=90)
ORDRE_PRIORITE = {Incident.Priorite.URGENTE: 0, Incident.Priorite.HAUTE: 1}


def _problemes_en_cours(utilisateur):
    """Problèmes ni résolus ni clos du périmètre, urgents d'abord."""
    ouverts = incidents_visibles(utilisateur).filter(
        statut__in=[Statut.NOUVEAU, Statut.TRANSMIS, Statut.EN_COURS]
    )
    ouverts = sorted(ouverts, key=lambda i: (ORDRE_PRIORITE.get(i.priorite, 2), -i.cree_le.timestamp()))
    return ouverts[:NB_PROBLEMES], len(ouverts)


def _a_venir(utilisateur):
    """Échéances (retards compris) et rendez-vous des 90 prochains jours, par date.

    Une échéance est une obligation, un rendez-vous un événement : deux
    rubriques distinctes, réunies ici seulement (panel du 2026-12-18)."""
    aujourdhui = timezone.localdate()
    elements = []
    if peut(utilisateur, LIRE, "echeances"):
        for e in echeances_visibles(utilisateur).filter(
            active=True, prochaine_le__lte=aujourdhui + HORIZON_A_VENIR
        ):
            elements.append(
                {
                    "genre": "Échéance",
                    "titre": e.titre,
                    "url": reverse("echeances:detail", args=[e.pk]),
                    "date": e.prochaine_le,
                    "en_retard": e.prochaine_le < aujourdhui,
                    "jours": (e.prochaine_le - aujourdhui).days,
                    "lieu": e.batiment or "Toute la copropriété",
                }
            )
    if peut(utilisateur, LIRE, "agenda"):
        maintenant = timezone.now()
        for r in rendez_vous_visibles(utilisateur).filter(
            debut__gte=maintenant, debut__lte=maintenant + HORIZON_A_VENIR
        ):
            jour = timezone.localtime(r.debut).date()
            elements.append(
                {
                    "genre": "Rendez-vous",
                    "titre": r.titre,
                    "url": reverse("agenda:liste"),
                    "date": jour,
                    "heure": timezone.localtime(r.debut),
                    "annule": r.annule,
                    "en_retard": False,
                    "jours": (jour - aujourdhui).days,
                    "lieu": r.lieu or r.batiment or "Toute la copropriété",
                }
            )
    elements.sort(key=lambda x: x["date"])
    return elements[:NB_A_VENIR]


@public
def accueil(request):
    contexte = {}
    if request.user.is_authenticated:
        contexte["tuiles"] = tuiles_visibles(request.user)
        contexte["voit_problemes"] = peut(request.user, LIRE, "incidents")
        if contexte["voit_problemes"]:
            # L'accueil a déjà de quoi lire : seul reste le bouton pour signaler, le
            # menu mène au reste. Sans problèmes à lire, les tuiles restent la seule
            # navigation visible au téléphone.
            contexte["tuiles"] = [t for t in contexte["tuiles"] if t["principale"]]
            contexte["problemes"], contexte["nb_problemes"] = _problemes_en_cours(request.user)
        contexte["voit_a_venir"] = peut(request.user, LIRE, "echeances") or peut(request.user, LIRE, "agenda")
        if contexte["voit_a_venir"]:
            contexte["a_venir"] = _a_venir(request.user)
    return render(request, "accueil.html", contexte)


@public
def aide(request):
    """Page publique d'aide : démarches courantes, puis les mots de la copropriété
    en français courant (revue du 2026-11-27). Remplace les rangées « Mots utiles »
    des pages (retour de Yann du 2026-12-19)."""
    return render(request, "aide.html", {"mots": MOTS})


@public
def donnees_personnelles(request):
    """Information des personnes (RGPD, art. 13 et 14). Publique : la personne
    invitée la lit avant de créer son compte."""
    return render(request, "donnees_personnelles.html", {"duree_ans": DUREE_ANS})


@public
def sante(request):
    """Sonde de supervision : 200 si la base répond, 503 sinon."""
    try:
        with connection.cursor() as curseur:
            curseur.execute("SELECT 1")
    except Exception:
        return JsonResponse({"etat": "base injoignable"}, status=503)
    return JsonResponse({"etat": "ok"})


@public
def envoi_autorise(request):
    """Question du frontal avant de recevoir un fichier (exploitation/frontal.py) :
    204 pour un compte connecté, sinon la page de connexion. Le droit de déposer
    reste vérifié par la vue d'envoi."""
    if request.user.is_authenticated:
        return HttpResponse(status=204)
    return redirect("account_login")
