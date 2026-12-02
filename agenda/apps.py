from django.apps import AppConfig


class AgendaConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "agenda"

    def ready(self):
        from agenda import signaux  # noqa: F401  (branche les récepteurs)
