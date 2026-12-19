"""Récap hebdomadaire par mail (panel du 2026-12-19) : le lundi, à chaque
compte qui voit des problèmes ou l'agenda, ce qui est en cours et à venir.
Lancé chaque jour par la boucle des rappels ; ne fait rien hors du lundi
(sauf --forcer) ni deux fois la même semaine (`RecapHebdo`)."""

import logging

from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.db import IntegrityError, transaction
from django.utils import timezone

from copro.identite import expediteur, nom_affiche, pied_de_mail
from incidents.models import RecapHebdo
from incidents.notifications import _lien, recapitulatif

journal = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Envoie le récap hebdomadaire (le lundi, une fois par semaine)."

    def add_arguments(self, parser):
        parser.add_argument("--forcer", action="store_true", help="Envoyer même hors du lundi")

    def handle(self, *args, forcer=False, **options):
        aujourdhui = timezone.localdate()
        if aujourdhui.isoweekday() != 1 and not forcer:
            return
        annee, semaine, _ = aujourdhui.isocalendar()
        try:
            with transaction.atomic():
                RecapHebdo.objects.create(semaine=f"{annee}-W{semaine:02d}")
        except IntegrityError:
            return
        nom, de, pied, lien = nom_affiche(), expediteur(), pied_de_mail(), _lien("/")
        envoyes = echecs = 0
        for utilisateur in get_user_model().objects.filter(is_active=True).prefetch_related("affectations"):
            texte = recapitulatif(utilisateur, aujourdhui) if utilisateur.email else ""
            if not texte:
                continue
            corps = f"Votre point de la semaine.\n\n{texte}\n" + (
                f"\nOuvrir l'espace : {lien}\n" if lien else ""
            )
            try:
                send_mail(f"{nom} : le point de la semaine", corps + "\n" + pied, de, [utilisateur.email])
                envoyes += 1
            except Exception:
                echecs += 1
                journal.exception("récap hebdomadaire non envoyé à un destinataire")
        self.stdout.write(f"récap : {envoyes} mail(s) envoyé(s), {echecs} échec(s).")
