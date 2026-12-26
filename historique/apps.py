from django.apps import AppConfig
from django.db import connections
from django.db.models.signals import post_migrate


def _poser(using, **kwargs):
    from historique.suivi import poser

    poser(connections[using])


class HistoriqueConfig(AppConfig):
    name = "historique"

    def ready(self):
        # Émis après toutes les migrations : une table neuve est suivie sans y penser.
        post_migrate.connect(_poser, sender=self)
