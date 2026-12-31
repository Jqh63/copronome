"""Chacun voit son rôle à l'accueil et dans son compte (Yann, 2026-12-31)."""

import datetime

import pytest
from django.urls import reverse

from acces.models import Affectation, Role
from copro.models import Batiment
from tests.test_acces import _compte
from tests.test_droits_coproprietaire import coproprietaire

pytestmark = pytest.mark.django_db

PAGES = ["accueil", "account_email"]


@pytest.mark.parametrize("nom", PAGES)
def test_role_affiche(client, nom):
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    page = client.get(reverse(nom)).content.decode()
    assert "Vous êtes : <strong>Président du conseil syndical</strong>" in page


@pytest.mark.parametrize("nom", PAGES)
def test_deux_roles_et_batiment(client, nom):
    batiment = Batiment.objects.create(nom="Bâtiment B")
    compte = _compte("membre@example.org", Role.MEMBRE_CS, batiment)
    Affectation.objects.create(utilisateur=compte, role=Role.CONTROLEUR)
    client.force_login(compte)
    page = client.get(reverse(nom)).content.decode()
    attendu = f"{Role.MEMBRE_CS.label} (Bâtiment B), {Role.CONTROLEUR.label}"
    assert f"Vous êtes : <strong>{attendu}</strong>" in page


def test_coproprietaire_voit_son_role(client):
    client.force_login(coproprietaire())
    page = client.get(reverse("accueil")).content.decode()
    assert f"Vous êtes : <strong>{Role.COPROPRIETAIRE.label}</strong>" in page


def test_ni_ancien_proprietaire_ni_compte_sans_role_ni_anonyme(client):
    """Un accès éteint n'est pas annoncé comme un rôle."""
    assert "Vous êtes :" not in client.get(reverse("accueil")).content.decode()
    for compte in (coproprietaire(fin=datetime.date(2021, 1, 1)), _compte("vide@example.org")):
        client.force_login(compte)
        assert "Vous êtes :" not in client.get(reverse("accueil")).content.decode()
