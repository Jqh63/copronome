"""Identité de l'instance (ADR domaine et instances, § 4) : un seul
enregistrement, affiché dans les pages, les mails et l'iCal."""

from email.header import decode_header, make_header
from email.utils import parseaddr

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.mail.message import sanitize_address
from django.core.management import CommandError, call_command
from django.db import IntegrityError
from django.urls import reverse

from acces.models import Affectation, Role
from agenda.models import JetonAgenda
from audit.models import Action, JournalAudit
from copro.identite import expediteur, nom_affiche
from copro.models import Batiment, Copropriete
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db


def _identite(**champs):
    valeurs = {"nom": "Les Tilleuls", "commune": "Exempleville", "code_insee": "99999"} | champs
    return Copropriete.objects.create(**valeurs)


def test_sans_identite_le_nom_affiche_est_le_produit(client):
    assert nom_affiche() == "Copronome"
    assert "<title>Copronome</title>" in client.get("/").content.decode()


def test_un_seul_enregistrement():
    _identite()
    with pytest.raises(IntegrityError):
        Copropriete.objects.create(id=2, nom="Autre", commune="X", code_insee="99998")


def test_nom_et_commune_dans_les_pages(client):
    _identite(adresse="1 rue de l'Exemple", immatriculation="DEMO-0001")
    corps = client.get("/").content.decode()
    assert "Les Tilleuls (Exempleville)" in corps
    # Adresse et immatriculation : comptes connectés seulement.
    assert "rue de l&#x27;Exemple" not in corps and "DEMO-0001" not in corps
    compte = get_user_model().objects.create_user("p", "p@example.org", "x" * 12)
    Affectation.objects.create(utilisateur=compte, role=Role.COPROPRIETAIRE)
    client.force_login(compte)
    corps = client.get("/").content.decode()
    assert "DEMO-0001" in corps
    # Le code INSEE, à côté de la commune, passait pour un code postal faux.
    assert "<dt>Commune</dt><dd>Exempleville</dd>" in corps and "99999" not in corps


def test_expediteur_porte_le_nom_de_la_copropriete(settings):
    settings.DEFAULT_FROM_EMAIL = "envoi@example.org"
    assert expediteur() == "Copronome <envoi@example.org>"
    _identite()
    assert expediteur() == "Les Tilleuls via Copronome <envoi@example.org>"


def test_invitation_au_nom_de_la_copropriete(settings):
    settings.DEFAULT_FROM_EMAIL = "envoi@example.org"
    _identite()
    call_command("inviter", "x@example.org", Role.MEMBRE_CS)
    (message,) = mail.outbox
    assert "Les Tilleuls (Exempleville)" in message.subject
    assert message.from_email == "Les Tilleuls via Copronome <envoi@example.org>"


def test_ical_nomme_le_calendrier(client):
    _identite()
    compte = get_user_model().objects.create_user("c", "c@example.org", "x" * 12)
    Affectation.objects.create(utilisateur=compte, role=Role.COPROPRIETAIRE)
    jeton = JetonAgenda.generer(compte)
    corps = client.get(reverse("agenda:ical", args=[jeton])).content.decode()
    assert "X-WR-CALNAME:Les Tilleuls (Exempleville)" in corps


def test_commande_idempotente_et_validee():
    call_command("copropriete", nom="Les Tilleuls", commune="Exempleville", code_insee="2A004")
    call_command("copropriete", immatriculation="DEMO-0002")
    assert Copropriete.objects.count() == 1
    assert Copropriete.courante().immatriculation == "DEMO-0002"
    with pytest.raises(CommandError, match="code_insee"):
        call_command("copropriete", code_insee="63")


# Page d'édition de l'identité (syndic non professionnel, président du CS) :
# plus besoin de la commande `copropriete` ni de l'admin.

CHAMPS_PAGE = {
    "nom": "Les Tilleuls",
    "commune": "Exempleville",
    "code_insee": "99999",
    "adresse": "",
    "immatriculation": "",
}


@pytest.mark.parametrize("role", [Role.SYNDIC_NON_PRO, Role.PRESIDENT])
def test_page_identite_cree_puis_modifie_et_journalise(client, role):
    client.force_login(_compte("gere@example.org", role))
    voisine = client.get(reverse("membres:liste")).content.decode()
    assert f'<a href="{reverse("identite")}">Copropriété</a>' in voisine, "onglet du groupe Gestion"
    reponse = client.post(reverse("identite"), CHAMPS_PAGE)
    assert reponse.status_code == 302
    assert str(Copropriete.courante()) == "Les Tilleuls (Exempleville)"
    client.post(reverse("identite"), CHAMPS_PAGE | {"nom": "Les Érables"})
    assert nom_affiche() == "Les Érables (Exempleville)"
    assert Copropriete.objects.count() == 1
    trace = JournalAudit.objects.filter(action=Action.COPROPRIETE_MODIFIEE).order_by("pk").last()
    assert trace.acteur.email == "gere@example.org"
    assert trace.detail["champs"] == {"nom": ["Les Tilleuls", "Les Érables"]}


def test_page_identite_refuse_qui_ne_gere_pas(client):
    _identite()
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    assert "Copropriété</a>" not in client.get("/").content.decode()
    assert client.post(reverse("identite"), CHAMPS_PAGE | {"nom": "Pirate"}).status_code == 403
    assert Copropriete.courante().nom == "Les Tilleuls"


# Affectation limitée à un bâtiment (audit sécurité, lot 3, F12) : le droit
# « écrire structure » suffisait pour renommer toute l'instance (pages, nom
# d'expéditeur de chaque mail).
@pytest.mark.parametrize("role", [Role.SYNDIC_NON_PRO, Role.PRESIDENT])
def test_page_identite_refuse_une_affectation_limitee_a_un_batiment(client, role):
    _identite()
    batiment = Batiment.objects.create(nom="Bâtiment B")
    client.force_login(_compte("bat-b@example.org", role, batiment=batiment))
    reponse = client.post(reverse("identite"), CHAMPS_PAGE | {"nom": "Syndic - action requise"})
    assert reponse.status_code == 403
    assert Copropriete.courante().nom == "Les Tilleuls"
    assert "Copropriété</a>" not in client.get("/").content.decode()


def test_page_identite_garde_l_acces_avec_une_affectation_toute_la_copro(client):
    batiment = Batiment.objects.create(nom="Bâtiment B")
    utilisateur = _compte("cumul@example.org", Role.PRESIDENT, batiment=batiment)
    Affectation.objects.create(utilisateur=utilisateur, role=Role.SYNDIC_NON_PRO)
    client.force_login(utilisateur)
    assert client.post(reverse("identite"), CHAMPS_PAGE).status_code == 302


def test_page_identite_valide_le_code_insee(client):
    client.force_login(_compte("syndic@example.org", Role.SYNDIC_NON_PRO))
    reponse = client.post(reverse("identite"), CHAMPS_PAGE | {"code_insee": "63000x"})
    assert reponse.status_code == 400
    assert Copropriete.courante() is None


def test_sans_identite_l_invitation_ne_repete_pas_le_produit():
    """Signalé au 1er envoi réel (2026-11-30) : « l'espace de Copronome, géré
    avec Copronome ». Sans identité saisie, le produit n'est nommé qu'une fois
    par phrase."""
    call_command("inviter", "x@example.org", Role.PRESIDENT)
    (message,) = mail.outbox
    assert "Copronome, géré avec Copronome" not in message.body
    assert "Copronome, espace géré avec Copronome" not in message.body
    assert "Vous êtes invité·e sur Copronome (" in message.body
    assert "-- \nCopronome\n" in message.body


# Saut de ligne dans le nom ou la commune (audit sécurité, lot 2, F4) :
# Django refuse tout en-tête multi-ligne (BadHeaderError), donc chaque mail
# de l'instance (rappels, invitations, allauth) tombait.
@pytest.mark.parametrize("champ", ["nom", "commune"])
def test_page_identite_refuse_un_saut_de_ligne(client, champ):
    client.force_login(_compte("syndic@example.org", Role.SYNDIC_NON_PRO))
    reponse = client.post(reverse("identite"), CHAMPS_PAGE | {champ: "Les\nTilleuls"})
    assert reponse.status_code == 400
    assert Copropriete.courante() is None


def test_nom_deja_stocke_avec_saut_de_ligne_n_empeche_aucun_mail(client):
    _identite(nom="Les\r\nTilleuls", commune="Exemple\nville")
    assert "\n" not in nom_affiche() and "\r" not in nom_affiche()
    assert "\n" not in expediteur() and "\r" not in expediteur()
    _compte("p@example.org", Role.COPROPRIETAIRE)
    client.post("/compte/password/reset/", {"email": "p@example.org"})
    (message,) = mail.outbox
    assert "Les Tilleuls (Exemple ville)" in message.subject


# Encoded-word RFC 2047 dans le nom (audit sécurité, lot 3, F1) : texte ASCII
# imprimable, il passait UNE_LIGNE, puis le backend SMTP le décodait en saut
# de ligne dans sanitize_address ⇒ ValueError sur tout mail de l'instance.
@pytest.mark.parametrize("nom", ["=?utf-8?b?Cg==?=", "Les =?utf-8?q?a=0Ab?= Tilleuls", "=?UTF-8?B?DQo=?="])
def test_encoded_word_dans_le_nom_n_empeche_aucun_envoi(nom, settings):
    settings.DEFAULT_FROM_EMAIL = "envoi@example.org"
    _identite(nom=nom)
    adresse = sanitize_address(expediteur(), "utf-8")
    nom_decode, _ = parseaddr(str(make_header(decode_header(adresse))))
    assert "\n" not in nom_decode and "\r" not in nom_decode
    assert adresse.endswith("<envoi@example.org>")
