from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from acces.droits import ECRIRE, LIRE, exige, peut, verifier
from ag.forms import AssembleeForm, ResolutionForm
from ag.models import AssembleeGenerale, Resolution, ajouter, deplacer
from ag.resolutions_types import PAR_CODE, RESOLUTIONS_TYPES
from copro.models import Copropriete

# Décret n° 67-223, art. 10 : la demande vient d'un ou plusieurs
# copropriétaires, ou du conseil syndical.
DEMANDEURS = {"cs": "Le conseil syndical", "coproprietaires": "Un ou plusieurs copropriétaires"}


def _assemblee(request, pk, action=LIRE):
    assemblee = get_object_or_404(AssembleeGenerale, pk=pk)
    verifier(request.user, action, "ag", assemblee)
    return assemblee


def _resolution(request, pk):
    resolution = get_object_or_404(Resolution.objects.select_related("assemblee"), pk=pk)
    verifier(request.user, ECRIRE, "ag", resolution.assemblee)
    return resolution


@exige(LIRE, "ag")
def liste(request):
    assemblees = AssembleeGenerale.objects.annotate(nombre=Count("resolutions"))
    return render(
        request,
        "ag/liste.html",
        {"assemblees": assemblees, "peut_ecrire": peut(request.user, ECRIRE, "ag")},
    )


@exige(LIRE, "ag")
def detail(request, pk):
    assemblee = _assemblee(request, pk)
    return render(
        request,
        "ag/detail.html",
        {
            "assemblee": assemblee,
            "resolutions": assemblee.ordre_du_jour(),
            "types": RESOLUTIONS_TYPES,
            "peut_ecrire": peut(request.user, ECRIRE, "ag", assemblee),
        },
    )


def _formulaire_assemblee(request, assemblee, titre):
    form = AssembleeForm(request.POST or None, instance=assemblee)
    if request.method == "POST" and form.is_valid():
        assemblee = form.save()
        messages.success(request, f"« {assemblee.titre} » enregistrée.")
        return redirect("ag:detail", pk=assemblee.pk)
    return render(
        request,
        "ag/assemblee.html",
        {"form": form, "assemblee": assemblee, "titre": titre},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
def creer(request):
    return _formulaire_assemblee(request, None, "Préparer une assemblée")


@exige(ECRIRE, "ag")
def modifier(request, pk):
    return _formulaire_assemblee(request, _assemblee(request, pk, ECRIRE), "Modifier l'assemblée")


@exige(ECRIRE, "ag")
def ajouter_resolution(request, pk):
    assemblee = _assemblee(request, pk, ECRIRE)
    modele = request.GET.get("modele")
    if modele and modele not in PAR_CODE:
        raise Http404("Résolution type inconnue.")
    form = ResolutionForm(
        request.POST or None,
        instance=Resolution(assemblee=assemblee),
        initial=PAR_CODE[modele].initial() if modele else None,
    )
    if request.method == "POST" and form.is_valid():
        resolution = ajouter(form.save(commit=False))
        messages.success(request, f"Résolution « {resolution.titre} » ajoutée.")
        return redirect("ag:detail", pk=assemblee.pk)
    return render(
        request,
        "ag/resolution.html",
        {"form": form, "assemblee": assemblee, "titre": "Ajouter une résolution"},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
def modifier_resolution(request, pk):
    resolution = _resolution(request, pk)
    form = ResolutionForm(request.POST or None, instance=resolution)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Résolution « {resolution.titre} » enregistrée.")
        return redirect("ag:detail", pk=resolution.assemblee_id)
    return render(
        request,
        "ag/resolution.html",
        {
            "form": form,
            "assemblee": resolution.assemblee,
            "resolution": resolution,
            "titre": "Modifier la résolution",
        },
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
@require_POST
def deplacer_resolution(request, pk):
    resolution = _resolution(request, pk)
    sens = {"monter": -1, "descendre": 1}.get(request.POST.get("sens"))
    if sens is None:
        raise Http404("Sens inconnu.")
    try:
        deplacer(resolution, sens)
    except ValidationError as erreur:
        messages.error(request, erreur.message)
    return redirect("ag:detail", pk=resolution.assemblee_id)


@exige(ECRIRE, "ag")
@require_POST
def supprimer_resolution(request, pk):
    resolution = _resolution(request, pk)
    try:
        resolution.delete()
    except ProtectedError:
        messages.error(
            request,
            "Une autre résolution sert de repli à celle-ci : modifiez ou supprimez d'abord le repli.",
        )
    else:
        messages.success(request, f"Résolution « {resolution.titre} » supprimée.")
    return redirect("ag:detail", pk=resolution.assemblee_id)


@exige(LIRE, "ag")
def demande(request, pk):
    """Demande d'inscription à l'ordre du jour, à imprimer ou à enregistrer
    en PDF depuis le navigateur (décret, art. 10)."""
    assemblee = _assemblee(request, pk)
    demandeur = request.GET.get("demandeur", "cs")
    if demandeur not in DEMANDEURS:
        raise Http404("Demandeur inconnu.")
    resolutions = assemblee.ordre_du_jour()
    return render(
        request,
        "ag/demande.html",
        {
            "assemblee": assemblee,
            "resolutions": resolutions,
            "a_completer": [r for r in resolutions if r.a_completer],
            "copropriete": Copropriete.courante(),
            "demandeur": demandeur,
            "demandeurs": DEMANDEURS,
            "aujourdhui": timezone.localdate(),
        },
    )
