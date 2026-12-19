"""Signalement en deux temps (panel du 2026-12-19) : quoi, où, urgent ? en
tête ; détails, lot et entreprise repliés sous « Plus de précisions »."""

import re

import pytest
from django.core.management import call_command
from django.urls import reverse

from acces.models import Role
from copro.models import Batiment, Lot
from incidents.models import Incident
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo():
    call_command("charger_demo")


def _page(client):
    return client.get(reverse("incidents:creer")).content.decode()


def _replie(page):
    bloc = re.search(r"<details class=\"plus\"[^>]*>(.*?)</details>", page, re.S)
    assert bloc, "bloc « Plus de précisions » absent"
    return bloc.group(1), page.replace(bloc.group(0), "")


def test_description_facultative_reprend_le_titre(client, demo):
    client.force_login(_compte("membre@example.org", Role.MEMBRE_CS))
    reponse = client.post(reverse("incidents:creer"), {"titre": "Fuite escalier B", "priorite": "urgente"})
    incident = Incident.objects.get()
    assert reponse.status_code == 302
    assert incident.description == "Fuite escalier B"
    assert incident.priorite == Incident.Priorite.URGENTE


def test_quoi_ou_urgent_en_tete_le_reste_replie(client, demo):
    client.force_login(_compte("membre@example.org", Role.MEMBRE_CS))
    replie, tete = _replie(_page(client))
    for nom in ("titre", "partie_commune", "priorite"):
        assert f'name="{nom}"' in tete and f'name="{nom}"' not in replie
    for nom in ("description", "batiment", "lot", "prestataire"):
        assert f'name="{nom}"' in replie and f'name="{nom}"' not in tete


def test_urgence_en_boutons_decrits_et_avertissement(client, demo):
    client.force_login(_compte("membre@example.org", Role.MEMBRE_CS))
    page = _page(client)
    assert page.count('type="radio" name="priorite"') == 4
    assert "<legend>Est-ce urgent ?</legend>" in page
    assert "Urgent : danger" in page and "Peut attendre" in page
    assert "Fuite en cours, danger, personne bloquée ?" in page
    assert "Je ne sais pas, ou ailleurs" in page


def test_membre_limite_voit_son_batiment_en_tete_et_preselectionne(client, demo):
    batiment = Batiment.objects.get(nom="Bâtiment A")
    client.force_login(_compte("membre-a@example.org", Role.MEMBRE_CS, batiment=batiment))
    replie, tete = _replie(_page(client))
    assert 'name="batiment"' in tete and 'name="batiment"' not in replie
    assert re.search(rf'<option value="{batiment.pk}" selected>', tete)


def test_erreur_dans_le_bloc_replie_l_ouvre(client, demo):
    client.force_login(
        _compte("membre-a@example.org", Role.MEMBRE_CS, batiment=Batiment.objects.get(nom="Bâtiment A"))
    )
    reponse = client.post(
        reverse("incidents:creer"),
        {"titre": "x", "priorite": "normale", "lot": Lot.objects.get(numero="B01").pk},
    )
    assert reponse.status_code == 200
    assert re.search(r'<details class="plus"[^>]* open>', reponse.content.decode())
    assert not Incident.objects.exists()
