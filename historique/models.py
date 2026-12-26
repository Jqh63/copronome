"""Historique des données : l'état d'avant et d'après de chaque ligne changée.

Écrit par la base seule (triggers, base.sql) : l'app n'a que la lecture. Un
« geste » réunit les lignes d'une même demande ; il porte le numéro de sa
première ligne. Gardé 12 mois (historique_purger). Postgres seulement : sous
SQLite (développement), la table reste vide."""

from django.db import models


class Ligne(models.Model):
    cree_le = models.DateTimeField()
    geste = models.CharField(max_length=60, db_index=True)
    # Déclarés par l'app (historique.contexte) ; vides pour une tâche du serveur.
    acteur_id = models.BigIntegerField(null=True)
    origine = models.CharField(max_length=100)
    annule = models.CharField(max_length=60)  # geste que cette ligne défait
    table_nom = models.CharField(max_length=63)
    objet_id = models.BigIntegerField()
    avant = models.JSONField(null=True)  # vide : création
    apres = models.JSONField(null=True)  # vide : suppression
    forme = models.CharField(max_length=32)
    annulable = models.BooleanField()
    effacee = models.BooleanField()

    class Meta:
        ordering = ["pk"]
        verbose_name = "ligne d'historique"
        verbose_name_plural = "lignes d'historique"
        indexes = [models.Index(fields=["table_nom", "objet_id"], name="historique_objet")]

    def __str__(self):
        return f"{self.table_nom} n° {self.objet_id} : {self.get_operation()}"

    def get_operation(self):
        if self.effacee:
            return "effacement"
        return "création" if self.avant is None else "suppression" if self.apres is None else "modification"
