from django import forms

from ag.models import AssembleeGenerale, Majorite, Resolution


class AssembleeForm(forms.ModelForm):
    class Meta:
        model = AssembleeGenerale
        fields = ["titre", "date", "heure", "lieu", "notes"]
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "heure": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }


class ResolutionForm(forms.ModelForm):
    class Meta:
        model = Resolution
        fields = ["titre", "texte", "majorite", "fondement", "expose", "pieces", "si_rejet_de"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Seules les résolutions votées plus haut dans la même assemblée.
        candidates = self.instance.assemblee.resolutions.exclude(majorite=Majorite.SANS_VOTE)
        if self.instance.pk:
            candidates = candidates.filter(rang__lt=self.instance.rang)
        self.fields["si_rejet_de"].queryset = candidates
        self.fields["si_rejet_de"].empty_label = "Toujours soumise au vote"
