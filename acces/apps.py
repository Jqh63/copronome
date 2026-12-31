from django.apps import AppConfig


class AccesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "acces"
    verbose_name = "Accès"

    def ready(self):
        # Libellé laissé en anglais par allauth (« Recipient »), sans traduction possible.
        from allauth.account.forms import RequestReauthenticationCodeForm

        RequestReauthenticationCodeForm.base_fields["recipient"].label = "Envoyer le code à"
