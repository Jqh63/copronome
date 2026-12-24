"""Prévient par mail qu'une tâche de la passe quotidienne a échoué (docker/entrypoint.sh)."""

from django.core.management.base import BaseCommand

from copronome.alerte import alerter


class Command(BaseCommand):
    help = "Alerte par mail : tâches en échec de la passe quotidienne"

    def add_arguments(self, parser):
        parser.add_argument("taches", nargs="+", choices=["rappels", "recap", "purge"])

    def handle(self, *args, taches, **options):
        alerter(f"Passe quotidienne en échec : {', '.join(taches)}")
