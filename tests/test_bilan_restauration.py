"""Bilan de l'essai de restauration : une perte se voit, un retrait n'en est pas une."""

import contextlib
import io
import runpy
from pathlib import Path

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone

from documents.models import Document

pytestmark = pytest.mark.django_db
SCRIPT = Path(__file__).parent.parent / "exploitation" / "bilan_restauration.py"


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


def _document(n, **champs):
    document = Document(
        titre=f"Document {n}", taille=3, type_mime="application/pdf", empreinte=str(n) * 64, **champs
    )
    document.fichier.save("a.pdf", ContentFile(b"pdf"), save=False)
    document.save()
    return document


def _effacer(document):
    document.fichier.storage.delete(document.fichier.name)


def _bilan():
    sortie = io.StringIO()
    with contextlib.redirect_stdout(sortie):
        runpy.run_path(str(SCRIPT))
    return sortie.getvalue().splitlines()[-1]


def test_document_retire_sans_fichier_n_est_pas_une_perte():
    _document(1)
    _effacer(_document(2, retire_le=timezone.now()))
    assert _bilan() == "FICHIERS presents=1 manquants=0 retires=1"


def test_fichier_perdu_ou_vide_d_un_document_en_cours_est_une_perte():
    _document(1)
    _effacer(_document(2))
    vide = _document(3)
    Path(vide.fichier.path).write_bytes(b"")
    assert _bilan() == "FICHIERS presents=1 manquants=2 retires=0"
