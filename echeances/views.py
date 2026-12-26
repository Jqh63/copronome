from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from acces.droits import ECRIRE, LIRE, batiments_visibles, exige, peut, verifier
from audit.models import Action, journaliser
from echeances.controles_types import CONTROLES_TYPES, PAR_CODE
from echeances.forms import EcheanceForm, RealisationForm
from echeances.models import Echeance, realiser


def visibles(utilisateur, action=LIRE):
    """Échéances du périmètre de l'utilisateur (sert aussi aux rappels)."""
    echeances = Echeance.objects.select_related("batiment", "partie_commune")
    ids = batiments_visibles(utilisateur, action, "echeances")
    if ids == set():
        return echeances.none()  # aucun droit : pas même les échéances communes
    if ids is not None:
        echeances = echeances.filter(batiment_id__in=ids) | echeances.filter(batiment__isnull=True)
    return echeances


@exige(LIRE, "echeances")
def liste(request):
    echeances = visibles(request.user)
    closes = request.GET.get("closes") == "1"
    echeances = echeances.filter(active=not closes)
    return render(
        request,
        "echeances/liste.html",
        {"echeances": echeances, "closes": closes, "aujourdhui": timezone.localdate()},
    )


@exige(LIRE, "echeances")
def detail(request, pk):
    echeance = get_object_or_404(Echeance, pk=pk)
    verifier(request.user, LIRE, "echeances", echeance)
    return render(
        request,
        "echeances/detail.html",
        {
            "echeance": echeance,
            "realisations": echeance.realisations.select_related("auteur"),
            "form": RealisationForm(),
            "aujourdhui": timezone.localdate(),
            "modifiable": peut(request.user, ECRIRE, "echeances", echeance),
        },
    )


@exige(ECRIRE, "echeances")
def creer(request):
    modele = request.GET.get("modele")
    if modele and modele not in PAR_CODE:
        raise Http404("Contrôle type inconnu.")
    # Sans modèle, le type n'est pas encore connu : case cochée, visible au bas du formulaire.
    initial = PAR_CODE[modele].initial() if modele else {}
    initial["au_carnet"] = not modele or initial["type"] in Echeance.TYPES_PRECOCHES
    form = EcheanceForm(
        request.POST or None,
        initial=initial,
        batiments_visibles=batiments_visibles(request.user, ECRIRE, "echeances"),
    )
    if request.method == "POST" and form.is_valid():
        echeance = form.save(commit=False)
        verifier(request.user, ECRIRE, "echeances", echeance)
        with transaction.atomic():
            echeance.save()
            if echeance.au_carnet:
                journaliser(Action.CARNET_MODIFIE, acteur=request.user, objet=echeance, inscrite=True)
        messages.success(request, f"Échéance « {echeance.titre} » créée.")
        return redirect("echeances:detail", pk=echeance.pk)
    return render(
        request,
        "echeances/creer.html",
        {"form": form, "controles_types": CONTROLES_TYPES, "modele": modele},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "echeances")
@require_POST
def inscrire_au_carnet(request, pk):
    """Inscrit l'échéance au carnet d'entretien (`inscrire=1`) ou l'en retire.
    L'état voulu est dit, pas basculé : un double envoi ne défait rien."""
    with transaction.atomic():
        echeance = get_object_or_404(Echeance.objects.select_for_update(), pk=pk)
        verifier(request.user, ECRIRE, "echeances", echeance)
        inscrire = request.POST.get("inscrire") == "1"
        if inscrire and not echeance.peut_aller_au_carnet:
            messages.error(request, "Ce type d'échéance ne va pas au carnet d'entretien.")
        elif inscrire != echeance.au_carnet:
            echeance.au_carnet = inscrire
            echeance.save(update_fields=["au_carnet"])
            journaliser(Action.CARNET_MODIFIE, acteur=request.user, objet=echeance, inscrite=inscrire)
            messages.success(
                request, "Inscrite au carnet d'entretien." if inscrire else "Retirée du carnet d'entretien."
            )
    return redirect("echeances:detail", pk=pk)


@exige(ECRIRE, "echeances")
def realiser_echeance(request, pk):
    echeance = get_object_or_404(Echeance, pk=pk)
    verifier(request.user, ECRIRE, "echeances", echeance)
    if request.method != "POST":
        return redirect("echeances:detail", pk=pk)
    form = RealisationForm(request.POST)
    if form.is_valid() and echeance.active:
        realiser(echeance, auteur=request.user, **form.cleaned_data)
        if echeance.active:
            suite = f"Prochaine échéance : {echeance.prochaine_le:%d/%m/%Y}."
        else:
            suite = "L'échéance est close."
        messages.success(request, f"Réalisation enregistrée. {suite}")
        return redirect("echeances:detail", pk=pk)
    if not echeance.active:
        form.add_error(None, "Échéance déjà close.")
    return render(
        request,
        "echeances/detail.html",
        {
            "echeance": echeance,
            "realisations": echeance.realisations.select_related("auteur"),
            "form": form,
            "aujourdhui": timezone.localdate(),
            "modifiable": peut(request.user, ECRIRE, "echeances", echeance),
        },
        status=400,
    )
