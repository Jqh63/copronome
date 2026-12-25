"""Glossaire et libellés en français courant (revue de l'ADR du 2026-11-27)."""

import pytest
from django.urls import reverse

from acces.models import Role
from incidents.models import Evenement, Incident, journaliser
from tests.test_acces import _compte


@pytest.mark.django_db
def test_glossaire_public_et_lie_depuis_chaque_page(client):
    page = client.get(reverse("aide")).content.decode()
    for ancre in ("lot", "tantiemes", "cle", "syndic", "cs", "controleur", "ag", "index"):
        assert f'id="{ancre}"' in page
    assert reverse("aide") in client.get(reverse("accueil")).content.decode()


@pytest.mark.django_db
def test_pas_de_jargon_en_tete_des_lots(client):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    page = client.get(reverse("lots")).content.decode()
    assert "<th>Tantièmes</th>" not in page
    assert f"{reverse('aide')}#tantiemes" in page


@pytest.mark.django_db
def test_statut_transmis_vaut_aussi_quand_le_syndic_est_dans_l_application(client):
    """Un syndic non professionnel transmet à une entreprise, pas à lui-même."""
    incident = Incident.objects.create(titre="Fuite", description="x")
    journaliser(incident, Evenement.Type.TRANSMISSION, None, texte="Plombier appelé")
    client.force_login(_compte("syndic@example.org", Role.SYNDIC_NON_PRO))
    fiche = client.get(reverse("incidents:detail", args=[incident.pk])).content.decode()
    assert "➜ Transmis<" in fiche and "Transmission (syndic ou entreprise)" in fiche
    assert "Transmis au syndic" not in fiche + client.get(reverse("aide")).content.decode()
