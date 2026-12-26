"""Gestes de l'agent : l'état d'avant et d'après de chaque ligne touchée.

C'est ce qui rend un geste annulable (agent.annulation). Ces états peuvent
porter des noms : ils sont effacés après DUREE_JOURS (agent.annulation.purger),
et le geste ne s'annule plus. Le journal d'audit, lui, garde la trace du geste.
"""

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models

DUREE_JOURS = 30


class Geste(models.Model):
    cree_le = models.DateTimeField(auto_now_add=True)
    vue = models.CharField(max_length=80)
    chemin = models.CharField(max_length=255)
    # [{"modele", "pk", "avant": champs ou None, "apres": champs ou None}]
    etats = models.JSONField(default=list, encoder=DjangoJSONEncoder)
    # Fichiers de documents retirés, gardés le temps que le geste s'annule.
    fichiers = models.JSONField(default=list)
    mails = models.PositiveIntegerField(default=0)
    annule_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-pk"]
        verbose_name = "geste de l'agent"
        verbose_name_plural = "gestes de l'agent"

    def __str__(self):
        return f"Geste n° {self.pk} ({self.vue})"
