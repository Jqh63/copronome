from allauth.account.forms import LoginForm
from django import forms
from django.contrib.auth.password_validation import validate_password

from acces.models import Role
from copro.models import Batiment, Detention, Personne


class ConnexionForm(LoginForm):
    remember = forms.BooleanField(
        label="Rester connecté 30 jours sur cet appareil", label_suffix="", required=False, initial=True
    )


class InvitationForm(forms.Form):
    email = forms.EmailField(label="Adresse mail", max_length=150)  # = nom de compte de Django
    role = forms.ChoiceField(label="Rôle")
    batiment = forms.ModelChoiceField(
        label="Bâtiment",
        queryset=Batiment.objects.all(),
        required=False,
        empty_label="Toute la copropriété",
    )

    personne = forms.ModelChoiceField(
        label="Fiche du copropriétaire",
        queryset=Personne.objects.none(),
        required=False,
        empty_label="—",
        help_text="Seulement pour inviter un copropriétaire. Son accès se ferme quand il n'a plus de lot.",
    )

    def __init__(self, *args, roles, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["personne"].queryset = Personne.objects.filter(
            pk__in=Detention.objects.actives().values("personne")
        )
        self.fields["role"].choices = [(r.value, r.label) for r in roles]

    def clean(self):
        donnees = super().clean()
        est_coproprietaire = donnees.get("role") == Role.COPROPRIETAIRE
        if est_coproprietaire and not donnees.get("personne") and "personne" not in self.errors:
            self.add_error("personne", "Choisissez la fiche de ce copropriétaire.")
        if donnees.get("personne") and not est_coproprietaire:
            self.add_error("personne", "La fiche ne sert que pour le rôle « Copropriétaire ».")
        return donnees


class AcceptationInvitationForm(forms.Form):
    mot_de_passe = forms.CharField(label="Mot de passe", widget=forms.PasswordInput, strip=False)
    confirmation = forms.CharField(label="Confirmation", widget=forms.PasswordInput, strip=False)

    def __init__(self, *args, email, **kwargs):
        self.email = email
        super().__init__(*args, **kwargs)

    def clean(self):
        donnees = super().clean()
        mdp, confirmation = donnees.get("mot_de_passe"), donnees.get("confirmation")
        if mdp and confirmation and mdp != confirmation:
            raise forms.ValidationError("Les deux mots de passe diffèrent.")
        if mdp:
            from django.contrib.auth import get_user_model

            validate_password(mdp, user=get_user_model()(username=self.email, email=self.email))
        return donnees
