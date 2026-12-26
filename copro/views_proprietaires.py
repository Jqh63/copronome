"""Écran « Propriétaires » : qui possède quoi, vente d'un lot, fiches des personnes.

Lecture : conseil syndical et syndic non professionnel ; écriture : président
et syndic non professionnel (domaine « personnes » d'acces.droits)."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from acces.droits import ECRIRE, LIRE, exige, peut
from acces.membres import roles_geres
from audit.models import Action, journaliser
from copro import import_proprietaires, proprietaires
from copro.forms_proprietaires import (
    AnnulationForm,
    ChangementForm,
    ImportForm,
    PersonneForm,
    TitulaireFormSet,
)
from copro.listes import par_batiment
from copro.models import Detention, Lot, Personne


def _connues():
    return Personne.objects.filter(efface_le__isnull=True)


def _lots():
    """Lots avec leurs droits en cours (`en_cours`)."""
    actives = Detention.objects.actives().select_related("personne").order_by("pk")
    return Lot.objects.select_related("batiment").prefetch_related(
        Prefetch("detentions", queryset=actives, to_attr="en_cours")
    )


@exige(LIRE, "personnes")
def liste(request):
    lots = list(_lots())
    proprietaires_actuels = {d.personne_id for lot in lots for d in lot.en_cours}
    return render(
        request,
        "copro/proprietaires.html",
        {
            "batiments": par_batiment(lots),
            "sans_proprietaire": sum(not lot.en_cours for lot in lots),
            "autres": _connues().exclude(pk__in=proprietaires_actuels),
            "modifiable": peut(request.user, ECRIRE, "personnes"),
            "import_possible": bool(lots) and not Detention.objects.exists(),
        },
    )


@exige(ECRIRE, "personnes")
def importer(request):
    form = ImportForm(request.POST or None)
    resultat = None
    if request.method == "POST" and form.is_valid():
        appliquer = "enregistrer" in request.POST
        try:
            resultat = import_proprietaires.importer(form.cleaned_data["tableau"], request.user, appliquer)
        except ValidationError as erreur:
            form.add_error("tableau", erreur)
        else:
            if appliquer:
                messages.success(request, f"Propriétaires de {len(resultat)} lots enregistrés.")
                return redirect("proprietaires:liste")
    contexte = {"form": form, "resultat": resultat, "colonnes": import_proprietaires.COLONNES}
    if resultat:
        trouves = {lot.pk for lot, _, _ in resultat}
        contexte["absents"] = Lot.objects.exclude(pk__in=trouves).filter(detentions__isnull=True)
    return render(request, "copro/importer_proprietaires.html", contexte, status=400 if form.errors else 200)


def _vendus_ensemble(lot):
    """Lots des mêmes propriétaires : un appartement se vend souvent avec sa
    cave et son parking."""

    def titulaires(un_lot):
        return {d.personne_id for d in un_lot.en_cours}

    lots = list(_lots())
    reference = next(titulaires(autre) for autre in lots if autre.pk == lot.pk)
    return Lot.objects.select_related("batiment").filter(
        pk__in=[autre.pk for autre in lots if titulaires(autre) == reference]
    )


@exige(ECRIRE, "personnes")
def changer(request, pk):
    lot = get_object_or_404(Lot.objects.select_related("batiment"), pk=pk)
    donnees = request.POST or None
    form = ChangementForm(donnees, lots=_vendus_ensemble(lot), initial={"lots": [lot.pk]})
    titulaires = TitulaireFormSet(donnees, form_kwargs={"personnes": _connues()})
    if request.method == "POST" and all([form.is_valid(), titulaires.is_valid()]):
        titres = [titre for bloc in titulaires if (titre := bloc.titre())]
        lots = list(form.cleaned_data["lots"])
        try:
            proprietaires.changer(lots, form.cleaned_data["date"], titres, request.user)
        except ValidationError as erreur:
            form.add_error(None, erreur)
        else:
            numeros = ", ".join(lot.numero for lot in lots)
            messages.success(request, f"Nouveaux propriétaires enregistrés pour : {numeros}.")
            return redirect("proprietaires:liste")
    invalide = bool(form.errors) or titulaires.total_error_count() > 0
    return render(
        request,
        "copro/changer_proprietaires.html",
        {
            "form": form,
            "titulaires": titulaires,
            "lot": lot,
            "actuels": lot.detentions_actives().select_related("personne"),
            "changement": proprietaires.dernier_changement(lot),
        },
        status=400 if invalide else 200,
    )


@exige(ECRIRE, "personnes")
def annuler(request, pk):
    lot = get_object_or_404(Lot.objects.select_related("batiment"), pk=pk)
    if request.method == "POST":
        form = AnnulationForm(request.POST)
        try:
            if not form.is_valid():
                raise ValidationError("Demande incomplète : relisez la page.")
            proprietaires.annuler_dernier(lot, form.cleaned_data["date"], request.user)
        except ValidationError as erreur:
            messages.error(request, " ".join(erreur.messages))
        else:
            messages.success(request, f"Lot {lot.numero} : dernier changement annulé.")
        return redirect("proprietaires:liste")
    changement = proprietaires.dernier_changement(lot)
    if changement is None:
        messages.error(request, f"Lot {lot.numero} : aucun changement à annuler.")
        return redirect("proprietaires:liste")
    date, ouverts, fermes = changement
    form = AnnulationForm(initial={"date": date.isoformat()})
    return render(
        request,
        "copro/annuler_proprietaires.html",
        {"lot": lot, "date": date, "ouverts": ouverts, "fermes": fermes, "form": form},
    )


@exige(LIRE, "personnes")
def personne(request, pk):
    fiche = get_object_or_404(_connues(), pk=pk)
    return render(
        request,
        "copro/personne.html",
        {
            "personne": fiche,
            "detentions": fiche.detentions.select_related("lot__batiment"),
            "modifiable": peut(request.user, ECRIRE, "personnes"),
            "supprimable": proprietaires.supprimable(fiche),
            "invitable": bool(roles_geres(request.user)) and fiche.detentions.actives().exists(),
        },
    )


@exige(ECRIRE, "personnes")
def ajouter_personne(request):
    form = PersonneForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            fiche = form.save()
            # Sans `objet` : son libellé est le nom, que la purge ne pourrait plus effacer.
            journaliser(Action.PERSONNE_AJOUTEE, acteur=request.user, personne=fiche.pk)
        messages.success(request, f"{fiche} est dans la liste : choisissez maintenant son lot.")
        return redirect("proprietaires:liste")
    return render(request, "copro/personne_saisir.html", {"form": form}, status=400 if form.errors else 200)


@exige(ECRIRE, "personnes")
def modifier_personne(request, pk):
    fiche = get_object_or_404(_connues(), pk=pk)
    form = PersonneForm(request.POST or None, instance=fiche)
    if request.method == "POST" and form.is_valid():
        if form.changed_data:
            with transaction.atomic():
                fiche = form.save()
                journaliser(
                    Action.PERSONNE_MODIFIEE,
                    acteur=request.user,
                    personne=fiche.pk,
                    champs=form.changed_data,
                )
        messages.success(request, "Fiche enregistrée." if form.changed_data else "Rien n'a changé.")
        return redirect("proprietaires:personne", pk=pk)
    return render(
        request,
        "copro/personne_saisir.html",
        {"form": form, "pk": pk},
        status=400 if form.errors else 200,
    )


@exige(ECRIRE, "personnes")
@require_POST
def supprimer_personne(request, pk):
    fiche = get_object_or_404(_connues(), pk=pk)
    try:
        proprietaires.supprimer(fiche, request.user)
    except ValidationError as erreur:
        messages.error(request, " ".join(erreur.messages))
        return redirect("proprietaires:personne", pk=pk)
    messages.success(request, "Fiche supprimée.")
    return redirect("proprietaires:liste")
