from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from acces.droits import ECRIRE, LIRE, exige, peut, verifier
from ag import convocation as regles_convocation
from ag import seance
from ag.forms import AssembleeForm, ConvocationForm, FeuilleForm, ParticipationForm, ResolutionForm, VoteForm
from ag.models import (
    EXPLICATIONS_MAJORITE,
    AssembleeGenerale,
    Majorite,
    Resolution,
    Votant,
    ajouter,
    deplacer,
)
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
    resolutions = assemblee.ordre_du_jour()
    feuille_prete = assemblee.votants.exists()
    for resolution in resolutions:
        resolution.tours = seance.resultats(resolution)
        issue = seance.issue(resolution)
        resolution.issue = issue
        resolution.libelle_issue = seance.LIBELLES_ISSUE[issue]
        resolution.votable = feuille_prete and issue in (seance.Issue.A_VOTER, seance.Issue.SECOND_VOTE)
    return render(
        request,
        "ag/detail.html",
        {
            "assemblee": assemblee,
            "resolutions": resolutions,
            "feuille_prete": feuille_prete,
            "types": RESOLUTIONS_TYPES,
            "peut_ecrire": peut(request.user, ECRIRE, "ag", assemblee),
        },
    )


def _formulaire_assemblee(request, assemblee, titre):
    form = AssembleeForm(request.POST or None, instance=assemblee)
    if request.method == "POST" and form.is_valid():
        assemblee = form.save()
        messages.success(request, f"« {assemblee.titre} » enregistrée.")
        if "date" in form.changed_data and assemblee.votants.exists():
            messages.warning(request, "La date a changé : refaites la feuille de présence.")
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
    if resolution.votes.exists():
        messages.error(request, "Cette résolution est votée : son texte ne change plus.")
        return redirect("ag:detail", pk=resolution.assemblee_id)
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
            "Cette résolution est votée."
            if resolution.votes.exists()
            else "Une autre résolution sert de repli à celle-ci : modifiez ou supprimez d'abord le repli.",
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


# Convocation


@exige(LIRE, "ag")
def convocation(request, pk):
    """Convocation à imprimer ou à enregistrer en PDF (décret, art. 9 et 11)."""
    assemblee = _assemblee(request, pk)
    resolutions = assemblee.ordre_du_jour()
    limite = regles_convocation.date_limite_envoi(assemblee.date) if assemblee.date else None
    envoyee = assemblee.convocation_envoyee_le
    return render(
        request,
        "ag/convocation.html",
        {
            "assemblee": assemblee,
            "resolutions": resolutions,
            "manques": regles_convocation.manques(assemblee, resolutions),
            "limite_envoi": limite,
            "envoi_tardif": bool(limite and envoyee and envoyee > limite),
            "limite_formulaire": seance.date_limite_formulaire(assemblee.date) if assemblee.date else None,
            "copropriete": Copropriete.courante(),
            "aujourdhui": timezone.localdate(),
            "peut_ecrire": peut(request.user, ECRIRE, "ag", assemblee),
        },
    )


@exige(ECRIRE, "ag")
def modifier_convocation(request, pk):
    assemblee = _assemblee(request, pk, ECRIRE)
    form = ConvocationForm(request.POST or None, instance=assemblee)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Convocation enregistrée.")
        return redirect("ag:convocation", pk=pk)
    return render(
        request,
        "ag/modifier_convocation.html",
        {"form": form, "assemblee": assemblee},
        status=400 if form.errors else 200,
    )


@exige(LIRE, "ag")
def formulaire_vote(request, pk):
    """Formulaire de vote par correspondance, au modèle de l'arrêté du 2 juillet 2020."""
    assemblee = _assemblee(request, pk)
    resolutions = assemblee.ordre_du_jour()
    copropriete = Copropriete.courante()
    lieu = [copropriete.nom, *copropriete.adresse.splitlines(), copropriete.commune] if copropriete else []
    return render(
        request,
        "ag/formulaire_vote.html",
        {
            "adresse_immeuble": ", ".join(ligne.strip() for ligne in lieu if ligne.strip()) or "………………",
            "assemblee": assemblee,
            "lignes": regles_convocation.lignes_du_formulaire(resolutions),
            "manques": regles_convocation.manques(assemblee, resolutions),
            "limite_formulaire": seance.date_limite_formulaire(assemblee.date) if assemblee.date else None,
        },
    )


# Séance


def _refus(request, erreur):
    for texte in erreur.messages:
        messages.error(request, texte)


@exige(LIRE, "ag")
def feuille(request, pk):
    assemblee = _assemblee(request, pk)
    peut_ecrire = peut(request.user, ECRIRE, "ag", assemblee)
    if request.method == "POST":
        verifier(request.user, ECRIRE, "ag", assemblee)
        form = FeuilleForm(request.POST)
        if form.is_valid():
            try:
                seance.ouvrir_feuille(assemblee, form.cleaned_data["cle"], request.user)
            except ValidationError as erreur:
                _refus(request, erreur)
            else:
                messages.success(request, "Feuille de présence prête.")
        return redirect("ag:feuille", pk=pk)
    votants = list(assemblee.votants.select_related("mandataire"))
    participants = [v for v in votants if v.participe]
    return render(
        request,
        "ag/feuille.html",
        {
            "assemblee": assemblee,
            "votants": votants,
            "voix_total": sum(v.voix for v in votants),
            "participants": participants,
            "voix_participants": sum(v.voix for v in participants),
            "form": FeuilleForm(initial={"cle": assemblee.cle_voix_id}),
            "refaisable": not Resolution.objects.filter(assemblee=assemblee, votes__isnull=False).exists(),
            "peut_ecrire": peut_ecrire,
        },
    )


@exige(ECRIRE, "ag")
def participation(request, pk):
    votant = get_object_or_404(Votant.objects.select_related("assemblee"), pk=pk)
    verifier(request.user, ECRIRE, "ag", votant.assemblee)
    form = ParticipationForm(request.POST or None, instance=votant)
    if request.method == "POST" and form.is_valid():
        try:
            seance.noter_participation(form.save(commit=False), request.user)
        except ValidationError as erreur:
            form.add_error(None, erreur)
        else:
            messages.success(request, f"{votant.nom} : {votant.get_mode_display().lower()}.")
            return redirect("ag:feuille", pk=votant.assemblee_id)
    return render(
        request,
        "ag/participation.html",
        {"form": form, "votant": votant, "assemblee": votant.assemblee},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
def voter(request, pk):
    resolution = _resolution(request, pk)
    tour = seance.tour_a_voter(resolution)
    participants = [v for v in resolution.assemblee.votants.all() if v.participe]
    if tour is None or not participants:
        messages.error(
            request,
            "Remplissez d'abord la feuille de présence."
            if tour
            else "Cette résolution n'est pas à voter maintenant.",
        )
        return redirect("ag:detail", pk=resolution.assemblee_id)
    form = VoteForm(request.POST or None, participants=participants, tour=tour, amendee=resolution.amendee)
    if request.method == "POST" and form.is_valid():
        # Une page restée ouverte ne doit pas saisir le second vote à la place du premier.
        if request.POST.get("tour") != str(tour):
            messages.error(request, "Ce vote est déjà enregistré.")
            return redirect("ag:detail", pk=resolution.assemblee_id)
        try:
            resultat = seance.enregistrer_vote(
                resolution, form.sens, request.user, amendee=form.cleaned_data.get("amendee", False)
            )
        except ValidationError as erreur:
            _refus(request, erreur)
        else:
            if resultat.adoptee:
                messages.success(request, f"« {resolution.titre} » : adoptée.")
            elif resultat.second_vote:
                messages.warning(
                    request, f"« {resolution.titre} » : pas adoptée, second vote à faire maintenant."
                )
            else:
                messages.warning(request, f"« {resolution.titre} » : rejetée.")
        return redirect("ag:detail", pk=resolution.assemblee_id)
    majorite = resolution.majorite if tour == 1 else seance.resultats(resolution)[-1].second_vote
    return render(
        request,
        "ag/voter.html",
        {
            "form": form,
            "resolution": resolution,
            "tour": tour,
            "majorite": Majorite(majorite).label,
            "explication": EXPLICATIONS_MAJORITE[majorite],
        },
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "ag")
@require_POST
def effacer_vote(request, pk):
    resolution = _resolution(request, pk)
    try:
        seance.effacer_vote(resolution, request.user)
    except ValidationError as erreur:
        _refus(request, erreur)
    else:
        messages.success(request, "Dernier vote effacé.")
    return redirect("ag:detail", pk=resolution.assemblee_id)
