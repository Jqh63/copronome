"""Crée une invitation et envoie le lien par mail (le jeton n'est jamais stocké).

manage.py inviter <email> <role> [--batiment "Bâtiment A"] [--url https://copro.example.org]
Sans --url : l'adresse publique de l'instance (COPRONOME_URL_PUBLIQUE).
--premier-president : amorçage d'une instance par le canal d'exploitation —
rôle `president` seulement, et seulement tant qu'aucun président actif
n'existe ni aucune invitation président en attente vers une autre adresse ;
ensuite, le président invite depuis l'application.
"""

from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse
from django.utils import timezone

from acces.models import Affectation, Invitation, Role
from copro.identite import espace, expediteur, nom_affiche, pied_de_mail
from copro.models import Batiment


class Command(BaseCommand):
    help = "Invite une personne avec un rôle (lien valable 7 jours, à usage unique)."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("role", choices=Role.values)
        parser.add_argument("--batiment", help="Nom du bâtiment ; absent = toute la copropriété")
        parser.add_argument("--url", help="Adresse publique de l'instance (défaut : COPRONOME_URL_PUBLIQUE)")
        parser.add_argument(
            "--premier-president",
            action="store_true",
            help="Amorçage : rôle président seulement, refusé si un président actif existe",
        )

    def handle(self, email, role, batiment=None, url=None, premier_president=False, **options):
        if premier_president:
            if role != Role.PRESIDENT:
                raise CommandError("Amorçage : seul le rôle président peut être invité par ce canal.")
            if Affectation.objects.filter(role=Role.PRESIDENT, utilisateur__is_active=True).exists():
                raise CommandError("Un président actif existe déjà : invitez depuis l'application.")
            # Une invitation président encore valide vers une autre adresse
            # deviendrait un 2e président à côté du premier ; le renvoi à la
            # même adresse (mail perdu) reste possible.
            attente = (
                Invitation.objects.filter(
                    role=Role.PRESIDENT, utilisee_le__isnull=True, expire_le__gt=timezone.now()
                )
                .exclude(email=email.strip().lower())
                .order_by("-expire_le")
                .first()
            )
            if attente:
                raise CommandError(
                    "Une invitation président est en attente pour une autre adresse "
                    f"(expire le {attente.expire_le:%d/%m/%Y}) : attendez son acceptation ou son expiration."
                )
        url = url or settings.URL_PUBLIQUE or "http://localhost:8000"
        bat = None
        if batiment:
            bat = Batiment.objects.filter(nom=batiment).first()
            if bat is None:
                raise CommandError(f"Bâtiment inconnu : {batiment}")
        invitation, jeton = Invitation.creer(email, role, batiment=bat)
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
        self.stdout.write(
            self.style.SUCCESS(
                f"Invitation envoyée à {invitation.email} (expire le {invitation.expire_le:%d/%m/%Y})."
            )
        )
