"""Aide pédagogique (refonte de l'interface) : page publique « Aide » (démarches
et lexique, retour de Yann du 2026-12-19 : plus de rangées « Mots utiles » dans
les pages), pages de connexion et de second facteur dans l'habillage de l'app."""

import re

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils.html import escape

from acces.models import Role
from copronome.lexique import MOTS, PAR_ANCRE
from copronome.navigation import ENTREES
from tests.test_acces import _compte
from tests.test_droits_coproprietaire import coproprietaire

pytestmark = pytest.mark.django_db


@pytest.fixture
def president(client):
    call_command("charger_demo", "--activite")
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    return client


def test_aide_rend_chaque_mot_avec_son_ancre(client):
    page = client.get(reverse("aide")).content.decode()
    for mot in MOTS:
        assert f'<dt id="{mot.ancre}">{escape(mot.terme)}</dt>' in page
    assert len(PAR_ANCRE) == len(MOTS), "ancre en double"


def test_aide_publique_avec_les_demarches(client):
    page = client.get(reverse("aide")).content.decode()
    for ancre in ("se-connecter", "signaler", "documents", "acces", "mots"):
        assert f'id="{ancre}"' in page
    # Chaque lien interne de la page mène à une ancre qui existe.
    for cible in re.findall(r'href="#([\w-]+)"', page):
        assert f'id="{cible}"' in page, cible


def test_ancienne_adresse_du_lexique_redirige_vers_l_aide(client):
    reponse = client.get("/mots/")
    assert reponse.status_code == 302 and reponse["Location"] == reverse("aide")


@pytest.mark.parametrize("nom", [nom for _, nom in ENTREES])
def test_chaque_page_du_menu_sans_mots_utiles_et_avec_l_aide_au_menu(president, nom):
    if nom.startswith("signalements:"):  # rubrique du seul rôle copropriétaire
        president.force_login(coproprietaire())
    page = president.get(reverse(nom)).content.decode()
    assert "Mots utiles" not in page and 'class="bulle"' not in page
    assert page.count(f'href="{reverse("aide")}"') >= 2  # barre et menu repliable


def test_aide_au_menu_pour_l_anonyme(client):
    page = client.get(reverse("accueil")).content.decode()
    assert f'<div class="compte"><a href="{reverse("aide")}"' in page
    assert "Mots utiles" not in page


def test_connexion_dans_l_habillage_de_l_app(client):
    page = client.get(reverse("account_login")).content.decode()
    assert 'class="entete"' in page and 'class="explication"' in page
    assert '<label for="id_login"' in page and '<label for="id_password"' in page
    assert "Mots utiles" not in page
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
