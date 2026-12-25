"""Écran « Membres » : qui a accès, inviter, renvoyer, retirer.

`exige` ouvre l'écran ; `roles_geres` (acces.membres) borne chaque geste."""

import logging

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from acces import membres
from acces.droits import ECRIRE, LIRE, exige
from acces.forms import InvitationForm
from acces.models import Affectation

journal = logging.getLogger(__name__)

ECHEC_MAIL = "Le mail n'est pas parti : aucune invitation n'est enregistrée. Réessayez dans quelques minutes."


def _roles_ou_refus(request):
    roles = membres.roles_geres(request.user)
    if not roles:
        raise PermissionDenied
    return roles


def _invitation(request, pk):
    return get_object_or_404(membres.en_attente(), pk=pk, role__in=_roles_ou_refus(request))


@exige(LIRE, "comptes")
def liste(request):
    affectations = Affectation.objects.select_related("utilisateur", "batiment").order_by(
        "utilisateur__email", "role"
    )
    return render(
        request,
        "acces/membres.html",
        {
            "affectations": affectations.filter(utilisateur__is_active=True),
            "invitations": membres.en_attente().select_related("batiment"),
            "roles_geres": membres.roles_geres(request.user),
        },
    )


def _envoyer(request, email, role, batiment):
    """Vrai si l'invitation est partie ; une panne du relais mail est
    journalisée et dite, sans page d'erreur."""
    try:
        invitation = membres.inviter(email, role, batiment, request.user)
    except OSError:  # smtplib.SMTPException et pannes réseau
        journal.exception("invitation non envoyée")
        messages.error(request, ECHEC_MAIL)
        return False
    messages.success(
        request, f"Invitation envoyée à {invitation.email}, valable jusqu'au {invitation.expire_le:%d/%m/%Y}."
    )
    return True


@exige(ECRIRE, "comptes")
def inviter(request):
    form = InvitationForm(request.POST or None, roles=_roles_ou_refus(request))
    if request.method == "POST" and form.is_valid():
        try:
            if _envoyer(request, **form.cleaned_data):
                return redirect("membres:liste")
        except ValidationError as erreur:
            form.add_error("email", erreur)
    return render(request, "acces/inviter.html", {"form": form}, status=400 if form.errors else 200)


@exige(ECRIRE, "comptes")
@require_POST
def renvoyer(request, pk):
    invitation = _invitation(request, pk)
    try:
        _envoyer(request, invitation.email, invitation.role, invitation.batiment)
    except ValidationError as erreur:
        messages.error(request, " ".join(erreur.messages))
    return redirect("membres:liste")


@exige(ECRIRE, "comptes")
@require_POST
def annuler(request, pk):
    invitation = _invitation(request, pk)
    membres.annuler(invitation, request.user)
    messages.success(request, f"Invitation de {invitation.email} annulée : son lien ne marche plus.")
    return redirect("membres:liste")


@exige(ECRIRE, "comptes")
def retirer(request, pk):
    affectation = get_object_or_404(
        Affectation.objects.select_related("utilisateur", "batiment"),
        pk=pk,
        role__in=_roles_ou_refus(request),
        utilisateur__is_active=True,
    )
    if request.method == "POST":
        try:
            membres.retirer(affectation, request.user)
        except ValidationError as erreur:
            messages.error(request, " ".join(erreur.messages))
        else:
            messages.success(request, f"Accès retiré à {affectation.utilisateur.email}.")
        # Se retirer soi-même ferme aussi cet écran.
        return redirect("accueil" if affectation.utilisateur == request.user else "membres:liste")
    return render(request, "acces/retirer.html", {"affectation": affectation})
