from django.contrib import messages
from django.db import transaction
from django.db.models import BooleanField, ExpressionWrapper, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from acces.droits import ECRIRE, LIRE, batiments_visibles, exige, peut, verifier
from incidents.forms import EvenementForm, IncidentForm, PublicationForm
from incidents.models import Evenement, Incident, Statut, journaliser, publier
from incidents.notifications import prevenir_nouveau


def visibles(utilisateur):
    incidents = Incident.objects.select_related("batiment", "lot", "partie_commune")
    ids = batiments_visibles(utilisateur, LIRE, "incidents")
    if ids is not None:
        incidents = incidents.filter(batiment_id__in=ids) | incidents.filter(batiment__isnull=True)
    return incidents


@exige(LIRE, "incidents")
def liste(request):
    incidents = visibles(request.user)
    statut = request.GET.get("statut")
    if statut:
        incidents = incidents.filter(statut=statut)
    # Les problèmes réglés passent sous ceux qui attendent.
    regle = ExpressionWrapper(Q(statut__in=[Statut.RESOLU, Statut.CLOS]), output_field=BooleanField())
    incidents = incidents.order_by(regle, "-cree_le")
    return render(request, "incidents/liste.html", {"incidents": incidents, "statut": statut})


def _fiche(request, incident, form=None, publication=None):
    return render(
        request,
        "incidents/detail.html",
        {
            "incident": incident,
            "evenements": incident.evenements.select_related("auteur"),
            "form": form or EvenementForm(),
            "publication": publication or PublicationForm(initial={"titre_public": incident.titre_public}),
            "modifiable": peut(request.user, ECRIRE, "incidents", incident),
        },
        status=400 if form or publication else 200,
    )


@exige(LIRE, "incidents")
def detail(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    verifier(request.user, LIRE, "incidents", incident)
    return _fiche(request, incident)


@exige(ECRIRE, "incidents")
def creer(request):
    form = IncidentForm(
        request.POST or None,
        request.FILES or None,
        batiments_visibles=batiments_visibles(request.user, ECRIRE, "incidents"),
    )
    if request.method == "POST" and form.is_valid():
        incident = form.save(commit=False)
        verifier(request.user, ECRIRE, "incidents", incident)
        incident.signale_par = request.user
        incident.save()
        journaliser(incident, Evenement.Type.CREATION, request.user)
        transaction.on_commit(lambda: prevenir_nouveau(incident))
        messages.success(request, f"Merci, votre signalement « {incident.titre} » est enregistré.")
        return redirect("incidents:detail", pk=incident.pk)
    return render(request, "incidents/creer.html", {"form": form})


def reponse_photo(incident):
    """Photo du problème, une fois le droit vérifié par la vue. Affichée dans la page
    (contrairement aux documents, toujours en pièce jointe) : JPEG ou PNG vérifié
    sur le contenu, servi sans détection de type et dans un bac à sable sans
    script si on l'ouvre seule."""
    if not incident.photo:
        raise Http404
    reponse = FileResponse(incident.photo.open("rb"), content_type=incident.photo_type)
    reponse["Content-Disposition"] = "inline"
    reponse["X-Content-Type-Options"] = "nosniff"
    reponse["Content-Security-Policy"] = "default-src 'none'; sandbox"
    reponse["Cache-Control"] = "private, no-store"
    return reponse


@exige(LIRE, "incidents")
def photo(request, pk):
    """Photo du problème, mêmes droits que sa fiche."""
    incident = get_object_or_404(Incident, pk=pk)
    verifier(request.user, LIRE, "incidents", incident)
    return reponse_photo(incident)


@exige(ECRIRE, "incidents")
def ajouter_evenement(request, pk):
    incident = get_object_or_404(Incident, pk=pk)
    verifier(request.user, ECRIRE, "incidents", incident)
    if request.method != "POST":
        return redirect("incidents:detail", pk=pk)
    form = EvenementForm(request.POST)
    if form.is_valid():
        journaliser(incident, auteur=request.user, **form.cleaned_data)
        messages.success(request, "C'est ajouté au suivi du problème.")
        return redirect("incidents:detail", pk=pk)
    return _fiche(request, incident, form=form)


@exige(ECRIRE, "incidents")
@require_POST
def publication(request, pk):
    """Montre le problème aux copropriétaires sous un titre écrit ici, ou le
    retire (`retirer`)."""
    with transaction.atomic():
        incident = get_object_or_404(Incident.objects.select_for_update(), pk=pk)
        verifier(request.user, ECRIRE, "incidents", incident)
        if "retirer" in request.POST:
            if publier(incident, "", request.user):
                messages.success(request, "Les copropriétaires ne voient plus ce problème.")
            return redirect("incidents:detail", pk=pk)
        form = PublicationForm(request.POST)
        if form.is_valid():
            if incident.publiable:
                if publier(incident, form.cleaned_data["titre_public"], request.user):
                    messages.success(request, "Les copropriétaires voient maintenant ce problème.")
                return redirect("incidents:detail", pk=pk)
            form.add_error(None, "Ce problème touche un lot précis : il ne se montre pas.")
    return _fiche(request, incident, publication=form)
