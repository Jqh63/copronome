"""Problèmes montrés aux copropriétaires : un titre écrit par le conseil, jamais
la fiche (panel du 2026-12-25)."""

import datetime
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from acces.models import Affectation, Role
from copro.models import Batiment, Detention, Lot, PartieCommune
from incidents import views
from incidents.forms import EvenementForm
from incidents.models import TYPES_AUTOMATIQUES, Evenement, Incident, Statut, journaliser, publier
from tests.test_acces import _compte
from tests.test_droits_coproprietaire import coproprietaire

pytestmark = pytest.mark.django_db

LISTE = reverse("signalements:liste")
CREER = reverse("signalements:creer")
PUBLIC = "Panne dans le hall"


@pytest.fixture
def cs(client):
    compte = _compte("cs@example.org", Role.MEMBRE_CS)
    client.force_login(compte)
    return compte


def _incident(titre="Fuite chez Mme Fictive", public=PUBLIC, **champs):
    return Incident.objects.create(titre=titre, description="Texte privé", titre_public=public, **champs)


def _publier(client, incident, titre=PUBLIC, **champs):
    donnees = champs or {"titre_public": titre}
    return client.post(reverse("incidents:publication", args=[incident.pk]), donnees)


def _titres(client, url=LISTE):
    return {p["titre"] for p in client.get(url).context["publies"]}


# Le conseil publie, change, retire
def test_rien_n_est_montre_sans_geste(client):
    _incident(public="")
    client.force_login(coproprietaire())
    page = client.get(LISTE).content.decode()
    assert _titres(client) == set() and "Fictive" not in page and "Déjà signalé" not in page


def test_publier_changer_retirer_trace_sans_le_titre(client, cs):
    incident = _incident(public="")
    for titre in (PUBLIC, PUBLIC, "Autre titre"):  # le double envoi ne trace rien
        assert _publier(client, incident, titre).status_code == 302
    for _ in range(2):
        assert _publier(client, incident, retirer="1").status_code == 302
    incident.refresh_from_db()
    assert incident.titre_public == ""
    traces = list(incident.evenements.values_list("type", "auteur", "texte"))
    assert traces == [
        ("publication", cs.pk, ""),
        ("publication", cs.pk, ""),
        ("retrait", cs.pk, ""),
    ]
    assert mail.outbox == []


@pytest.mark.parametrize("titre", ["", "   ", "x" * 121, "deux\nlignes"])
def test_titre_refuse(client, cs, titre):
    incident = _incident(public="Avant")
    assert _publier(client, incident, titre).status_code == 400
    incident.refresh_from_db()
    assert incident.titre_public == "Avant" and not incident.evenements.exists()


def test_probleme_d_un_lot_jamais_montre(client, cs):
    compte = coproprietaire()
    lot = Lot.objects.get()
    incident = _incident(public="", lot=lot, batiment=lot.batiment)
    assert (
        "Montrer aux copropri"
        not in client.get(reverse("incidents:detail", args=[incident.pk])).content.decode()
    )
    assert _publier(client, incident).status_code == 400
    with pytest.raises(ValidationError):
        publier(incident, PUBLIC, cs)
    Incident.objects.filter(pk=incident.pk).update(titre_public=PUBLIC)  # même forcé en base
    client.force_login(compte)
    assert _titres(client) == set()


def test_publication_reservee_a_qui_suit_les_problemes(client):
    a, b = Batiment.objects.create(nom="A"), Batiment.objects.create(nom="B")
    incident = _incident(public="", batiment=b)
    for compte in (
        _compte("admin@example.org", Role.ADMIN),
        _compte("ctrl@example.org", Role.CONTROLEUR),
        _compte("cs-a@example.org", Role.MEMBRE_CS, batiment=a),
        coproprietaire(),
    ):
        client.force_login(compte)
        assert _publier(client, incident).status_code == 403, compte
    client.force_login(_compte("admin2@example.org", Role.ADMIN))
    fiche = client.get(reverse("incidents:detail", args=[incident.pk])).content.decode()
    assert "Montrer aux copropri" not in fiche
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    assert client.get(reverse("incidents:publication", args=[incident.pk])).status_code == 405
    incident.refresh_from_db()
    assert incident.titre_public == ""


def test_droit_relu_sur_l_objet_verrouille(client, cs):
    """Accès retiré entre l'ouverture de la page et l'envoi."""
    incident = _incident(public="")
    vrai = views.verifier

    def retire_puis_verifie(utilisateur, *args):
        Affectation.objects.all().delete()
        vrai(get_user_model().objects.get(pk=utilisateur.pk), *args)

    with mock.patch.object(views, "verifier", retire_puis_verifie):
        assert _publier(client, incident).status_code == 403
    incident.refresh_from_db()
    assert incident.titre_public == ""


def test_types_de_publication_pas_au_choix(client, cs):
    choix = {c[0] for c in EvenementForm().fields["type"].choices}
    assert not choix & TYPES_AUTOMATIQUES
    incident = _incident(public="")
    url = reverse("incidents:ajouter_evenement", args=[incident.pk])
    assert client.post(url, {"type": "publication", "texte": "x"}).status_code == 400


# Ce que lit un copropriétaire
def test_ni_description_ni_titre_d_origine_ni_auteur_ni_suivi(client, cs):
    voisin = coproprietaire("voisin@example.org", "2")
    batiment = Batiment.objects.get()
    hall = PartieCommune.objects.create(nom="Hall fictif", batiment=batiment)
    incident = _incident(signale_par=voisin, batiment=batiment, partie_commune=hall, priorite="urgente")
    journaliser(incident, Evenement.Type.TRANSMISSION, cs, texte="Suivi interne")
    client.force_login(coproprietaire())
    for url in (LISTE, CREER):
        page = client.get(url).content.decode()
        for visible in (PUBLIC, "Immeuble · Hall fictif", "Transmis"):
            assert visible in page, (url, visible)
        for cache in ("Mme Fictive", "Texte privé", "voisin@", "cs@", "Suivi interne", "Priorité urgente"):
            assert cache not in page, (url, cache)
    for nom in ("signalements:detail", "signalements:photo"):
        assert client.get(reverse(nom, args=[incident.pk])).status_code == 404


def test_son_batiment_et_toute_la_copropriete(client):
    compte = coproprietaire()  # possède un lot dans « Immeuble »
    sien, autre = Batiment.objects.get(), Batiment.objects.create(nom="Autre")
    general = PartieCommune.objects.create(nom="Jardin")
    _incident(public="Chez moi", batiment=sien)
    _incident(public="Ailleurs", batiment=autre)
    _incident(public="Partout")
    _incident(public="Jardin commun", partie_commune=general)
    client.force_login(compte)
    assert _titres(client) == _titres(client, CREER) == {"Chez moi", "Partout", "Jardin commun"}
    lot = Lot.objects.create(numero="P1", type="parking", batiment=autre)
    detention = Detention.objects.create(
        personne=compte.affectations.get().personne, lot=lot, debut=datetime.date(2020, 1, 1)
    )
    assert "Ailleurs" in _titres(client)
    detention.fin = timezone.localdate() - datetime.timedelta(days=1)
    detention.save()
    assert "Ailleurs" not in _titres(client)


def test_acces_limite_a_un_batiment_ne_s_elargit_pas(client):
    a = Batiment.objects.create(nom="A")
    compte = coproprietaire(batiment=a)  # lot dans « Immeuble », accès limité à A
    _incident(public="Immeuble", batiment=Batiment.objects.get(nom="Immeuble"))
    _incident(public="Bâtiment A", batiment=a)
    _incident(public="Partout")
    client.force_login(compte)
    assert _titres(client) == {"Partout"}


def test_dernier_lot_vendu_ne_voit_plus_rien(client):
    compte = coproprietaire()
    _incident()
    client.force_login(compte)
    assert _titres(client) == {PUBLIC}
    Detention.objects.update(fin=datetime.date(2021, 1, 1))
    assert client.get(LISTE).status_code == 403


def test_regle_depuis_un_mois_disparait(client):
    incident = _incident(statut=Statut.RESOLU)
    client.force_login(coproprietaire())
    assert _titres(client) == {PUBLIC}
    assert _titres(client, CREER) == set()  # réglé : une nouvelle panne se signale
    vieux = timezone.now() - datetime.timedelta(days=31)
    Incident.objects.filter(pk=incident.pk).update(maj_le=vieux)
    assert _titres(client) == set()
    Incident.objects.filter(pk=incident.pk).update(statut=Statut.EN_COURS)
    assert _titres(client) == {PUBLIC}


def test_l_auteur_sait_sous_quel_titre(client):
    compte = coproprietaire()
    incident = _incident(titre="Mon titre", signale_par=compte)
    client.force_login(compte)
    fiche = client.get(reverse("signalements:detail", args=[incident.pk])).content.decode()
    assert PUBLIC in fiche and "Mon titre" in fiche
    assert _titres(client) == set()  # déjà dans les siens


def test_liste_affichee_avec_une_erreur_de_saisie(client):
    _incident()
    client.force_login(coproprietaire())
    reponse = client.post(CREER, {"titre": "", "priorite": "normale"})
    assert reponse.status_code == 400 and PUBLIC in reponse.content.decode()


def test_titre_public_echappe(client):
    _incident(public="<b>x</b>")
    client.force_login(coproprietaire())
    assert "<b>x</b>" not in client.get(LISTE).content.decode()
