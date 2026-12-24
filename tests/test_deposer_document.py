"""Dépôt d'un document en ligne de commande : mêmes contrôles que le formulaire,
visible du conseil syndical seul, rejouable sans double."""

import io
import json
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from audit.models import Action, JournalAudit
from copro.models import Batiment
from documents.models import Document, Visibilite
from tests.test_documents import PDF

pytestmark = pytest.mark.django_db

FICHE = {"titre": "Fiche synthétique", "categorie": "fiche_synthetique", "fichier": "fiche.pdf"}


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def deposer(monkeypatch):
    def lancer(fiche, contenu, *options):
        ligne = fiche if isinstance(fiche, bytes) else json.dumps(fiche).encode() + b"\n"
        monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(ligne + contenu)))
        sortie = io.StringIO()
        call_command("deposer_document", *options, stdout=sortie)
        return sortie.getvalue()

    return lancer


def _rien_ecrit(dossier):
    return not Document.objects.exists() and not [f for f in dossier.rglob("*") if f.is_file()]


def test_depose_pour_le_cs_et_journalise(deposer):
    Batiment.objects.create(nom="Bâtiment A")
    fiche = FICHE | {"date_document": "2026-06-01", "valide_jusquau": "2027-06-01", "batiment": "Bâtiment A"}
    assert "déposé" in deposer(fiche, PDF, "--appliquer")
    document = Document.objects.get()
    assert document.visibilite == Visibilite.CS
    assert (document.titre, document.nom_origine) == ("Fiche synthétique", "fiche.pdf")
    assert (str(document.date_document), str(document.valide_jusquau)) == ("2026-06-01", "2027-06-01")
    assert document.batiment.nom == "Bâtiment A"
    assert document.depose_par is None
    assert document.fichier.read() == PDF  # octets intacts, sauts de ligne compris
    entree = JournalAudit.objects.get(action=Action.DOCUMENT_DEPOSE)
    assert entree.acteur_nom == "administration du serveur"
    assert entree.detail["empreinte"] == document.empreinte


def test_sans_appliquer_n_ecrit_rien(deposer, tmp_path):
    assert "prêt" in deposer(FICHE, PDF)
    assert _rien_ecrit(tmp_path)
    assert not JournalAudit.objects.exists()


@pytest.mark.parametrize("retire", [False, True])
def test_un_fichier_deja_depose_est_refuse(deposer, retire):
    deposer(FICHE, PDF, "--appliquer")
    if retire:
        Document.objects.update(retire_le="2026-12-24T10:00:00Z")
    with pytest.raises(CommandError, match="déjà été déposé"):
        deposer(FICHE | {"titre": "Autre titre"}, PDF, "--appliquer")
    assert Document.objects.count() == 1


@pytest.mark.parametrize(
    ("fiche", "contenu", "motif"),
    [
        (b"", b"", "fiche JSON"),
        (b"", PDF, "fiche JSON"),
        (b"[1]\n", PDF, "fiche JSON"),
        (b'"' + b"x" * 5000 + b'"\n', PDF, "4096 octets"),
        (FICHE, b"", "Fichier vide"),
        (FICHE, b"<html></html>", "non accepté"),
        (FICHE | {"visibilite": "tous"}, PDF, "refusés : 'visibilite'"),
        ({"titre": "Sans fichier"}, PDF, "manquants : categorie, fichier"),
        (FICHE | {"titre": "Rouge \x1b[31m"}, PDF, "texte imprimable"),
        (FICHE | {"titre": 3}, PDF, "texte imprimable"),
        (FICHE | {"categorie": "inconnue"}, PDF, "categorie"),
        (FICHE | {"date_document": "hier"}, PDF, "date_document"),
        (FICHE | {"batiment": "Bâtiment Z"}, PDF, "inconnu"),
    ],
)
def test_un_depot_faux_n_ecrit_rien(deposer, tmp_path, fiche, contenu, motif):
    with pytest.raises(CommandError, match=motif):
        deposer(fiche, contenu, "--appliquer")
    assert _rien_ecrit(tmp_path)


def test_taille_et_quota_du_formulaire(deposer, settings, tmp_path):
    settings.DOCUMENT_TAILLE_MAX = len(PDF) - 1
    with pytest.raises(CommandError, match="trop gros"):
        deposer(FICHE, PDF, "--appliquer")
    settings.DOCUMENT_TAILLE_MAX = len(PDF)
    settings.DOCUMENTS_QUOTA = len(PDF) - 1
    with pytest.raises(CommandError, match="stockage plein"):
        deposer(FICHE, PDF, "--appliquer")
    assert _rien_ecrit(tmp_path)
