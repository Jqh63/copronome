"""Changer qui voit un document : droits, versions précédentes, journal."""

import pytest
from django.core.management import call_command
from django.urls import reverse

from acces.models import Role
from audit.models import Action, JournalAudit
from copro.models import Batiment
from documents import views
from documents.models import Document
from tests.test_acces import _compte
from tests.test_documents import PDF, _deposer
from tests.test_documents_retrait import _remplacer, _retirer

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def membre(client):
    call_command("charger_demo")
    compte = _compte("cs@example.org", Role.MEMBRE_CS)
    client.force_login(compte)
    return compte


def _changer(client, document, visibilite):
    return client.post(reverse("documents:visibilite", args=[document.pk]), {"visibilite": visibilite})


def _lit(client, document):
    return client.get(reverse("documents:telecharger", args=[document.pk])).status_code


def test_ouvrir_puis_refermer_versions_comprises(client, membre):
    _deposer(client, PDF)
    ancien = Document.objects.get()
    _remplacer(client, ancien)
    courant = Document.objects.get(remplace=ancien)
    syndic = _compte("syndic@example.org", Role.SYNDIC_NON_PRO)
    for visibilite, code in (("comptes", 200), ("cs", 404)):
        client.force_login(membre)
        assert _changer(client, courant, visibilite).status_code == 302
        client.force_login(syndic)
        assert (_lit(client, courant), _lit(client, ancien)) == (code, code)
    entrees = JournalAudit.objects.filter(action=Action.DOCUMENT_VISIBILITE).order_by("pk")
    assert [(e.detail["avant"], e.detail["apres"]) for e in entrees] == [("cs", "comptes")] * 2 + [
        ("comptes", "cs")
    ] * 2


def test_sans_changement_rien_au_journal(client, membre):
    _deposer(client, PDF)
    assert _changer(client, Document.objects.get(), "cs").status_code == 302
    assert not JournalAudit.objects.filter(action=Action.DOCUMENT_VISIBILITE).exists()


def test_le_syndic_non_pro_ne_referme_pas_sur_le_cs(client, membre):
    """Il ne lit pas ce niveau : il perdrait le document, et n'en voit pas l'existence."""
    _deposer(client, PDF, visibilite="comptes")
    _deposer(client, PDF, titre="Réservé")
    ouvert, reserve = Document.objects.order_by("pk")
    client.force_login(_compte("syndic@example.org", Role.SYNDIC_NON_PRO))
    assert _changer(client, ouvert, "cs").status_code == 400
    assert _changer(client, reserve, "tous").status_code == 404
    reserve.refresh_from_db()
    assert reserve.visibilite == "cs"


@pytest.mark.parametrize("role", [Role.ADMIN, Role.CONTROLEUR])
def test_un_lecteur_ne_change_rien(client, membre, role):
    _deposer(client, PDF, visibilite="comptes")
    document = Document.objects.get()
    client.force_login(_compte(f"{role}@example.org", role))
    assert _changer(client, document, "tous").status_code == 403


def test_cumul_de_roles_ne_perd_pas_la_main(client, membre):
    """Membre du CS du bâtiment A et syndic non professionnel : un document du
    bâtiment B refermé sur le CS lui échapperait."""
    a, b = Batiment.objects.get(nom="Bâtiment A"), Batiment.objects.get(nom="Bâtiment B")
    _deposer(client, PDF, visibilite="comptes", batiment=b.pk)
    compte = _compte("cumul@example.org", Role.SYNDIC_NON_PRO)
    compte.affectations.create(role=Role.MEMBRE_CS, batiment=a)
    client.force_login(compte)
    assert _changer(client, Document.objects.get(), "cs").status_code == 403
    assert Document.objects.get().visibilite == "comptes"


def test_ancienne_version_et_document_retire_ne_se_changent_pas(client, membre):
    _deposer(client, PDF)
    ancien = Document.objects.get()
    _remplacer(client, ancien)
    assert _changer(client, ancien, "tous").status_code == 410


@pytest.mark.parametrize("geste", ["visibilite", "remplacer", "retirer"])
def test_restriction_du_cs_pendant_un_geste_du_syndic_gagne(client, membre, monkeypatch, geste):
    """Le CS referme le document entre le premier contrôle du syndic et le
    verrou : le droit se revérifie sur l'état verrouillé."""
    _deposer(client, PDF, visibilite="comptes")
    document = Document.objects.get()
    client.force_login(_compte("syndic@example.org", Role.SYNDIC_NON_PRO))
    controler = views._courant_a_modifier

    def controler_puis_refermer(request, pk):
        lu = controler(request, pk)
        Document.objects.filter(pk=pk).update(visibilite="cs")
        return lu

    monkeypatch.setattr(views, "_courant_a_modifier", controler_puis_refermer)
    gestes = {
        "visibilite": lambda: _changer(client, document, "tous"),
        "remplacer": lambda: _remplacer(client, document),
        "retirer": lambda: _retirer(client, document),
    }
    assert gestes[geste]().status_code == 403
    document = Document.objects.get()  # ni nouvelle version
    assert document.visibilite == "cs" and document.retire_le is None
