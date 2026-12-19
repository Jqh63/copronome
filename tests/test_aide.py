"""Aide pédagogique (refonte de l'interface, étape 2) : bulles « ? » reliées au
lexique, pages de connexion et de second facteur dans l'habillage de l'app."""

import re

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils.html import escape

from acces.models import Role
from copronome.lexique import MOTS, PAR_ANCRE
from copronome.navigation import ENTREES
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db


@pytest.fixture
def president(client):
    call_command("charger_demo", "--activite")
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    return client


def test_lexique_rend_chaque_mot_avec_son_ancre(client):
    page = client.get(reverse("mots")).content.decode()
    for mot in MOTS:
        assert f'<dt id="{mot.ancre}">{escape(mot.terme)}</dt>' in page
    assert len(PAR_ANCRE) == len(MOTS), "ancre en double"


@pytest.mark.parametrize("nom", [nom for _, nom in ENTREES])
def test_chaque_page_du_menu_a_des_bulles_reliees_au_lexique(president, nom):
    page = president.get(reverse(nom)).content.decode()
    ancres = re.findall(r'<details class="bulle">.*?href="/mots/#([\w-]+)"', page, re.DOTALL)
    assert ancres, nom
    assert set(ancres) <= set(PAR_ANCRE)


def test_bulle_affiche_la_definition_sans_script(president):
    page = president.get(reverse("lots")).content.decode()
    assert escape(PAR_ANCRE["tantiemes"].definition) in page
    assert "<summary>" in page and "<script" not in page


def test_connexion_dans_l_habillage_de_l_app(client):
    page = client.get(reverse("account_login")).content.decode()
    assert 'class="entete"' in page and 'class="explication"' in page
    assert '<label for="id_login"' in page and '<label for="id_password"' in page
    assert 'href="/mots/#second-facteur"' in page
    assert "Menu:" not in page and "Messages:" not in page


def test_second_facteur_a_activer_est_explique(client):
    client.force_login(_compte("cs@example.org", Role.PRESIDENT, mfa=False))
    page = client.get(reverse("mfa_index")).content.decode()
    assert "un second facteur est demandé en plus du mot de passe" in page
    assert 'aria-label="Mon compte"' in page


def test_un_seul_bouton_se_deconnecter_sur_la_page_de_deconnexion(client):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    page = client.get(reverse("account_logout")).content.decode()
    assert len(re.findall(r"<button[^>]*>\s*Se déconnecter\s*</button>", page)) == 1
