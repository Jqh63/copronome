"""« Mes signalements » : l'écran d'un copropriétaire (acces.droits).

Il signale et voit où en est ce qu'il a signalé. Le journal du conseil
syndical (commentaires, relances, auteurs) ne sort jamais d'ici : seuls les
changements de statut et leur date.
"""

import datetime

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from acces.droits import ECRIRE, LIRE, batiments_visibles, exige, verifier
from incidents.forms import SignalementForm
from incidents.models import Evenement, Incident, journaliser
from incidents.notifications import prevenir_nouveau
from incidents.views import reponse_photo

# Chaque signalement envoie un mail à tout le conseil et peut garder une photo :
# un compte détourné ne doit pas pouvoir en faire des centaines.
MAX_PAR_JOUR = 10
TROP = (
    f"Vous avez déjà fait {MAX_PAR_JOUR} signalements en 24 heures. "
    "Pour une urgence, prévenez le syndic par téléphone."
)


def _les_miens(request):
    # Celui d'un autre répond 404, comme un numéro qui n'existe pas.
    return Incident.objects.filter(signale_par=request.user).select_related("batiment", "partie_commune")


def _le_mien(request, pk):
    incident = get_object_or_404(_les_miens(request), pk=pk)
    verifier(request.user, LIRE, "signalements", incident)
    return incident


@exige(LIRE, "signalements")
def liste(request):
    return render(request, "incidents/signalements.html", {"incidents": _les_miens(request)})


@exige(LIRE, "signalements")
def detail(request, pk):
    incident = _le_mien(request, pk)
    etapes = incident.evenements.exclude(nouveau_statut="").only("nouveau_statut", "cree_le", "incident")
    return render(request, "incidents/signalement.html", {"incident": incident, "etapes": etapes})


@exige(LIRE, "signalements")
def photo(request, pk):
    return reponse_photo(_le_mien(request, pk))


@exige(ECRIRE, "signalements")
def creer(request):
    form = SignalementForm(
        request.POST or None,
        request.FILES or None,
        batiments_visibles=batiments_visibles(request.user, ECRIRE, "signalements"),
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            # Verrou sur le compte : des envois simultanés ne passent pas la
            # limite, et le droit se relit une fois le verrou obtenu.
            auteur = get_user_model().objects.select_for_update().get(pk=request.user.pk)
            incident = form.save(commit=False)
            incident.signale_par = auteur
            verifier(auteur, ECRIRE, "signalements", incident)
            depuis = timezone.now() - datetime.timedelta(days=1)
            if Incident.objects.filter(signale_par=auteur, cree_le__gt=depuis).count() < MAX_PAR_JOUR:
                incident.save()
                journaliser(incident, Evenement.Type.CREATION, auteur)
                transaction.on_commit(lambda: prevenir_nouveau(incident))
                messages.success(request, f"Merci, votre signalement « {incident.titre} » est enregistré.")
                return redirect("signalements:detail", pk=incident.pk)
        form.add_error(None, TROP)
    return render(request, "incidents/signaler.html", {"form": form}, status=400 if form.errors else 200)
