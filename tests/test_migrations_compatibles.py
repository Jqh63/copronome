"""La version précédente du code doit tourner sur la base migrée (CLAUDE.md).

Django ne garde pas `default` en base : un champ ajouté non nul sans
`db_default` fait échouer les insertions de l'ancien code.
"""

import pytest
from django.apps import apps
from django.db import migrations, models
from django.db.migrations.loader import MigrationLoader

# Écarts d'avant la règle, déjà livrés. Ne pas allonger sans dire pourquoi.
ECARTS_LIVRES = {
    ("documents", "0002_versions_retrait", "AddField document.motif_retrait non nul sans db_default"),
    ("incidents", "0003_photo", "AddField incident.photo non nul sans db_default"),
    ("incidents", "0003_photo", "AddField incident.photo_taille non nul sans db_default"),
    ("incidents", "0003_photo", "AddField incident.photo_type non nul sans db_default"),
    # ag 0002 à 0004 : livrées avec 0001, module encore éteint ; aucun ancien code n'y écrivait.
    ("ag", "0002_seance", "AddField resolution.amendee non nul sans db_default"),
    ("ag", "0003_convocation", "AddField assembleegenerale.consultation_pieces non nul sans db_default"),
    ("ag", "0003_convocation", "AddField assembleegenerale.organisateur non nul sans db_default"),
    ("ag", "0003_convocation", "AddField assembleegenerale.organisateur_adresse non nul sans db_default"),
    ("ag", "0003_convocation", "AddField assembleegenerale.organisateur_email non nul sans db_default"),
    ("ag", "0004_proces_verbal", "AddField assembleegenerale.incidents_techniques non nul sans db_default"),
    ("ag", "0004_proces_verbal", "AddField assembleegenerale.president_seance non nul sans db_default"),
    ("ag", "0004_proces_verbal", "AddField assembleegenerale.scrutateurs non nul sans db_default"),
    ("ag", "0004_proces_verbal", "AddField assembleegenerale.secretaire non nul sans db_default"),
    ("ag", "0004_proces_verbal", "AddField resolution.reserves non nul sans db_default"),
    ("ag", "0004_proces_verbal", "AddField resolution.retrait_motif non nul sans db_default"),
    ("ag", "0004_proces_verbal", "AddField resolution.texte_vote non nul sans db_default"),
}

RETRAITS = (migrations.RemoveField, migrations.DeleteModel, migrations.RenameField, migrations.RenameModel)


def ecart(operation):
    """Pourquoi l'ancien code casserait, ou None."""
    if isinstance(operation, RETRAITS):
        return f"{type(operation).__name__} {getattr(operation, 'model_name', '')}".strip()
    if isinstance(operation, migrations.AddField):
        champ = operation.field
        if not (champ.null or champ.many_to_many or champ.has_db_default()):
            return f"AddField {operation.model_name}.{operation.name} non nul sans db_default"
    return None


def test_les_migrations_gardent_l_ancien_code_en_marche():
    racine = apps.get_app_config("copro").path.rsplit("/", 1)[0]
    maison = {a.label for a in apps.get_app_configs() if a.path.rsplit("/", 1)[0] == racine}
    assert {"copro", "documents", "ag"} <= maison
    trouves = {
        (app, nom, raison)
        for (app, nom), migration in MigrationLoader(None).disk_migrations.items()
        if app in maison
        for raison in map(ecart, migration.operations)
        if raison
    }
    assert trouves == ECARTS_LIVRES


@pytest.mark.parametrize(
    ("operation", "refusee"),
    [
        (migrations.AddField("lot", "x", models.BooleanField(default=False)), True),
        (migrations.RemoveField("lot", "x"), True),
        (migrations.RenameField("lot", "x", "y"), True),
        (migrations.DeleteModel("Lot"), True),
        (migrations.AddField("lot", "x", models.BooleanField(default=False, db_default=False)), False),
        (migrations.AddField("lot", "x", models.IntegerField(null=True)), False),
    ],
)
def test_le_controle_distingue_les_cas(operation, refusee):
    assert bool(ecart(operation)) is refusee
