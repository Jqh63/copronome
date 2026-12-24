"""Import des lots et tantièmes : tout ou rien, sans aucune donnée de personne."""

import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from copro.models import Batiment, CleRepartition, Lot, Personne, Tantieme

pytestmark = pytest.mark.django_db

ENTETE = "numero\tbatiment\ttype\tGénérales|100\tAscenseur A|10\n"
BON = ENTETE + "1\tA\tlogement\t60\t10\n2\tA\tcave\t5\t\n3\tExtérieur\tparking\t35\t0\n"


@pytest.fixture
def importer(monkeypatch):
    def lancer(texte, *options):
        monkeypatch.setattr("sys.stdin", io.StringIO(texte))
        sortie = io.StringIO()
        call_command("importer_lots", *options, stdout=sortie)
        return sortie.getvalue()

    return lancer


def _vide():
    return not (Lot.objects.exists() or Batiment.objects.exists() or CleRepartition.objects.exists())


def test_importe_lots_batiments_et_tantiemes(importer):
    assert "3 lots importés, 2 clés complètes" in importer(BON, "--appliquer")
    assert [b.nom for b in Batiment.objects.all()] == ["A", "Extérieur"]
    assert all(c.est_complete() for c in CleRepartition.objects.all())
    assert Tantieme.objects.count() == 4  # case vide et 0 : hors de la clé
    assert not Personne.objects.exists()


def test_sans_appliquer_n_ecrit_rien(importer):
    assert "3 lots prêts" in importer(BON)
    assert _vide()


@pytest.mark.parametrize(
    ("texte", "motif"),
    [
        ("", "Première ligne attendue"),
        (ENTETE, "Aucun lot"),
        (BON.replace("Ascenseur A|10", "proprietaire"), "« proprietaire » refusée"),
        (BON.replace("\t60\t", "\t59\t"), "99 tantièmes attribués, 100 attendus"),
        (BON.replace("\t60\t", "\t-60\t"), "nombre entier attendu"),
        (BON.replace("cave", "grenier"), "Ligne 3"),
        (BON.replace("\n2\t", "\n1\t"), "Ligne 3"),
        (BON.replace("\t35\t0", "\t35"), "4 colonnes, 5 attendues"),
        (BON.replace("Ascenseur A|10", "Générales|10"), "Clé « Générales »"),
    ],
)
def test_un_tableau_faux_n_ecrit_rien(importer, texte, motif):
    with pytest.raises(CommandError, match=motif):
        importer(texte, "--appliquer")
    assert _vide()


def test_refuse_une_base_qui_a_deja_des_lots(importer):
    importer(BON, "--appliquer")
    with pytest.raises(CommandError, match="déjà des lots"):
        importer(BON, "--appliquer")
    assert Lot.objects.count() == 3
