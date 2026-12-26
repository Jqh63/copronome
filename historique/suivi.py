"""Tables suivies par l'historique, et pose des triggers (base.sql).

Un modèle ajouté à une app métier est suivi d'office. Toute autre table se
nomme dans SANS_HISTORIQUE avec sa raison (tests/test_historique.py)."""

from pathlib import Path

from django.apps import apps

METIER = ("copro", "incidents", "documents", "echeances", "agenda", "eau", "ag")

# Comptes et accès : notés, jamais remis par une annulation (« Membres » le fait,
# avec ses propres contrôles). Colonnes exclues : secrets et simple passage.
COMPTES = {
    "auth_user": ("password", "last_login"),
    "account_emailaddress": (),
    "acces_affectation": (),
    "acces_invitation": ("empreinte_jeton",),
}

SANS_HISTORIQUE = {
    "agenda_jetonagenda": "secret : empreinte du lien iCal personnel",
    "mfa_authenticator": "secret : second facteur",
    "account_emailconfirmation": "secret : clé de confirmation",
    "django_session": "secret : sessions ouvertes",
    "audit_journalaudit": "journal en ajout seul, il est sa propre trace",
    "historique_ligne": "l'historique lui-même",
    "django_admin_log": "journal de l'admin Django",
    "django_content_type": "tenue par Django",
    "auth_permission": "tenue par Django",
    "auth_group": "inutilisée : les droits viennent d'acces_affectation",
    "auth_group_permissions": "inutilisée",
    "auth_user_groups": "inutilisée",
    "auth_user_user_permissions": "inutilisée",
}


def tables_suivies():
    """{table: (colonnes exclues, annulable)}"""
    metier = {
        modele._meta.db_table: ((), True)
        for app in METIER
        for modele in apps.get_app_config(app).get_models(include_auto_created=True)
        if modele._meta.db_table not in SANS_HISTORIQUE
    }
    return metier | {table: (exclues, False) for table, exclues in COMPTES.items()}


def poser(connection):
    """Fonctions et triggers, sous le rôle propriétaire. Idempotent."""
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as curseur:
        presentes = set(connection.introspection.table_names(curseur))
        if "historique_ligne" not in presentes:
            return  # migration partielle
        curseur.execute(Path(__file__).with_name("base.sql").read_text(encoding="utf-8"))
        for table, (exclues, annulable) in sorted(tables_suivies().items()):
            if table in presentes:
                arguments = f"'{{{','.join(exclues)}}}', '{annulable}'"
                curseur.execute(
                    f"CREATE OR REPLACE TRIGGER historique AFTER INSERT OR UPDATE OR DELETE ON {table} "
                    f"FOR EACH ROW EXECUTE FUNCTION historique_noter({arguments})"
                )
