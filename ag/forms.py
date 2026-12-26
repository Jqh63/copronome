from django import forms

from acces.droits import LIRE, filtre_documents, peut
from ag.envois import MOYENS
from ag.models import AssembleeGenerale, Envoi, Majorite, Resolution, Votant, Vote
from copro.models import CleRepartition, Personne
from documents.models import Document


class AssembleeForm(forms.ModelForm):
    class Meta:
        model = AssembleeGenerale
        fields = ["titre", "date", "heure", "lieu", "notes"]
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "heure": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }


class ConvocationForm(forms.ModelForm):
    class Meta:
        model = AssembleeGenerale
        fields = [
            "organisateur",
            "organisateur_adresse",
            "organisateur_email",
            "consultation_pieces",
            "convocation_envoyee_le",
        ]
        widgets = {"convocation_envoyee_le": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}


class ProcesVerbalForm(forms.ModelForm):
    class Meta:
        model = AssembleeGenerale
        fields = ["president_seance", "secretaire", "scrutateurs", "heure_fin", "incidents_techniques"]
        widgets = {"heure_fin": forms.TimeInput(attrs={"type": "time"}, format="%H:%M")}


class ReservesForm(forms.ModelForm):
    class Meta:
        model = Resolution
        fields = ["reserves"]


class RetraitForm(forms.ModelForm):
    class Meta:
        model = Resolution
        fields = ["retrait_motif"]


class ReouvertureForm(forms.Form):
    motif = forms.CharField(label="Ce qu'il faut corriger", max_length=200)


class ResolutionForm(forms.ModelForm):
    class Meta:
        model = Resolution
        fields = [
            "titre",
            "texte",
            "majorite",
            "fondement",
            "expose",
            "pieces",
            "si_rejet_de",
            "si_adoption_de",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Seules les résolutions votées plus haut dans la même assemblée.
        candidates = self.instance.assemblee.resolutions.exclude(majorite=Majorite.SANS_VOTE)
        if self.instance.pk:
            candidates = candidates.filter(rang__lt=self.instance.rang)
        for champ in ("si_rejet_de", "si_adoption_de"):
            self.fields[champ].queryset = candidates
            self.fields[champ].empty_label = "Toujours soumise au vote"


class FeuilleForm(forms.Form):
    cle = forms.ModelChoiceField(
        CleRepartition.objects.all(),
        label="Clé qui donne les voix",
        empty_label=None,
        help_text="La clé des parties communes générales, celle du règlement de copropriété",
    )


class ParticipationForm(forms.ModelForm):
    """Les règles (plafond de pouvoirs, délais) sont dans `seance`."""

    class Meta:
        model = Votant
        fields = [
            "mode",
            "representant_commun",
            "mandataire",
            "mandataire_externe",
            "pouvoir_attribue_par",
            "formulaire_recu_le",
        ]
        widgets = {
            "mode": forms.RadioSelect,
            "formulaire_recu_le": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["mandataire"].queryset = self.instance.assemblee.votants.filter(
            mode__in=(Votant.Mode.PRESENT, Votant.Mode.DISTANCE)
        ).exclude(pk=self.instance.pk)
        self.fields["mandataire"].empty_label = "Aucun"
        if not self.instance.cotitulaires:
            del self.fields["representant_commun"]


class VoteForm(forms.Form):
    """Un choix par participant ; ceux laissés vides prennent `reste`, sauf les
    votes par correspondance, à recopier un par un du formulaire reçu."""

    EN_SEANCE = [choix for choix in Vote.Sens.choices if choix[0] != Vote.Sens.VIDE]

    reste = forms.ChoiceField(
        label="Tous ceux qui ne sont pas renseignés ci-dessous",
        choices=[("", "À renseigner un par un"), *EN_SEANCE],
        required=False,
        help_text="Sauf les votes par correspondance : recopiez chaque formulaire.",
    )

    def __init__(self, *args, participants, tour, amendee, texte_vote="", **kwargs):
        super().__init__(*args, **kwargs)
        self.participants = participants
        if tour == 1:
            self.fields["amendee"] = forms.BooleanField(
                label="Le texte a été modifié en séance",
                required=False,
                initial=amendee,
                help_text="Les votes « pour » reçus par correspondance ne comptent alors plus "
                "(loi du 10 juillet 1965, art. 17-1 A).",
            )
            self.fields["texte_vote"] = forms.CharField(
                label="Nouveau texte, tel qu'il est voté",
                widget=forms.Textarea,
                required=False,
                initial=texte_vote,
                help_text="Seulement si le texte a été modifié en séance",
            )
        for votant in participants:
            precision = (
                f" — {votant.get_mode_display().lower()}" if votant.mode != Votant.Mode.PRESENT else ""
            )
            par_correspondance = votant.mode == Votant.Mode.CORRESPONDANCE
            self.fields[f"votant_{votant.pk}"] = forms.ChoiceField(
                label=f"{votant.nom} ({votant.voix} voix){precision}",
                choices=Vote.Sens.choices if par_correspondance else self.EN_SEANCE,
                widget=forms.RadioSelect,
                required=False,
                help_text="Recopiez la ligne « second vote » de son formulaire."
                if par_correspondance and tour == 2
                else "",
            )

    def clean(self):
        donnees = super().clean()
        if donnees.get("amendee") and not donnees.get("texte_vote"):
            self.add_error("texte_vote", "Recopiez le texte modifié : il figurera au procès-verbal.")
        elif donnees.get("texte_vote") and not donnees.get("amendee"):
            self.add_error("amendee", "Cochez cette case, ou effacez le nouveau texte.")
        self.sens = {}
        for votant in self.participants:
            champ = f"votant_{votant.pk}"
            sens = donnees.get(champ)
            if not sens and votant.mode != Votant.Mode.CORRESPONDANCE:
                sens = donnees.get("reste")
            if sens:
                self.sens[votant.pk] = sens
            elif champ not in self.errors:
                self.add_error(champ, "Vote manquant.")
        return donnees


class EnvoiForm(forms.ModelForm):
    """Un envoi déjà noté. Les règles (dates, moyens permis) sont dans `envois`."""

    class Meta:
        model = Envoi
        fields = ["moyen", "envoye_le", "notifie_le", "reference", "preuve"]
        widgets = {
            "envoye_le": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "notifie_le": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, utilisateur, nature, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["moyen"].choices = [(m.value, m.label) for m in MOYENS[nature]]
        actuelle = self.instance.preuve
        if actuelle and not peut(utilisateur, LIRE, "documents", actuelle):
            # Ni titre montré, ni preuve effacée par un compte qui ne la lit pas.
            del self.fields["preuve"]
            return
        preuves = Document.objects.filter(
            filtre_documents(utilisateur), retire_le__isnull=True, remplace_par__isnull=True
        )
        if actuelle:
            preuves = preuves | Document.objects.filter(pk=actuelle.pk)
        self.fields["preuve"].queryset = preuves
        self.fields["preuve"].empty_label = "Aucune pour l'instant"

    def _post_clean(self):
        # Pas de contrôle du modèle ici : `envois` le fait sous verrou, et
        # l'instance affichée ne doit pas changer sur un refus.
        pass


class ChoixDestinataires(forms.ModelMultipleChoiceField):
    def label_from_instance(self, personne):
        destinataire = self.destinataires[personne.pk]
        lots = f" (lots {', '.join(destinataire.lots)})" if destinataire.lots else ""
        raisons = f" : {' ; '.join(destinataire.raisons)}" if destinataire.raisons else ""
        return f"{personne}{lots}{raisons}"


class EnvoisForm(EnvoiForm):
    """Le même envoi, noté pour plusieurs personnes d'un coup."""

    personnes = ChoixDestinataires(
        Personne.objects.none(),
        label="Envoyé à",
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Cochez au moins une personne."},
    )

    class Meta(EnvoiForm.Meta):
        fields = ["moyen", "envoye_le", "notifie_le", "preuve"]

    def __init__(self, *args, destinataires, **kwargs):
        super().__init__(*args, **kwargs)
        restants = {d.personne.pk: d for d in destinataires if d.envoi is None}
        champ = self.fields["personnes"]
        champ.destinataires = restants
        champ.queryset = Personne.objects.filter(pk__in=restants)
        champ.initial = [pk for pk, d in restants.items() if d.requis]
