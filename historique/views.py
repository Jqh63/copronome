"""Page « Historique » : tout ce qui a changé, par qui, et le retour en arrière."""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from acces.droits import ECRIRE, LIRE, exige, peut
from historique import gestes
from historique.annulation import Refus, annuler, gestes_annules, lignes_du_geste
from historique.contexte import geste
from historique.models import Ligne

PAR_PAGE = 50


def _noms(ids):
    return {u.pk: u.get_username() for u in get_user_model().objects.filter(pk__in=ids)}


@exige(LIRE, "historique")
def liste(request):
    page = Paginator(gestes.derniers(), PAR_PAGE).get_page(request.GET.get("page"))
    lignes = {}
    for ligne in Ligne.objects.filter(geste__in=[g["geste"] for g in page]):
        lignes.setdefault(ligne.geste, []).append(ligne)
    noms, annules = _noms({g["acteur_id"] for g in page}), gestes_annules()
    for g in page:
        g["auteur"] = noms.get(g["acteur_id"], "Serveur")
        g["annule"] = g["geste"] in annules
        siennes = lignes.get(g["geste"], [])
        g["resume"] = [(gestes.libelle(ligne), ligne.get_operation()) for ligne in siennes[:3]]
        g["reste"] = len(siennes) - 3
    return render(request, "historique/liste.html", {"page": page})


@exige(LIRE, "historique")
def detail(request, numero):
    lignes = lignes_du_geste(numero)
    if not lignes:
        raise Http404
    refus = ""
    modifiable = peut(request.user, ECRIRE, "historique")
    if modifiable:
        # Contrôle à blanc : la page dit d'avance si le retour est possible.
        try:
            with geste(request.user, "historique:controle"):
                annuler(numero, request.user)
        except Refus as erreur:
            refus = str(erreur)
    return render(
        request,
        "historique/detail.html",
        {
            "numero": lignes[0].pk,
            "le": lignes[0].cree_le,
            "auteur": _noms({lignes[0].acteur_id}).get(lignes[0].acteur_id, "Serveur"),
            "origine": lignes[0].origine,
            "est_annulation": bool(lignes[0].annule),
            "lignes": [
                (gestes.libelle(ligne), ligne.get_operation(), gestes.changements(ligne)) for ligne in lignes
            ],
            "modifiable": modifiable,
            "refus": refus,
        },
    )


@exige(ECRIRE, "historique")
@require_POST
def defaire(request, numero):
    try:
        annuler(numero, request.user, appliquer=True)
    except Refus as erreur:
        messages.error(request, f"Rien n'a changé : {erreur}")
        return redirect("historique:detail", numero=numero)
    messages.success(request, "Geste annulé : tout est revenu à l'état d'avant.")
    return redirect("historique:liste")
