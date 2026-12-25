from django import forms

from copro.import_proprietaires import lire_part
from copro.models import Detention, Lot, Personne
from copro.proprietaires import Titre

TITULAIRES_MAX = 6


class PersonneForm(forms.ModelForm):
    class Meta:
        model = Personne
        fields = ["type", "nom", "prenom", "email", "telephone", "adresse_postale"]
        labels = {
            "prenom": "Prénom",
            "email": "Adresse mail",
            "telephone": "Téléphone",
            "adresse_postale": "Adresse postale",
        }
        widgets = {"adresse_postale": forms.Textarea(attrs={"rows": 3})}


class _ChoixPersonne(forms.ModelChoiceField):
    def label_from_instance(self, personne):
        # Deux homonymes se distinguent par leur adresse mail.
        return f"{personne} ({personne.email})" if personne.email else str(personne)


class TitulaireForm(forms.Form):
    personne = _ChoixPersonne(
        label="Personne", queryset=Personne.objects.none(), required=False, empty_label="— Personne —"
    )
    nature = forms.ChoiceField(
        label="Droit",
        choices=Detention.Nature.choices,
        initial=Detention.Nature.PLEINE_PROPRIETE,
        required=False,
    )
    part = forms.CharField(
        label="Part", max_length=15, required=False, help_text="Vide = le lot entier ; à deux : 1/2 chacun"
    )

    def __init__(self, *args, personnes, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["personne"].queryset = personnes

    def clean_part(self):
        return lire_part(self.cleaned_data["part"].strip())

    def titre(self):
        """Droit saisi, ou None pour un bloc laissé vide."""
        donnees = self.cleaned_data
        if not donnees.get("personne"):
            return None
        nature = donnees["nature"] or Detention.Nature.PLEINE_PROPRIETE
        return Titre(donnees["personne"], nature, donnees["part"])

    def clean(self):
        donnees = super().clean()
        if self.has_changed() and not donnees.get("personne") and "personne" not in self.errors:
            self.add_error("personne", "Choisissez la personne, ou videz ce bloc.")
        return donnees


TitulaireFormSet = forms.formset_factory(
    TitulaireForm, extra=TITULAIRES_MAX, max_num=TITULAIRES_MAX, absolute_max=TITULAIRES_MAX
)


class ChangementForm(forms.Form):
    lots = forms.ModelMultipleChoiceField(
        label="Lots concernés", queryset=Lot.objects.none(), widget=forms.CheckboxSelectMultiple
    )
    date = forms.DateField(
        label="Propriétaires depuis le",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="Date de l'acte (vente, donation, succession)",
    )

    def __init__(self, *args, lots, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lots"].queryset = lots


class ImportForm(forms.Form):
    tableau = forms.CharField(label="Tableau collé", max_length=300_000, strip=False, widget=forms.Textarea)


class AnnulationForm(forms.Form):
    date = forms.DateField(widget=forms.HiddenInput)
