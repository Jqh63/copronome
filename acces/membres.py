"""Membres : qui peut donner ou retirer quel accès, et l'envoi des invitations.

Le droit « écrire les comptes » (acces.droits) ouvre l'écran ; la table
ci-dessous borne en plus les rôles qu'il permet de donner ou de retirer :

- l'administrateur technique ne se donne jamais depuis l'application ;
- le syndic non professionnel ne donne ni ne retire aucun accès : le conseil
  syndical le contrôle (loi n° 65-557, art. 21), il ne choisit pas qui en
  est, ni ne s'ouvre à lui-même les documents réservés au conseil ;
- un copropriétaire s'invite depuis sa fiche : son accès dure tant qu'il
  possède un lot (acces.droits) ;
- le syndic professionnel, encore sans aucun droit, ne s'invite pas : le
  compte ne verrait rien.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from acces.droits import ECRIRE, en_vigueur, peut
from acces.models import Affectation, Invitation, Role
from audit.models import Action, journaliser
from copro.identite import espace, expediteur, nom_affiche, pied_de_mail

ROLES_GERES = (Role.MEMBRE_CS, Role.PRESIDENT, Role.CONTROLEUR, Role.SYNDIC_NON_PRO, Role.COPROPRIETAIRE)
GERANTS = {Role.ADMIN, Role.PRESIDENT}


def roles_retirables(utilisateur):
    """L'accès de l'agent se retire depuis l'écran, mais ne s'y donne pas."""
    roles = roles_geres(utilisateur)
    return (*roles, Role.AGENT) if roles else ()


def roles_geres(utilisateur):
    """Rôles que ce compte peut donner et retirer (vide : aucun)."""
    if not peut(utilisateur, ECRIRE, "comptes"):
        return ()
    # Un gérant l'est sur toute la copropriété, jamais sur un seul bâtiment.
    if any(a.role in GERANTS and a.batiment_id is None for a in utilisateur.affectations.all()):
        return ROLES_GERES
    return ()


def envoyer_invitation(email, role, batiment=None, url=None, creee_par=None, personne=None):
    """Crée l'invitation et envoie le lien. Tout ou rien : si le mail ne part
    pas, l'exception remonte et rien n'est enregistré."""
    url = url or settings.URL_PUBLIQUE or "http://localhost:8000"
    with transaction.atomic():
        invitation, jeton = Invitation.creer(
            email, role, batiment=batiment, creee_par=creee_par, personne=personne
        )
        lien = url.rstrip("/") + reverse("accepter_invitation", args=[jeton])
        send_mail(
            f"Invitation : {nom_affiche()}",
            f"Vous êtes invité·e sur {espace()} "
            f"({invitation.get_role_display()}).\n\n"
            f"Créez votre compte avec ce lien, valable 7 jours et utilisable une seule fois :\n{lien}\n\n"
            f"Vous n'attendiez pas cette invitation ? Ignorez ce mail : sans le lien, rien n'est créé.\n\n"
            + pied_de_mail(),
            expediteur(),
            [invitation.email],
        )
    return invitation


def en_attente():
    return Invitation.objects.filter(utilisee_le__isnull=True, expire_le__gt=timezone.now())


def _annuler(invitations, acteur):
    """Coupe des liens encore valables (sous verrou : une acceptation en cours
    finit d'abord, et l'invitation utilisée n'est plus touchée)."""
    for invitation in invitations.select_for_update():
        invitation.expire_le = timezone.now()
        invitation.save(update_fields=["expire_le"])
        journaliser(Action.INVITATION_ANNULEE, acteur=acteur, objet=invitation, role=invitation.role)


@transaction.atomic
def inviter(email, role, batiment, acteur, personne=None):
    """Invite ou renvoie : un seul lien valable par adresse, rôle et périmètre."""
    email = email.strip().lower()
    if role != Role.COPROPRIETAIRE:
        personne = None
    elif not en_vigueur(Affectation(role=role, personne=personne)):
        raise ValidationError("Choisissez la fiche de quelqu'un qui possède un lot aujourd'hui.")
    acces = Affectation.objects.filter(
        utilisateur__email__iexact=email, utilisateur__is_active=True, role=role, batiment=batiment
    )
    # L'accès éteint d'un ancien copropriétaire n'empêche pas de le réinviter
    # avec sa nouvelle fiche.
    if any(en_vigueur(a) for a in acces):
        raise ValidationError("Cette personne a déjà cet accès.")
    _annuler(en_attente().filter(email=email, role=role, batiment=batiment), acteur)
    return envoyer_invitation(email, role, batiment=batiment, creee_par=acteur, personne=personne)


@transaction.atomic
def annuler(invitation, acteur):
    _annuler(en_attente().filter(pk=invitation.pk), acteur)


@transaction.atomic
def retirer(affectation, acteur):
    """Retire un accès ; le compte reste, sans aucun droit s'il n'en a plus.

    Le dernier président actif de toute la copropriété ne se retire pas : plus
    personne ne pourrait inviter. Les présidents sont verrouillés ensemble,
    sinon deux retraits croisés n'en laisseraient aucun."""
    presidents = list(
        Affectation.objects.select_for_update(of=("self",))
        .filter(role=Role.PRESIDENT, batiment__isnull=True, utilisateur__is_active=True)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    if presidents == [affectation.pk]:
        raise ValidationError("C'est le seul président : invitez d'abord son successeur.")
    utilisateur = affectation.utilisateur
    journaliser(
        Action.ACCES_RETIRE,
        acteur=acteur,
        objet=affectation,
        role=affectation.role,
        batiment=affectation.batiment.nom if affectation.batiment else "",
    )
    # Un lien encore valable rendrait aussitôt l'accès retiré.
    _annuler(
        en_attente().filter(
            email__iexact=utilisateur.email, role=affectation.role, batiment=affectation.batiment
        ),
        acteur,
    )
    affectation.delete()
