"""Menu principal : une entrée est visible si et seulement si sa vue répond 200."""

import pytest
from django.core.management import call_command
from django.urls import reverse

from acces.models import Role
from copronome.navigation import ENTREES, GROUPES, entrees_visibles, menu_groupe
from tests.test_acces import _compte
from tests.test_droits_coproprietaire import coproprietaire

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo():
    call_command("charger_demo")


@pytest.mark.parametrize("role", list(Role))
def test_menu_egal_aux_vues_accessibles(client, demo, role):
    utilisateur = _compte(f"{role}@example.org", role)
    client.force_login(utilisateur)
    affichees = {entree["url"] for entree in entrees_visibles(utilisateur)}
    for _, nom in ENTREES:
        url = reverse(nom)
        assert (url in affichees) == (client.get(url).status_code == 200), (role, url)


def test_page_rend_le_menu_du_role(client, demo):
    client.force_login(_compte("controleur@example.org", Role.CONTROLEUR))
    page = client.get(reverse("documents:liste")).content.decode()
    assert 'href="/documents/" aria-current="page"' in page
    assert 'href="/incidents/"' not in page
    assert "Se déconnecter" in page


def test_anonyme_sans_menu(client):
    page = client.get(reverse("accueil")).content.decode()
    assert "Se connecter" in page and "Menu principal" not in page


def _libelles(utilisateur, chemin="/"):
    menu, onglets = menu_groupe(utilisateur, chemin)
    return [e["libelle"] for e in menu], [e["libelle"] for e in onglets]


def test_groupes_ne_citent_que_des_entrees():
    assert set(GROUPES) <= {nom for _, nom in ENTREES}


@pytest.mark.parametrize("role", list(Role))
def test_chaque_rubrique_reste_atteignable_par_le_menu(demo, role):
    """Rien ne se perd au regroupement : menu, plus onglets du groupe ouvert."""
    utilisateur = _compte(f"{role}@example.org", role)
    atteintes = set()
    for entree in menu_groupe(utilisateur, "/")[0]:
        onglets = menu_groupe(utilisateur, entree["url"])[1]
        atteintes |= {entree["url"]} | {o["url"] for o in onglets}
    assert atteintes == {e["url"] for e in entrees_visibles(utilisateur)}


def test_menu_du_president_range_et_membre_du_cs_sans_gestion(demo):
    communes = ["Problèmes", "Documents", "Échéances", "Agenda", "Assemblées", "Immeuble"]
    assert _libelles(_compte("p@example.org", Role.PRESIDENT)) == (communes + ["Gestion"], [])
    assert _libelles(_compte("cs@example.org", Role.MEMBRE_CS)) == (communes, [])


def test_groupe_d_une_seule_rubrique_s_efface(demo):
    menu, onglets = _libelles(coproprietaire(), "/carnet/")
    assert menu == ["Mes signalements", "Documents", "Carnet d'entretien"] and onglets == []


def test_onglets_sur_les_pages_du_groupe_seulement(client, demo):
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    page = client.get(reverse("proprietaires:liste")).content.decode()
    assert 'aria-label="Rubriques voisines"' in page
    assert '<a href="/lots/" aria-current="true">Immeuble</a>' in page
    assert f'<a href="{reverse("proprietaires:liste")}" aria-current="page">Propriétaires</a>' in page
    assert "Rubriques voisines" not in client.get(reverse("documents:liste")).content.decode()


def test_page_interieure_garde_sa_rubrique_allumee(client, demo):
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    page = client.get(reverse("incidents:creer")).content.decode()
    assert 'href="/incidents/" aria-current="true"' in page
