"""Longues listes : sections repliables par bâtiment (lots, propriétaires) et par famille (documents)."""

import pytest
from django.core.management import call_command
from django.urls import reverse

from acces.models import Role
from copro.models import Batiment, Lot
from documents.familles import FAMILLES, SEUIL
from documents.models import Categorie, Visibilite
from tests.test_acces import _compte
from tests.test_documents import _document

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def demo(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    call_command("charger_demo", verbosity=0)


def _page(client, vue, **kwargs):
    return client.get(reverse(vue), kwargs).content.decode()


@pytest.mark.parametrize("vue", ["lots", "proprietaires:liste"])
def test_un_volet_ferme_par_batiment_et_tous_les_lots(client, vue):
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    page = _page(client, vue)
    assert (
        page.count('<details class="section">')
        == Batiment.objects.filter(lots__isnull=False).distinct().count()
        > 1
    )
    for lot in Lot.objects.all():
        assert page.count(f"<td>{lot.numero}<br>") == 1, lot


def test_logements_avant_parkings_et_caves(client):
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    page = _page(client, "lots")
    a = Batiment.objects.get(nom="Bâtiment A")
    logement = a.lots.filter(type=Lot.Type.LOGEMENT).last()
    cave = a.lots.filter(type=Lot.Type.CAVE).first()
    assert page.index(f"<td>{logement.numero}<br>") < page.index(f"<td>{cave.numero}<br>")


def test_un_seul_batiment_visible_reste_ouvert(client):
    a = Batiment.objects.get(nom="Bâtiment A")
    client.force_login(_compte("a@example.org", Role.MEMBRE_CS, batiment=a))
    page = _page(client, "lots")
    assert page.count('<details class="section" open>') == 1 and "Bâtiment B" not in page


def test_lecteur_sans_bouton_changer(client):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    assert 'class="geste"' not in _page(client, "proprietaires:liste")


def test_chaque_categorie_dans_une_seule_famille():
    rangees = [c for _, categories in FAMILLES for c in categories]
    assert sorted(rangees) == sorted(Categorie)


def test_documents_ranges_par_famille_au_dela_du_seuil(client):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    for _ in range(SEUIL):
        _document(Visibilite.CS)
    assert 'class="section"' not in _page(client, "documents:liste")
    _document(Visibilite.CS)
    page = _page(client, "documents:liste")
    assert "Derniers déposés" in page and page.count('<details class="section">') == 1
    assert f"{SEUIL + 1} documents" in page
    assert page.index("Tous les documents") < page.index("Derniers déposés") < page.index('id="categorie"')
    # Une catégorie choisie donne la liste simple.
    assert 'class="section"' not in _page(client, "documents:liste", categorie=Categorie.AUTRE)


def test_familles_sans_reveler_un_document_cache(client):
    for _ in range(SEUIL + 1):
        _document(Visibilite.CS)
    client.force_login(_compte("ctrl@example.org", Role.CONTROLEUR))
    page = _page(client, "documents:liste")
    assert 'class="section"' not in page and "<optgroup" not in page
