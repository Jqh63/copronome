"""Écrans des documents : liste en fiches, dépôt dans l'ordre des gestes."""

import re

import pytest
from django.core.management import call_command
from django.urls import reverse

from acces.models import Role
from copro.models import Batiment
from documents.models import Categorie, Visibilite
from tests.test_acces import _compte
from tests.test_documents import PDF, _deposer, _document

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def demo(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    call_command("charger_demo", verbosity=0)


@pytest.fixture
def membre(client):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))


def _page(client, vue, **kwargs):
    return client.get(reverse(vue), kwargs).content.decode()


def _noms_dans_l_ordre(page):
    noms = re.findall(r'<(?:input|select|textarea)[^>]* name="(\w+)"', page.partition("<main")[2])
    return list(dict.fromkeys(n for n in noms if n != "csrfmiddlewaretoken"))


def test_le_filtre_ne_propose_que_les_categories_presentes(client, membre):
    _document("cs")
    page = _page(client, "documents:liste")
    assert f'value="{Categorie.AUTRE}"' in page and f'value="{Categorie.PV_AG}"' not in page
    # Catégorie choisie par l'URL, sans document : elle reste affichée, avec son message.
    page = _page(client, "documents:liste", categorie=Categorie.PV_AG)
    assert f'value="{Categorie.PV_AG}" selected' in page
    assert "Aucun document dans cette catégorie." in page


def test_le_filtre_ne_revele_pas_un_document_cache(client):
    _document(Visibilite.CS)
    client.force_login(_compte("ctrl@example.org", Role.CONTROLEUR))
    page = _page(client, "documents:liste")
    assert f'value="{Categorie.AUTRE}"' not in page
    assert "Aucun document pour l'instant." in page


def test_depot_le_fichier_d_abord_le_facultatif_replie(client, membre):
    page = _page(client, "documents:deposer")
    essentiel, _, replie = page.partition('<details class="plus"')
    assert _noms_dans_l_ordre(page)[:5] == ["fichier", "titre", "categorie", "visibilite", "date_document"]
    assert 'name="batiment"' in replie and 'name="valide_jusquau"' in replie
    assert 'name="batiment"' not in essentiel


def test_batiment_obligatoire_jamais_replie(client):
    batiment = Batiment.objects.get(nom="Bâtiment A")
    client.force_login(_compte("cs-a@example.org", Role.MEMBRE_CS, batiment=batiment))
    essentiel = _page(client, "documents:deposer").partition('<details class="plus"')[0]
    assert 'name="batiment"' in essentiel


def test_depot_refuse_dit_de_rechoisir_le_fichier(client, membre):
    reponse = _deposer(client, PDF, titre="")
    assert reponse.status_code == 400
    assert "Rien n'a été déposé" in reponse.content.decode()


def test_erreur_dans_le_bloc_replie_l_ouvre(client, membre):
    page = _deposer(client, PDF, valide_jusquau="pas une date").content.decode()
    assert '<details class="plus" open>' in page
