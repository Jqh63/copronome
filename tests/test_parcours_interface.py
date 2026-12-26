"""Parcours pour des non-spécialistes (refonte de l'interface, étape 2) :
une confirmation après chaque action, un lien de retour et une phrase
d'explication sur chaque page, le mot « problème » à l'écran, des libellés
accentués."""

import re

import pytest
from django.core.management import call_command
from django.urls import reverse

from acces.models import Role
from copronome.navigation import ENTREES
from echeances.models import Echeance
from incidents.models import Incident
from tests.test_acces import _compte
from tests.test_droits_coproprietaire import coproprietaire

pytestmark = pytest.mark.django_db


@pytest.fixture
def president(client):
    call_command("charger_demo", "--activite")
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    return client


def _texte(reponse):
    """Texte visible : sans balises ni attributs (les URL /incidents/ restent permises)."""
    return re.sub(r"<[^>]+>", " ", reponse.content.decode())


def _messages(reponse):
    return [str(m) for m in reponse.context["messages"]]


@pytest.mark.parametrize("nom", [nom for _, nom in ENTREES])
def test_chaque_page_du_menu_a_un_retour_et_une_explication(president, nom):
    if nom.startswith("signalements:"):  # rubrique du seul rôle copropriétaire
        president.force_login(coproprietaire())
    page = president.get(reverse(nom)).content.decode()
    assert 'class="retour"' in page and "← Retour" in page
    assert 'class="explication"' in page


@pytest.mark.parametrize(
    "url",
    [
        lambda: reverse("incidents:liste"),
        lambda: reverse("incidents:creer"),
        lambda: reverse("incidents:detail", args=[Incident.objects.first().pk]),
        lambda: reverse("agenda:creer"),
    ],
)
def test_le_mot_incident_n_apparait_pas_a_l_ecran(president, url):
    texte = _texte(president.get(url()))
    assert "problème" in texte.lower()
    assert not re.search(r"\bincidents?\b", texte, re.IGNORECASE)


@pytest.mark.parametrize("url", ["incidents:creer", "echeances:creer", "documents:deposer", "agenda:creer"])
def test_libelles_accentues(president, url):
    page = president.get(reverse(url)).content.decode()
    for brut in ("Priorite", "Batiment", "Categorie", "Visibilite", "Reference", "Periodicite", "jusquau"):
        assert f">{brut}" not in page, brut


def test_signalement_confirme(president):
    reponse = president.post(
        reverse("incidents:creer"),
        {"titre": "Ampoule du hall", "description": "Grillée", "priorite": "normale"},
        follow=True,
    )
    assert _messages(reponse) == ["Merci, votre signalement « Ampoule du hall » est enregistré."]
    assert "Merci, votre signalement" in reponse.content.decode()


def test_ajout_au_suivi_confirme(president):
    incident = Incident.objects.first()
    reponse = president.post(
        reverse("incidents:ajouter_evenement", args=[incident.pk]),
        {"type": "commentaire", "texte": "Artisan appelé"},
        follow=True,
    )
    assert _messages(reponse) == ["C'est ajouté au suivi du problème."]


def test_realisation_confirmee_avec_la_prochaine_date(president):
    echeance = Echeance.objects.filter(active=True, periodicite_mois__isnull=False).first()
    reponse = president.post(
        reverse("echeances:realiser", args=[echeance.pk]), {"realisee_le": "2026-01-15"}, follow=True
    )
    echeance.refresh_from_db()
    assert _messages(reponse) == [
        f"Réalisation enregistrée. Prochaine échéance : {echeance.prochaine_le:%d/%m/%Y}."
    ]


def test_identite_confirmee_sans_parametre_dans_l_url(president):
    reponse = president.post(
        reverse("identite"),
        {"nom": "Résidence Test", "commune": "Exempleville", "code_insee": "63014", "adresse": ""},
    )
    assert reponse.status_code == 302 and reponse.url == reverse("identite")
    assert _messages(president.get(reponse.url)) == ["Identité enregistrée."]


def test_rendez_vous_confirme(president):
    reponse = president.post(
        reverse("agenda:creer"), {"titre": "Visite chaudière", "debut": "2027-01-10T09:00"}, follow=True
    )
    assert _messages(reponse) == ["Rendez-vous « Visite chaudière » enregistré."]


@pytest.mark.parametrize(
    "url", ["lots", "proprietaires:liste", "echeances:liste", "agenda:liste", "eau:liste"]
)
def test_tableau_en_fiches_chaque_valeur_garde_son_titre(president, url):
    """Au téléphone l'en-tête du tableau disparaît : le titre de colonne doit
    être porté par chaque cellule."""
    page = president.get(reverse(url)).content.decode()
    tableau = re.search(r'<table class="empilable fiches-mobile">(.*?)</table>', page, re.DOTALL).group(1)
    titres = [re.sub(r"<[^>]+>", "", t).strip() for t in re.findall(r"<th>(.*?)</th>", tableau, re.DOTALL)]
    lignes = [bloc for bloc in tableau.split("<tr>")[2:] if "colspan" not in bloc]
    for ligne in lignes:
        assert re.findall(r'data-titre="([^"]+)"', ligne) == [t for t in titres[1:] if t]
