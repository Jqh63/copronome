from django import forms

from copro.models import UNE_LIGNE
from documents.forms import valider_fichier
from documents.metadonnees import sans_metadonnees
from incidents.models import TYPES_AUTOMATIQUES, TYPES_PHOTO, Evenement, Incident, Statut


class IncidentForm(forms.ModelForm):
    """Signalement en deux temps (panel du 2026-12-19) : quoi, où, urgent ? en
    tête ; bâtiment, lot, entreprise et détails sous « Plus de précisions ».
    La description est facultative : vide, elle reprend le titre."""

    PRIORITES = [
        (
            Incident.Priorite.URGENTE,
            "Urgent : danger, ou dégât qui s'aggrave (fuite en cours, personne bloquée…)",
        ),
        (Incident.Priorite.HAUTE, "Gênant : à traiter vite (ascenseur en panne, porte qui ne ferme plus…)"),
        (Incident.Priorite.NORMALE, "Normal : à traiter sans urgence"),
        (Incident.Priorite.BASSE, "Peut attendre"),
    ]

    photo = forms.FileField(
        label="Photo",
        required=False,
        help_text=(
            "Facultatif. Une photo aide à comprendre ; sa date et son lieu de prise de vue sont retirés."
        ),
        widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png"}),
    )

    class Meta:
        model = Incident
        fields = ["titre", "partie_commune", "priorite", "description", "batiment", "lot", "prestataire"]
        labels = {
            "titre": "Qu'est-ce qui se passe ?",
            "partie_commune": "Où ?",
            "priorite": "Est-ce urgent ?",
            "description": "Détails",
            "batiment": "Bâtiment",
            "lot": "Appartement, cave ou parking concerné",
            "prestataire": "Entreprise concernée",
        }
        help_texts = {
            "titre": "En quelques mots, par exemple : « Fuite dans l'escalier du bâtiment B ».",
            "partie_commune": "Hall, escalier, cave, parking… Laissez « Je ne sais pas » si vous hésitez.",
            "description": "Depuis quand, ce que vous avez vu (facultatif).",
            "lot": "Seulement si le problème touche un logement ou une cave en particulier.",
            "prestataire": "Si vous la connaissez.",
        }
        widgets = {"priorite": forms.RadioSelect, "description": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, batiments_visibles=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["priorite"].choices = self.PRIORITES
        self.fields["description"].required = False
        self.fields["partie_commune"].empty_label = "Je ne sais pas, ou ailleurs"
        self.fields["batiment"].empty_label = "Toute la copropriété, ou je ne sais pas"
        self.fields["lot"].empty_label = "Aucun en particulier"
        if batiments_visibles is not None:
            # Un membre limité à un bâtiment ne crée que dans son périmètre.
            self.fields["batiment"].queryset = self.fields["batiment"].queryset.filter(
                pk__in=batiments_visibles
            )
            self.fields["batiment"].required = True
            if len(batiments_visibles) == 1:
                self.fields["batiment"].initial = next(iter(batiments_visibles))
            self.fields["lot"].queryset = self.fields["lot"].queryset.filter(
                batiment_id__in=batiments_visibles
            )
            self.fields["partie_commune"].queryset = self.fields["partie_commune"].queryset.filter(
                batiment_id__in=batiments_visibles
            )

    @property
    def batiment_en_tete(self):
        """Bâtiment obligatoire (membre limité) : affiché en tête, jamais dans
        un bloc replié où la validation du navigateur ne le montrerait pas."""
        return self.fields["batiment"].required

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if not photo:
            return None
        self.photo_type = valider_fichier(photo)
        if self.photo_type not in TYPES_PHOTO:
            raise forms.ValidationError("Seules les photos JPEG ou PNG sont acceptées.")
        return sans_metadonnees(photo, self.photo_type)

    def save(self, commit=True):
        incident = super().save(commit=False)
        photo = self.cleaned_data.get("photo")
        if photo:
            incident.photo_type = self.photo_type
            incident.photo_taille = photo.size
            incident.photo = photo  # renommée par upload_to (nom aléatoire)
        if commit:
            incident.save()
        return incident

    def clean(self):
        donnees = super().clean()
        if not donnees.get("description") and donnees.get("titre"):
            donnees["description"] = donnees["titre"]
        return donnees


class SignalementForm(IncidentForm):
    """Le même formulaire pour un copropriétaire, sans l'entreprise ni la liste
    de tous les lots, qui relèvent du suivi par le conseil."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        del self.fields["lot"], self.fields["prestataire"]


class EvenementForm(forms.Form):
    type = forms.ChoiceField(
        label="Que voulez-vous ajouter ?",
        choices=[c for c in Evenement.Type.choices if c[0] not in TYPES_AUTOMATIQUES],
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
        help_text="Facultatif. Problème réglé ? Choisissez « Résolu » et dites en un mot, "
        "dans « Texte », ce qui a été fait.",
    )

    def clean(self):
        donnees = super().clean()
        if donnees.get("type") == Evenement.Type.STATUT and not donnees.get("nouveau_statut"):
            self.add_error("nouveau_statut", "Indiquer le nouveau statut.")
        if donnees.get("type") != Evenement.Type.STATUT and not donnees.get("texte"):
            self.add_error("texte", "Texte obligatoire.")
        return donnees


class PublicationForm(forms.Form):
    titre_public = forms.CharField(
        label="Titre montré aux copropriétaires",
        max_length=Incident._meta.get_field("titre_public").max_length,
        validators=[UNE_LIGNE],
        help_text="Le problème et l'endroit, par exemple « Panne d'éclairage dans le hall ». "
        "Aucun nom, aucun numéro d'appartement.",
    )
