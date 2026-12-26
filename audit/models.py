"""Journal d'audit : qui, quoi, quand, sur quel objet (ADR de conception, § 3).

En ajout seul à deux niveaux : l'ORM refuse toute modification, et sous
Postgres un trigger refuse UPDATE, DELETE et TRUNCATE (migration 0002), y
compris par SQL brut. L'acteur est copié au moment de l'action
(`acteur_nom`) et le lien vers son compte n'est pas une clé étrangère : la
suppression d'un compte ne réécrit pas le journal.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Action(models.TextChoices):
    CONNEXION = "connexion", "Connexion"
    CONNEXION_ECHEC = "connexion_echec", "Échec de connexion"
    DECONNEXION = "deconnexion", "Déconnexion"
    SECOND_FACTEUR_AJOUTE = "second_facteur_ajoute", "Second facteur ajouté"
    SECOND_FACTEUR_RETIRE = "second_facteur_retire", "Second facteur retiré"
    SECOND_FACTEUR_ECHEC = "second_facteur_echec", "Échec du second facteur"
    MOT_DE_PASSE_CHANGE = "mot_de_passe_change", "Mot de passe changé"
    MOT_DE_PASSE_REINITIALISE = "mot_de_passe_reinitialise", "Mot de passe réinitialisé"
    INVITATION_CREEE = "invitation_creee", "Invitation créée"
    INVITATION_ACCEPTEE = "invitation_acceptee", "Invitation acceptée"
    INVITATION_ANNULEE = "invitation_annulee", "Invitation annulée"
    ACCES_RETIRE = "acces_retire", "Accès retiré"
    DOCUMENT_DEPOSE = "document_depose", "Document déposé"
    DOCUMENT_REMPLACE = "document_remplace", "Document remplacé"
    DOCUMENT_VISIBILITE = "document_visibilite", "Lecteurs d'un document changés"
    DOCUMENT_RETIRE = "document_retire", "Document retiré"
    JOURNAL_EXPORTE = "journal_exporte", "Journal d'audit exporté"
    PERSONNE_EFFACEE = "personne_effacee", "Coordonnées d'une personne effacées"
    PERSONNE_AJOUTEE = "personne_ajoutee", "Personne ajoutée"
    PERSONNE_MODIFIEE = "personne_modifiee", "Coordonnées d'une personne modifiées"
    PERSONNE_SUPPRIMEE = "personne_supprimee", "Personne sans lot supprimée"
    PROPRIETAIRES_CHANGES = "proprietaires_changes", "Propriétaires d'un lot changés"
    PROPRIETAIRES_ANNULES = "proprietaires_annules", "Changement de propriétaires annulé"
    PROPRIETAIRES_IMPORTES = "proprietaires_importes", "Propriétaires importés"
    COPROPRIETE_MODIFIEE = "copropriete_modifiee", "Identité de la copropriété modifiée"
    CARNET_MODIFIE = "carnet_modifie", "Échéance inscrite au carnet d'entretien ou retirée"
    LIEN_ICAL_CREE = "lien_ical_cree", "Lien iCal créé"
    LIEN_ICAL_REVOQUE = "lien_ical_revoque", "Lien iCal révoqué"
    AG_FEUILLE_OUVERTE = "ag_feuille_ouverte", "Feuille de présence d'AG ouverte"
    AG_PRESENCE = "ag_presence", "Participation à une AG modifiée"
    AG_VOTE = "ag_vote", "Vote d'AG enregistré"
    AG_VOTE_EFFACE = "ag_vote_efface", "Vote d'AG effacé"
    AG_RETRAIT = "ag_retrait", "Résolution d'AG retirée ou remise au vote"
    AG_CLOTUREE = "ag_cloturee", "Assemblée générale clôturée"
    AG_ROUVERTE = "ag_rouverte", "Assemblée générale rouverte"
    AG_ENVOIS_NOTES = "ag_envois_notes", "Envois d'AG notés"
    AG_ENVOI_MODIFIE = "ag_envoi_modifie", "Envoi d'AG modifié"
    AG_ENVOI_EFFACE = "ag_envoi_efface", "Envoi d'AG effacé"
    AGENT_GESTE = "agent_geste", "Geste de l'agent"
    AGENT_ANNULATION = "agent_annulation", "Geste de l'agent annulé"


class LigneAnnulee(models.Model):
    """Ligne écrite par l'agent puis annulée, qu'un journal en ajout seul empêche
    d'effacer : elle reste en base et ne se lit plus dans l'application."""

    modele = models.CharField(max_length=60)
    objet_id = models.BigIntegerField()
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "ligne annulée"
        verbose_name_plural = "lignes annulées"
        constraints = [models.UniqueConstraint(fields=["modele", "objet_id"], name="ligne_annulee_unique")]

    def __str__(self):
        return f"{self.modele} n° {self.objet_id}"


class SansAnnulees(models.Manager):
    """Gestionnaire par défaut des modèles concernés : listes, fiches et
    relations ignorent les lignes annulées."""

    def get_queryset(self):
        annulees = LigneAnnulee.objects.filter(modele=self.model._meta.label_lower)
        return super().get_queryset().exclude(pk__in=annulees.values("objet_id"))


class JournalAuditQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Journal en ajout seul : modification refusée.")

    def delete(self):
        raise ValidationError("Journal en ajout seul : suppression refusée.")


class JournalAudit(models.Model):
    cree_le = models.DateTimeField(auto_now_add=True)
    acteur = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        related_name="+",
    )
    acteur_nom = models.CharField(max_length=254, blank=True)
    action = models.CharField(max_length=40, choices=Action.choices)
    objet_type = models.CharField(max_length=60, blank=True)
    objet_id = models.CharField(max_length=40, blank=True)
    objet_libelle = models.CharField(max_length=255, blank=True)
    detail = models.JSONField(default=dict, blank=True)

    objects = JournalAuditQuerySet.as_manager()

    class Meta:
        ordering = ["-cree_le", "-pk"]
        verbose_name = "entrée du journal d'audit"
        verbose_name_plural = "journal d'audit"

    def __str__(self):
        return f"{self.cree_le:%d/%m/%Y %H:%M} {self.acteur_nom or '—'} {self.get_action_display()}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError("Journal en ajout seul : modification refusée.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Journal en ajout seul : suppression refusée.")


def journaliser(action, acteur=None, objet=None, acteur_nom="", **detail):
    """Ajoute une entrée. `acteur` = compte qui agit (None = système ou
    anonyme, alors `acteur_nom` peut porter l'identifiant tenté) ; `objet` =
    instance concernée ; `detail` = données utiles, jamais un secret ni un jeton."""
    if acteur is not None and not getattr(acteur, "is_authenticated", False):
        acteur = None
    return JournalAudit.objects.create(
        action=action,
        acteur=acteur,
        acteur_nom=(acteur.get_username() if acteur is not None else acteur_nom)[:254],
        objet_type=objet._meta.label_lower if objet is not None else "",
        objet_id=str(objet.pk) if objet is not None else "",
        objet_libelle=str(objet)[:255] if objet is not None else "",
        detail=detail,
    )
