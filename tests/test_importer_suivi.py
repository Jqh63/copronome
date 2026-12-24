"""Saisie de l'identité et des échéances en ligne de commande : tout ou rien,
sans jamais modifier ce qui est déjà saisi."""

import io
import json

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from audit.models import Action, JournalAudit
from copro.models import Copropriete
from echeances.models import Echeance

pytestmark = pytest.mark.django_db

FICHE = {"nom": "Les Tilleuls", "commune": "Exempleville", "code_insee": "99999"}
ASSURANCE = {
    "titre": "Assurance de l'immeuble",
    "type": "assurance",
    "prochaine_le": "2027-11-22",
    "periodicite_mois": 12,
    "rappel_jours": 120,
}
PONCTUELLE = {"titre": "Mandat du syndic", "type": "mandat", "prochaine_le": "2027-07-31"}


@pytest.fixture
def saisir(monkeypatch):
    def lancer(donnees, *options):
        texte = donnees if isinstance(donnees, str) else json.dumps(donnees)
        monkeypatch.setattr("sys.stdin", io.StringIO(texte))
        sortie = io.StringIO()
        call_command("importer_suivi", *options, stdout=sortie)
        return sortie.getvalue()

    return lancer


def test_enregistre_et_journalise(saisir):
    sortie = saisir({"copropriete": FICHE, "echeances": [ASSURANCE, PONCTUELLE]}, "--appliquer")
    assert "rappel le 25/07/2027" in sortie
    assert Copropriete.courante().nom == "Les Tilleuls"
    assurance = Echeance.objects.get(type="assurance")
    assert (assurance.periodicite_mois, assurance.batiment, assurance.active) == (12, None, True)
    ponctuelle = Echeance.objects.get(type="mandat")
    assert (ponctuelle.periodicite_mois, ponctuelle.rappel_jours) == (None, 30)
    trace = JournalAudit.objects.get(action=Action.COPROPRIETE_MODIFIEE)
    assert trace.acteur_nom == "administration du serveur"


def test_sans_appliquer_n_ecrit_rien(saisir):
    assert "rien d'enregistré" in saisir({"copropriete": FICHE, "echeances": [ASSURANCE]})
    assert not Copropriete.objects.exists() and not Echeance.objects.exists()
    assert not JournalAudit.objects.exists()


def test_identite_identique_acceptee_differente_refusee(saisir):
    saisir({"copropriete": FICHE}, "--appliquer")
    assert "identique" in saisir({"copropriete": FICHE, "echeances": [ASSURANCE]}, "--appliquer")
    with pytest.raises(CommandError, match="déjà saisie"):
        saisir({"copropriete": FICHE | {"nom": "Autre"}, "echeances": [PONCTUELLE]}, "--appliquer")
    assert Copropriete.courante().nom == "Les Tilleuls"
    assert Echeance.objects.count() == 1


def test_relance_ne_cree_pas_de_double(saisir):
    saisir({"echeances": [ASSURANCE]}, "--appliquer")
    with pytest.raises(CommandError, match="existe déjà"):
        saisir({"echeances": [PONCTUELLE, ASSURANCE]}, "--appliquer")
    assert Echeance.objects.count() == 1  # tout ou rien


@pytest.mark.parametrize(
    ("donnees", "motif"),
    [
        ("pas du json", "JSON attendu"),
        ("[]", "rien d'autre"),
        ({"personnes": []}, "rien d'autre"),
        ({"echeances": {}}, "liste attendue"),
        ({"echeances": [ASSURANCE | {"batiment": "A"}]}, "champs refusés"),
        ({"echeances": [ASSURANCE | {"type": "inconnu"}]}, "type"),
        ({"echeances": [ASSURANCE | {"prochaine_le": "2027-13-01"}]}, "prochaine_le"),
        ({"echeances": [ASSURANCE | {"rappel_jours": "120"}]}, "nombre entier"),
        ({"echeances": [ASSURANCE | {"rappel_jours": True}]}, "nombre entier"),
        ({"echeances": [ASSURANCE | {"titre": "a\x1b[2J"}]}, "texte imprimable"),
        ({"echeances": [ASSURANCE, ASSURANCE]}, "existe déjà"),
        ({"copropriete": FICHE | {"code_insee": "123"}}, "code_insee"),
    ],
)
def test_refus_sans_rien_ecrire(saisir, donnees, motif):
    with pytest.raises(CommandError, match=motif):
        saisir(donnees, "--appliquer")
    assert not Copropriete.objects.exists() and not Echeance.objects.exists()
