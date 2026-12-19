from django import forms

from incidents.models import Evenement, Incident, Statut


class IncidentForm(forms.ModelForm):
    class Meta:
        model = Incident
        fields = ["titre", "description", "priorite", "batiment", "partie_commune", "lot", "prestataire"]
        labels = {"priorite": "Priorité", "batiment": "Bâtiment"}
        help_texts = {
            "titre": "En quelques mots, par exemple : « Fuite sous l'évier du local vélos ».",
            "description": "Où exactement, depuis quand, ce que vous avez constaté.",
            "priorite": "« Urgente » : danger, ou dégât qui s'aggrave (fuite, personne bloquée…).",
            "partie_commune": "Hall, cave, parking… si le problème est dans une partie commune.",
            "lot": "Si le problème touche un appartement ou une cave en particulier.",
            "prestataire": "L'entreprise concernée, si vous la connaissez (facultatif).",
        }

    def __init__(self, *args, batiments_visibles=None, **kwargs):
        super().__init__(*args, **kwargs)
        if batiments_visibles is not None:
            # Un membre limité à un bâtiment ne crée que dans son périmètre.
            self.fields["batiment"].queryset = self.fields["batiment"].queryset.filter(
                pk__in=batiments_visibles
            )
            self.fields["batiment"].required = True
            self.fields["lot"].queryset = self.fields["lot"].queryset.filter(
                batiment_id__in=batiments_visibles
            )
            self.fields["partie_commune"].queryset = self.fields["partie_commune"].queryset.filter(
                batiment_id__in=batiments_visibles
            )


class EvenementForm(forms.Form):
    type = forms.ChoiceField(
        label="Que voulez-vous ajouter ?",
        choices=[c for c in Evenement.Type.choices if c[0] != Evenement.Type.CREATION],
    )
    texte = forms.CharField(
        label="Texte",
        widget=forms.Textarea,
        required=False,
        help_text="Obligatoire, sauf pour un changement de statut.",
    )
    nouveau_statut = forms.ChoiceField(
        label="Nouveau statut",
        choices=[("", "—"), *Statut.choices],
        required=False,
        help_text="Seulement pour « Changement de statut ».",
    )

    def clean(self):
        donnees = super().clean()
        if donnees.get("type") == Evenement.Type.STATUT and not donnees.get("nouveau_statut"):
            self.add_error("nouveau_statut", "Indiquer le nouveau statut.")
        if donnees.get("type") != Evenement.Type.STATUT and not donnees.get("texte"):
            self.add_error("texte", "Texte obligatoire.")
        return donnees
