"""Incidents et leur journal (ADR de conception, § 3).

Le journal est en ajout seul : un événement ne se modifie ni ne se
supprime, et le statut d'un incident ne change que par un événement.
Le nom de la personne qui signale n'est jamais public (ADR, § 3).
"""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction

from audit.models import SansAnnulees
from copro.models import UNE_LIGNE, Batiment, Lot, PartieCommune

# Photo jointe au signalement (panel du 2026-12-19) : JPEG ou PNG seulement,
# type détecté sur le contenu et métadonnées retirées comme pour les documents.
TYPES_PHOTO = {"image/jpeg": ".jpg", "image/png": ".png"}


def _chemin_photo(instance, nom):
    return f"incidents/{uuid.uuid4().hex}{TYPES_PHOTO[instance.photo_type]}"


class Statut(models.TextChoices):
    # Libellés neutres : le syndic peut être un copropriétaire qui se sert de
    # l'application, et transmet alors le problème à une entreprise.
    NOUVEAU = "nouveau", "Nouveau"
    TRANSMIS = "transmis", "Transmis"
    EN_COURS = "en_cours", "En cours"
    RESOLU = "resolu", "Résolu"
    CLOS = "clos", "Clos"


class Incident(models.Model):
    class Priorite(models.TextChoices):
        BASSE = "basse", "Basse"
        NORMALE = "normale", "Normale"
        HAUTE = "haute", "Haute"
        URGENTE = "urgente", "Urgente"

    titre = models.CharField(max_length=200)
    description = models.TextField()
    statut = models.CharField(max_length=20, choices=Statut.choices, default=Statut.NOUVEAU, editable=False)
    priorite = models.CharField(max_length=20, choices=Priorite.choices, default=Priorite.NORMALE)
    batiment = models.ForeignKey(
        Batiment, null=True, blank=True, on_delete=models.PROTECT, help_text="Vide = toute la copropriété"
    )
    partie_commune = models.ForeignKey(PartieCommune, null=True, blank=True, on_delete=models.PROTECT)
    lot = models.ForeignKey(Lot, null=True, blank=True, on_delete=models.PROTECT)
    prestataire = models.CharField(max_length=200, blank=True)
    transmis_syndic_le = models.DateField(null=True, blank=True, editable=False)
    relance_prevue_le = models.DateField(null=True, blank=True, help_text="Date de relance")
    # Ce que lisent les copropriétaires du bâtiment (panel du 2026-12-25) : un
    # titre distinct, écrit par le conseil. Vide = non publié ; ni la description,
    # ni la photo, ni l'auteur ne sortent jamais avec lui.
    titre_public = models.CharField(
        max_length=120, blank=True, default="", db_default="", validators=[UNE_LIGNE], editable=False
    )
    signale_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    photo = models.FileField(upload_to=_chemin_photo, blank=True, editable=False)
    photo_type = models.CharField(max_length=20, blank=True, editable=False)
    photo_taille = models.PositiveBigIntegerField(default=0, editable=False)
    cree_le = models.DateTimeField(auto_now_add=True)
    maj_le = models.DateTimeField(auto_now=True)

    objects = SansAnnulees()

    class Meta:
        ordering = ["-cree_le"]
        verbose_name = "incident"

    def __str__(self):
        return self.titre

    @property
    def publiable(self):
        """Un problème rattaché à un lot désigne un voisin : jamais publié."""
        return self.lot_id is None

    def clean(self):
        # Le bâtiment se déduit de la localisation ; il doit lui être cohérent.
        for source in (self.lot, self.partie_commune):
            if source is not None and source.batiment_id is not None:
                if self.batiment_id is None:
                    self.batiment_id = source.batiment_id
                elif self.batiment_id != source.batiment_id:
                    raise ValidationError("La localisation appartient à un autre bâtiment que celui choisi.")


class EvenementQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Journal en ajout seul : modification refusée.")

    def delete(self):
        raise ValidationError("Journal en ajout seul : suppression refusée.")


class Evenement(models.Model):
    class Type(models.TextChoices):
        CREATION = "creation", "Création"
        COMMENTAIRE = "commentaire", "Commentaire"
        STATUT = "statut", "Changement de statut"
        TRANSMISSION = "transmission", "Transmission (syndic ou entreprise)"
        RELANCE = "relance", "Relance"
        REPONSE_SYNDIC = "reponse_syndic", "Réponse reçue"
        PUBLICATION = "publication", "Montré aux copropriétaires"
        RETRAIT = "retrait", "Retiré de la vue des copropriétaires"

    incident = models.ForeignKey(Incident, on_delete=models.PROTECT, related_name="evenements")
    type = models.CharField(max_length=20, choices=Type.choices)
    texte = models.TextField(blank=True)
    nouveau_statut = models.CharField(max_length=20, choices=Statut.choices, blank=True)
    auteur = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    cree_le = models.DateTimeField(auto_now_add=True)

    objects = SansAnnulees.from_queryset(EvenementQuerySet)()

    class Meta:
        ordering = ["cree_le", "pk"]
        verbose_name = "événement"

    def __str__(self):
        return f"{self.get_type_display()} — {self.incident}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError("Journal en ajout seul : modification refusée.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Journal en ajout seul : suppression refusée.")


# Écrits par la création et par `publier`, jamais choisis dans le formulaire du suivi.
TYPES_AUTOMATIQUES = {Evenement.Type.CREATION, Evenement.Type.PUBLICATION, Evenement.Type.RETRAIT}


# Statut qu'impose chaque type d'événement (vide = inchangé).
STATUT_IMPOSE = {Evenement.Type.TRANSMISSION: Statut.TRANSMIS}


@transaction.atomic
def journaliser(incident, type, auteur, texte="", nouveau_statut=""):
    """Seul chemin d'écriture du journal : ajoute l'événement et applique
    son effet sur l'incident (statut, date de transmission)."""
    nouveau_statut = STATUT_IMPOSE.get(type, nouveau_statut)
    if type == Evenement.Type.STATUT and not nouveau_statut:
        raise ValidationError("Un changement de statut doit indiquer le nouveau statut.")
    evenement = Evenement.objects.create(
        incident=incident, type=type, auteur=auteur, texte=texte, nouveau_statut=nouveau_statut or ""
    )
    champs = []
    if nouveau_statut and nouveau_statut != incident.statut:
        incident.statut = nouveau_statut
        champs.append("statut")
    if type == Evenement.Type.TRANSMISSION and incident.transmis_syndic_le is None:
        incident.transmis_syndic_le = evenement.cree_le.date()
        champs.append("transmis_syndic_le")
    if champs:
        incident.save(update_fields=[*champs, "maj_le"])
    return evenement


@transaction.atomic
def publier(incident, titre_public, auteur):
    """Montre le problème aux copropriétaires sous ce titre, ou le retire (titre
    vide). Le suivi dit qui et quand, jamais le titre : il est en ajout seul, un
    nom écrit par erreur n'en partirait plus. Faux si rien ne change.

    L'incident est verrouillé par l'appelant."""
    if titre_public and not incident.publiable:
        raise ValidationError("Un problème rattaché à un lot ne se montre pas aux copropriétaires.")
    if titre_public == incident.titre_public:
        return False
    incident.titre_public = titre_public
    incident.save(update_fields=["titre_public", "maj_le"])
    journaliser(incident, Evenement.Type.PUBLICATION if titre_public else Evenement.Type.RETRAIT, auteur)
    return True


class RecapHebdo(models.Model):
    """Une ligne par semaine ISO où le récap est parti : la boucle des rappels
    tourne chaque jour et peut redémarrer, le récap ne part qu'une fois."""

    semaine = models.CharField(max_length=8, unique=True)  # « 2026-W51 »
    envoye_le = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.semaine
