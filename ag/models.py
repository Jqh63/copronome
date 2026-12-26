"""Assemblées générales : préparation des résolutions (ADR de conception, § 2).

Préparation (ordre du jour, demande d'inscription à notifier au syndic),
puis séance : feuille de présence, pouvoirs et votes (`ag.seance`), majorités
(`ag.majorites`). Une assemblée concerne toute la copropriété : pas de
`batiment` (acces.droits, DOMAINES_COPRO_ENTIERE).

Les règles de droit citées ici ont été lues sur Légifrance le 2026-12-23
(loi n° 65-557 du 10 juillet 1965, décret n° 67-223 du 17 mars 1967).
"""

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q

from copro.models import CleRepartition, Personne
from documents.models import Document
from echeances.models import BORNES_DATE


class Majorite(models.TextChoices):
    ARTICLE_24 = "24", "Majorité simple (art. 24)"
    ARTICLE_25 = "25", "Majorité absolue (art. 25)"
    ARTICLE_26 = "26", "Double majorité (art. 26)"
    UNANIMITE = "unanimite", "Unanimité"
    SANS_VOTE = "sans_vote", "Information, sans vote"


# Ce que chaque majorité exige, en clair (loi, art. 24 I, 25, 25-1, 26, 26-1).
EXPLICATIONS_MAJORITE = {
    Majorite.ARTICLE_24: "Plus de voix pour que contre, parmi les présents, représentés et votants "
    "par correspondance. Les abstentions ne comptent pas.",
    Majorite.ARTICLE_25: "Plus de la moitié des voix de tous les copropriétaires, absents compris. "
    "Si le projet n'obtient qu'au moins le tiers de ces voix, un second vote a lieu aussitôt "
    "à la majorité simple (art. 25-1).",
    Majorite.ARTICLE_26: "Plus de la moitié des copropriétaires, réunissant au moins les deux tiers "
    "de toutes les voix. Un second vote à la majorité absolue est possible sous conditions (art. 26-1).",
    Majorite.UNANIMITE: "Toutes les voix de tous les copropriétaires.",
    Majorite.SANS_VOTE: "Point d'information : l'assemblée en discute sans rien décider.",
}


class AssembleeGenerale(models.Model):
    titre = models.CharField(max_length=150, help_text="Ex. : Assemblée générale annuelle 2027")
    date = models.DateField(
        "date prévue", null=True, blank=True, validators=BORNES_DATE, help_text="Vide si pas encore fixée"
    )
    heure = models.TimeField(null=True, blank=True)
    lieu = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True, help_text="Notes de préparation, jamais imprimées")
    # Convocation (décret, art. 9) et formulaire de vote par correspondance.
    organisateur = models.CharField(
        "qui convoque",
        max_length=200,
        blank=True,
        help_text="En général le syndic : nom, et qualité si ce n'est pas lui",
    )
    organisateur_adresse = models.TextField("son adresse postale", blank=True)
    organisateur_email = models.EmailField(
        "son adresse électronique",
        blank=True,
        help_text="Les votes par correspondance peuvent y être envoyés",
    )
    consultation_pieces = models.TextField(
        "consultation des justificatifs des charges",
        blank=True,
        help_text="Lieu, jours et heures. Ex. : au bureau du syndic, lundi 3 mai de 9 h à 12 h",
    )
    convocation_envoyee_le = models.DateField(
        "convocation envoyée le",
        null=True,
        blank=True,
        validators=BORNES_DATE,
        help_text="À remplir une fois l'envoi fait",
    )
    cle_voix = models.ForeignKey(
        CleRepartition, null=True, blank=True, editable=False, on_delete=models.PROTECT, related_name="+"
    )
    # Procès-verbal (décret, art. 15 et 17).
    president_seance = models.CharField(
        "président de séance",
        max_length=200,
        blank=True,
        help_text="Élu par l'assemblée en début de réunion ; jamais le syndic ni ses proches",
    )
    secretaire = models.CharField(
        "secrétaire",
        max_length=200,
        blank=True,
        help_text="Le syndic, sauf si l'assemblée en décide autrement",
    )
    scrutateurs = models.CharField(max_length=300, blank=True, help_text="S'il y en a")
    heure_fin = models.TimeField("fin de la réunion", null=True, blank=True)
    incidents_techniques = models.TextField(
        blank=True,
        help_text="Panne de visioconférence ou de téléphone qui a empêché quelqu'un de voter : "
        "qui, et sur quelle résolution",
    )
    close_le = models.DateTimeField("clôturée le", null=True, blank=True, editable=False)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        # Sans date d'abord : ce sont celles qu'on prépare.
        ordering = [F("date").desc(nulls_first=True), "-pk"]
        verbose_name = "assemblée générale"
        verbose_name_plural = "assemblées générales"

    def __str__(self):
        return self.titre

    def ordre_du_jour(self):
        """Résolutions dans l'ordre, chacune avec son `numero` (1, 2, 3…).

        Le numéro se déduit du rang : une résolution conditionnelle cite
        ainsi toujours le bon numéro, même après un déplacement."""
        resolutions = list(self.resolutions.all())
        par_pk = {}
        for numero, resolution in enumerate(resolutions, start=1):
            resolution.numero = numero
            par_pk[resolution.pk] = resolution
        for resolution in resolutions:
            resolution.condition = par_pk.get(resolution.si_rejet_de_id or resolution.si_adoption_de_id)
        return resolutions


class Resolution(models.Model):
    assemblee = models.ForeignKey(AssembleeGenerale, on_delete=models.CASCADE, related_name="resolutions")
    rang = models.PositiveIntegerField(editable=False)
    titre = models.CharField(max_length=200)
    texte = models.TextField(
        "projet de résolution", help_text="Le texte exact soumis au vote. Remplacez chaque « … »."
    )
    majorite = models.CharField("majorité", max_length=10, choices=Majorite.choices)
    fondement = models.CharField(
        "texte de loi", max_length=300, blank=True, help_text="Article qui fixe cette majorité"
    )
    expose = models.TextField(
        "explication", blank=True, help_text="Pourquoi cette résolution, en quelques phrases"
    )
    pieces = models.TextField(
        "pièces à joindre", blank=True, help_text="Une par ligne : contrat, devis, projet…"
    )
    # Repli : PROTECT, car effacer la résolution visée rendrait le repli
    # inconditionnel sans que personne ne le voie.
    si_rejet_de = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="replis",
        verbose_name="seulement si cette résolution est rejetée",
        help_text="Pour une solution de repli. Vide = toujours soumise au vote",
    )
    # Suite : même protection, pour la même raison.
    si_adoption_de = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="suites",
        verbose_name="seulement si cette résolution est adoptée",
        help_text="Pour une décision qui n'a de sens qu'avec une autre. Vide = toujours soumise au vote",
    )

    amendee = models.BooleanField(
        "texte modifié en séance",
        default=False,
        editable=False,
        help_text="Un vote « pour » par correspondance ne compte alors plus (loi, art. 17-1 A)",
    )
    texte_vote = models.TextField("texte voté, modifié en séance", blank=True, editable=False)
    reserves = models.TextField(
        "réserves",
        blank=True,
        help_text="Réserves d'un opposant sur la régularité de la décision, avec son nom (décret, art. 17)",
    )
    retrait_motif = models.CharField(
        "pas mise au vote, pourquoi",
        max_length=300,
        blank=True,
        help_text="Ex. : le candidat s'est retiré. Vide si la résolution est votée",
    )

    class Meta:
        ordering = ["rang", "pk"]
        verbose_name = "résolution"
        constraints = [
            models.CheckConstraint(
                condition=Q(si_rejet_de__isnull=True) | ~Q(si_rejet_de=F("pk")),
                name="resolution_repli_autre_resolution",
            ),
            models.CheckConstraint(
                condition=Q(si_adoption_de__isnull=True)
                | (~Q(si_adoption_de=F("pk")) & Q(si_rejet_de__isnull=True)),
                name="resolution_suite_autre_resolution",
            ),
        ]

    def __str__(self):
        return self.titre

    @property
    def explication_majorite(self):
        return EXPLICATIONS_MAJORITE[self.majorite]

    @property
    def liste_pieces(self):
        return [ligne.strip() for ligne in self.pieces.splitlines() if ligne.strip()]

    @property
    def a_completer(self):
        """Vrai tant que la trame d'une résolution type n'est pas remplie."""
        return "…" in self.titre or "…" in self.texte

    def clean(self):
        if self.pk and self.majorite == Majorite.SANS_VOTE and dependantes(self).exists():
            raise ValidationError(
                {"majorite": "Une autre résolution dépend de celle-ci : elle doit être votée."}
            )
        if self.si_rejet_de and self.si_adoption_de:
            raise ValidationError({"si_adoption_de": "Choisissez une seule condition : rejet ou adoption."})
        champ = "si_adoption_de" if self.si_adoption_de else "si_rejet_de"
        visee = getattr(self, champ)
        if visee is None:
            return
        if visee.assemblee_id != self.assemblee_id:
            raise ValidationError({champ: "Cette résolution appartient à une autre assemblée."})
        if visee.majorite == Majorite.SANS_VOTE:
            raise ValidationError({champ: "Un point sans vote n'est ni adopté ni rejeté."})
        if self.rang is not None and visee.rang >= self.rang:
            raise ValidationError({champ: "Cette résolution doit être votée après celle dont elle dépend."})


def dependantes(resolution):
    """Résolutions dont la mise au vote dépend du résultat de celle-ci."""
    return Resolution.objects.filter(Q(si_rejet_de=resolution) | Q(si_adoption_de=resolution))


class Votant(models.Model):
    """Ligne de la feuille de présence (décret, art. 14) : un copropriétaire,
    ou les cotitulaires d'un lot, qui n'ont qu'un représentant (loi, art. 23).

    Copie figée à l'ouverture de la feuille : une vente ou une correction de
    tantièmes ne réécrit pas une assemblée tenue."""

    class Mode(models.TextChoices):
        ABSENT = "absent", "Absent"
        PRESENT = "present", "Présent"
        DISTANCE = "distance", "À distance (visioconférence, téléphone)"
        REPRESENTE = "represente", "Représenté (pouvoir)"
        CORRESPONDANCE = "correspondance", "Vote par correspondance"

    assemblee = models.ForeignKey(AssembleeGenerale, on_delete=models.CASCADE, related_name="votants")
    # Fiches des titulaires, pour leur notifier le procès-verbal. Le nom et
    # l'adresse imprimés restent la copie figée ci-dessous.
    personnes = models.ManyToManyField(Personne, related_name="+", blank=True, editable=False)
    nom = models.CharField(max_length=500)
    adresse = models.TextField(blank=True)
    lots = models.TextField()
    voix = models.PositiveIntegerField()
    cotitulaires = models.BooleanField(default=False)
    mode = models.CharField("participation", max_length=15, choices=Mode.choices, default=Mode.ABSENT)
    representant_commun = models.CharField(
        max_length=200, blank=True, help_text="Indivision ou usufruit : la personne qui vote pour tous"
    )
    mandataire = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="mandants",
        verbose_name="pouvoir donné à un copropriétaire",
    )
    mandataire_externe = models.CharField(
        "ou à une autre personne", max_length=300, blank=True, help_text="Nom et adresse"
    )
    pouvoir_attribue_par = models.CharField(
        "pouvoir en blanc attribué par",
        max_length=200,
        blank=True,
        help_text="Seulement si le pouvoir ne nommait personne : qui a désigné le mandataire",
    )
    formulaire_recu_le = models.DateField(
        "formulaire reçu le", null=True, blank=True, help_text="Pour un vote par correspondance"
    )

    class Meta:
        ordering = ["nom", "pk"]
        verbose_name = "votant"

    def __str__(self):
        return self.nom

    @property
    def participe(self):
        return self.mode != self.Mode.ABSENT

    @property
    def nom_du_mandataire(self):
        return self.mandataire.nom if self.mandataire_id else self.mandataire_externe


class Vote(models.Model):
    class Sens(models.TextChoices):
        POUR = "pour", "Pour"
        CONTRE = "contre", "Contre"
        ABSTENTION = "abstention", "Abstention"
        # Formulaire par correspondance laissé vide sur cette question : pas
        # une abstention, le copropriétaire n'est pas compté.
        VIDE = "vide", "Rien de coché"

    resolution = models.ForeignKey(Resolution, on_delete=models.PROTECT, related_name="votes")
    votant = models.ForeignKey(Votant, on_delete=models.PROTECT, related_name="votes")
    tour = models.PositiveSmallIntegerField(default=1)
    sens = models.CharField(max_length=10, choices=Sens.choices)
    # Copié au moment du vote : la participation peut changer en séance.
    par_correspondance = models.BooleanField(default=False)

    class Meta:
        ordering = ["votant__nom", "pk"]
        verbose_name = "vote"
        constraints = [
            models.UniqueConstraint(fields=["resolution", "votant", "tour"], name="vote_unique_par_tour"),
            models.CheckConstraint(condition=Q(tour__in=(1, 2)), name="vote_tour_1_ou_2"),
        ]

    def __str__(self):
        return f"{self.votant} : {self.get_sens_display().lower()}"


class Envoi(models.Model):
    """Envoi de la convocation ou du procès-verbal à une personne (règles :
    `ag.envois`). Le nom n'est pas recopié : la purge l'efface sur la fiche."""

    class Nature(models.TextChoices):
        CONVOCATION = "convocation", "Convocation"
        PROCES_VERBAL = "proces-verbal", "Procès-verbal"

    class Moyen(models.TextChoices):
        ELECTRONIQUE = "electronique", "Recommandé électronique"
        POSTAL = "postal", "Recommandé papier avec avis de réception"
        MAIN_PROPRE = "main_propre", "Remise en main propre contre signature"

    assemblee = models.ForeignKey(AssembleeGenerale, on_delete=models.PROTECT, related_name="envois")
    nature = models.CharField(max_length=15, choices=Nature.choices, editable=False)
    personne = models.ForeignKey(Personne, on_delete=models.PROTECT, related_name="envois_ag", editable=False)
    moyen = models.CharField(max_length=15, choices=Moyen.choices)
    envoye_le = models.DateField("envoyé le", validators=BORNES_DATE)
    notifie_le = models.DateField(
        "présenté le",
        null=True,
        blank=True,
        validators=BORNES_DATE,
        help_text="La date qui compte : première présentation du recommandé papier, ou avis électronique "
        "transmis au destinataire. Vide si vous ne la connaissez pas encore",
    )
    reference = models.CharField(
        "numéro d'envoi", max_length=100, blank=True, help_text="Numéro du recommandé, s'il y en a un"
    )
    preuve = models.ForeignKey(
        Document,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Avis de réception, justificatif ou feuille signée, déposé dans Documents",
    )

    class Meta:
        ordering = ["personne__nom", "personne__prenom", "pk"]
        verbose_name = "envoi"
        constraints = [
            models.UniqueConstraint(
                fields=["assemblee", "nature", "personne"], name="envoi_unique_par_personne"
            ),
            models.CheckConstraint(
                condition=Q(notifie_le__isnull=True) | Q(notifie_le__gte=F("envoye_le")),
                name="envoi_presente_apres_depart",
            ),
        ]

    def __str__(self):
        return f"{self.get_nature_display()}, fiche n° {self.personne_id}"


class AssembleeClose(ValidationError):
    """Écriture refusée : le procès-verbal est établi."""

    def __init__(self, assemblee):
        super().__init__("Cette assemblée est clôturée : plus rien ne change.")
        self.assemblee = assemblee


def verrouiller(assemblee):
    """Sérialise les écritures d'une même assemblée et les refuse une fois
    qu'elle est close. À appeler dans une transaction, avant toute écriture."""
    assemblee = AssembleeGenerale.objects.select_for_update().get(pk=assemblee.pk)
    if assemblee.close_le:
        raise AssembleeClose(assemblee)
    return assemblee


@transaction.atomic
def ajouter(resolution):
    """Place la résolution en fin d'ordre du jour."""
    verrouiller(resolution.assemblee)
    dernier = resolution.assemblee.resolutions.aggregate(dernier=models.Max("rang"))["dernier"]
    resolution.rang = (dernier or 0) + 1
    resolution.full_clean()
    resolution.save()
    return resolution


@transaction.atomic
def deplacer(resolution, sens):
    """Échange la résolution avec sa voisine (`sens` : -1 monte, +1 descend).
    Refuse de placer un repli ou une suite avant la résolution visée."""
    verrouiller(resolution.assemblee)
    ordre = list(resolution.assemblee.resolutions.all())
    depart = next(i for i, r in enumerate(ordre) if r.pk == resolution.pk)
    arrivee = depart + sens
    if not 0 <= arrivee < len(ordre):
        return
    ordre[depart], ordre[arrivee] = ordre[arrivee], ordre[depart]
    positions = {r.pk: i for i, r in enumerate(ordre)}
    visees = ((r, r.si_rejet_de_id or r.si_adoption_de_id) for r in ordre)
    if any(visee and positions[visee] > positions[r.pk] for r, visee in visees):
        raise ValidationError("Une résolution (repli ou suite) reste placée après celle dont elle dépend.")
    for rang, r in enumerate(ordre, start=1):
        r.rang = rang
    Resolution.objects.bulk_update(ordre, ["rang"])
