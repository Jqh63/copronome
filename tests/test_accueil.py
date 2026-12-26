"""Accueil par rôle : tuiles tirées des droits, listes « à suivre » bornées au périmètre."""

import datetime
import re

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from acces.models import Role
from agenda.models import Evenement as RendezVous
from copro.models import Batiment
from copronome.navigation import TUILES, entrees_visibles, tuiles_visibles
from echeances.models import Echeance
from incidents.models import Evenement, Incident, Statut, journaliser
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo():
    call_command("charger_demo")


@pytest.mark.parametrize("role", list(Role))
def test_chaque_tuile_mene_a_une_page_accessible(client, demo, role):
    utilisateur = _compte(f"{role}@example.org", role)
    client.force_login(utilisateur)
    tuiles = {t["url"] for t in tuiles_visibles(utilisateur)}
    for nom in TUILES:
        url = reverse(nom)
        assert (url in tuiles) == (client.get(url).status_code == 200), (role, url)
    # Toute entrée du menu a sa tuile : l'accueil ne cache aucune rubrique.
    assert {e["url"] for e in entrees_visibles(utilisateur)} <= tuiles


def test_membre_du_cs_voit_signaler_en_premier(client, demo):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    page = client.get(reverse("accueil")).content.decode()
    assert "Consulter les documents" not in page  # le menu y mène
    assert 'class="tuile principale" href="/incidents/nouveau/"' in page
    assert "Problèmes en cours" in page and "À venir" in page


def test_controleur_sans_signalement_ni_problemes(client, demo):
    client.force_login(_compte("controleur@example.org", Role.CONTROLEUR))
    page = client.get(reverse("accueil")).content.decode()
    assert "Consulter les documents" in page and "Relevés d&#x27;eau" in page
    assert "Signaler un problème" not in page
    assert "Problèmes en cours" not in page and "À venir" not in page


@pytest.mark.parametrize("role", [Role.SYNDIC, Role.COPROPRIETAIRE])
def test_role_sans_droit_explique_quoi_faire(client, demo, role):
    client.force_login(_compte(f"{role}@example.org", role))
    page = client.get(reverse("accueil")).content.decode()
    assert 'class="tuiles"' not in page
    assert "accès à aucune rubrique" in page and "Problèmes en cours" not in page


def test_anonyme_ni_tuiles_ni_listes(client, demo):
    page = client.get(reverse("accueil")).content.decode()
    assert 'class="tuiles"' not in page and "Problèmes en cours" not in page
    assert "Connectez-vous" in page


def test_problemes_en_cours_urgents_d_abord_sans_les_resolus(client, demo):
    auteur = _compte("president@example.org", Role.PRESIDENT)
    Incident.objects.create(titre="Ampoule du hall", description="x", signale_par=auteur)
    Incident.objects.create(
        titre="Fuite au plafond", description="x", priorite=Incident.Priorite.URGENTE, signale_par=auteur
    )
    regle = Incident.objects.create(titre="Porte réparée", description="x", signale_par=auteur)
    journaliser(regle, Evenement.Type.STATUT, auteur, nouveau_statut=Statut.RESOLU)
    client.force_login(auteur)
    page = client.get(reverse("accueil")).content.decode()
    assert "Problèmes en cours (2)" in page
    assert page.index("Fuite au plafond") < page.index("Ampoule du hall")
    assert "Porte réparée" not in page


def test_problemes_bornes_au_batiment_de_l_affectation(client, demo):
    a, b = Batiment.objects.order_by("ordre")[:2]
    auteur = _compte("president@example.org", Role.PRESIDENT)
    Incident.objects.create(titre="Chez A", description="x", batiment=a, signale_par=auteur)
    Incident.objects.create(titre="Chez B", description="x", batiment=b, signale_par=auteur)
    client.force_login(_compte("cs-a@example.org", Role.MEMBRE_CS, batiment=a))
    page = client.get(reverse("accueil")).content.decode()
    assert "Chez A" in page and "Chez B" not in page


def test_au_dela_de_cinq_problemes_lien_vers_la_liste(client, demo):
    auteur = _compte("president@example.org", Role.PRESIDENT)
    for n in range(7):
        Incident.objects.create(titre=f"Problème {n}", description="x", signale_par=auteur)
    client.force_login(auteur)
    page = client.get(reverse("accueil")).content.decode()
    assert len(re.findall(r'href="/incidents/\d+/"', page)) == 5
    assert "Voir les 7 problèmes en cours" in page


def test_a_venir_melange_echeances_et_rendez_vous_par_date(client, demo):
    aujourdhui = timezone.localdate()
    Echeance.objects.filter(active=True).update(prochaine_le=aujourdhui + datetime.timedelta(days=400))
    Echeance.objects.create(
        titre="Contrôle en retard", type="autre", prochaine_le=aujourdhui - datetime.timedelta(days=3)
    )
    Echeance.objects.create(
        titre="Contrôle lointain", type="autre", prochaine_le=aujourdhui + datetime.timedelta(days=200)
    )
    RendezVous.objects.filter(debut__gte=timezone.now()).delete()
    RendezVous.objects.create(titre="Réunion du conseil", debut=timezone.now() + datetime.timedelta(days=10))
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    page = client.get(reverse("accueil")).content.decode()
    assert page.index("Contrôle en retard") < page.index("Réunion du conseil")
    assert "! En retard" in page and "Dans 10 jours" in page
    assert "Contrôle lointain" not in page


def test_signaler_puis_problemes_puis_a_venir(client, demo):
    """Un seul bouton, puis ce qui presse : pas de tuiles qui répètent le menu."""
    auteur = _compte("president@example.org", Role.PRESIDENT)
    Incident.objects.create(
        titre="Fuite au plafond", description="x", priorite=Incident.Priorite.URGENTE, signale_par=auteur
    )
    client.force_login(auteur)
    page = client.get(reverse("accueil")).content.decode()
    assert page.index('class="tuiles"') < page.index("Fuite au plafond") < page.index("titre-a-venir")
    assert page.count('class="tuile') == 2  # la liste et son seul bouton


def test_admin_lit_les_problemes_sans_bouton_ni_message_d_acces_vide(client, demo):
    client.force_login(_compte("admin@example.org", Role.ADMIN))
    page = client.get(reverse("accueil")).content.decode()
    assert "Problèmes en cours" in page
    assert 'class="tuiles"' not in page and "accès à aucune rubrique" not in page
