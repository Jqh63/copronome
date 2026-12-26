"""Page d'information des personnes (RGPD, art. 13 et 14)."""

import pytest
from django.urls import reverse

from acces.models import Invitation, Role
from audit.models import JournalAudit
from copro.models import Copropriete
from copro.purge import DUREE_ANS
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db

URL = reverse("donnees_personnelles")
IDENTITE = {"nom": "Démo", "commune": "Ville", "code_insee": "00000"}


def test_publique_et_sans_nom_du_syndic_pour_l_anonyme(client):
    Copropriete.objects.create(**IDENTITE, syndic="Syndic Démo", contact_donnees="donnees@example.org")
    page = client.get(URL).content.decode()
    for attendu in (
        "responsable",
        f"{DUREE_ANS} ans",
        "CNIL",
        "donnees@example.org",
        "corriger",
        "Anthropic",
        "gardé 12 mois",
    ):
        assert attendu in page, attendu
    assert "Syndic Démo" not in page
    client.force_login(_compte("copro@example.org", Role.COPROPRIETAIRE, mfa=False))
    assert "Syndic Démo" in client.get(URL).content.decode()


def test_sans_contact_ni_identite_dit_a_qui_s_adresser(client):
    page = client.get(URL).content.decode()
    assert "mailto:" not in page and "président du conseil syndical" in page


def test_lien_sur_chaque_page_et_avant_de_creer_le_compte(client):
    assert f'href="{URL}"' in client.get(reverse("accueil")).content.decode()
    _, jeton = Invitation.creer("x@example.org", Role.MEMBRE_CS)
    page = client.get(reverse("accepter_invitation", args=[jeton])).content.decode()
    assert page.count(f'href="{URL}"') == 2  # corps et pied


def test_contact_saisi_sans_adresse_au_journal(client):
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    url = reverse("identite")
    assert client.post(url, IDENTITE | {"contact_donnees": "pas une adresse"}).status_code == 400
    assert client.post(url, IDENTITE | {"contact_donnees": "nom@example.org"}).status_code == 302
    assert Copropriete.objects.get().contact_donnees == "nom@example.org"
    trace = JournalAudit.objects.latest("pk")
    assert trace.detail["champs"]["contact_donnees"] == "modifié" and "nom@" not in str(trace.detail)
