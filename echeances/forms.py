from django import forms
from django.utils import timezone

from echeances.models import BORNES_DATE, Echeance


class EcheanceForm(forms.ModelForm):
    class Meta:
        model = Echeance
        fields = [
            "titre",
            "type",
            "prochaine_le",
            "periodicite_mois",
            "rappel_jours",
            "reference",
            "batiment",
            "partie_commune",
            "notes",
            "au_carnet",
        ]
        widgets = {"prochaine_le": forms.DateInput(attrs={"type": "date"})}
        labels = {
            "periodicite_mois": "Revient tous les … mois",
            "rappel_jours": "Rappel, en jours avant",
            "reference": "Référence",
            "batiment": "Bâtiment",
            "au_carnet": "Inscrire au carnet d'entretien",
        }

    def __init__(self, *args, batiments_visibles=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["au_carnet"].help_text += " Sans effet sur un mandat, une assemblée ou « autre »."
        if batiments_visibles is not None:
            self.fields["batiment"].queryset = self.fields["batiment"].queryset.filter(
                pk__in=batiments_visibles
            )
            self.fields["batiment"].required = True
            self.fields["partie_commune"].queryset = self.fields["partie_commune"].queryset.filter(
                batiment_id__in=batiments_visibles
            )

    def clean(self):
        # La case arrive cochée et le type se choisit ensuite : pour un type qui
        # ne va pas au carnet, elle ne compte pas.
        donnees = super().clean()
        if donnees.get("type") not in Echeance.TYPES_CARNET:
            donnees["au_carnet"] = False
        return donnees


class RealisationForm(forms.Form):
    realisee_le = forms.DateField(
        label="Réalisée le",
        initial=timezone.localdate,
        validators=BORNES_DATE,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    entreprise = forms.CharField(
        label="Entreprise",
        max_length=200,
        required=False,
        help_text="Qui l'a fait. Reprise au carnet d'entretien si l'échéance y est inscrite.",
    )
    note = forms.CharField(
        label="Note",
        widget=forms.Textarea,
        required=False,
        help_text="Facultatif : n° de rapport, remarque… Jamais reprise au carnet d'entretien.",
    )

    def clean_realisee_le(self):
        date = self.cleaned_data["realisee_le"]
        if date > timezone.localdate():
            raise forms.ValidationError("Une réalisation ne peut pas être datée dans le futur.")
        return date
