"""Retouches d'interface du 2026-12-31 (panel) : boutons et vocabulaire des
pages de compte, téléphone perdu, clôture d'un problème, action risquée."""

import gettext
import re

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
from allauth.mfa.totp.internal.auth import TOTP
from django.conf import settings
from django.core.management import call_command
from django.urls import reverse

from acces.models import Role
from copro.models import Lot
from incidents.models import Incident, Statut
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db

MOT_DE_PASSE = "Mdp-demo-123456"


@pytest.fixture
def compte():
    call_command("charger_demo", "--activite")
    compte = _compte("president@example.org", Role.PRESIDENT)
    compte.set_password(MOT_DE_PASSE)
    compte.save()
    EmailAddress.objects.update_or_create(
        user=compte, email=compte.email, defaults={"verified": True, "primary": True}
    )
    compte.authenticator_set.all().delete()
    TOTP.activate(compte, "JBSWY3DPEHPK3PXP")
    RecoveryCodes.activate(compte)
    return compte


def _boutons(page):
    """{texte: classes} des boutons et liens-boutons du contenu."""
    contenu = page.split('<main id="contenu">')[1].split("</main>")[0]
    trouves = re.findall(
        r'<(?:a|button)\b[^>]*class="(bouton[^"]*)"[^>]*>(.*?)</(?:a|button)>', contenu, re.S
    )
    return {" ".join(texte.split()): classes for classes, texte in trouves}


def test_second_facteur_actions_en_boutons(client, compte):
    client.force_login(compte)
    boutons = _boutons(client.get(reverse("mfa_index")).content.decode())
    assert boutons["Ajouter"] == "bouton"
    assert boutons["Désactiver"] == boutons["Générer"] == "bouton second"


def test_saisie_du_code_une_seule_action_principale_et_telephone_perdu(client, compte):
    page = client.post(
        reverse("account_login"), {"login": compte.email, "password": MOT_DE_PASSE}, follow=True
    ).content.decode()
    boutons = _boutons(page)
    assert boutons["Connexion"] == "bouton"
    assert boutons["Utiliser ma clé d'accès"] == boutons["Annuler"] == "bouton second"
    assert "Téléphone perdu ?" in page and "codes de secours" in page
    assert "Se connecter</a>" not in page


def test_un_code_de_secours_ouvre_bien_la_session(client, compte):
    """L'écran le promet : le même champ accepte un code de secours."""
    code = RecoveryCodes(compte.authenticator_set.get(type="recovery_codes")).get_unused_codes()[0]
    client.post(reverse("account_login"), {"login": compte.email, "password": MOT_DE_PASSE})
    client.post(reverse("mfa_authenticate"), {"code": code})
    assert client.get(reverse("incidents:liste")).status_code == 200


def test_bouton_se_connecter_garde_hors_de_la_connexion(client):
    assert "Se connecter</a>" in client.get(reverse("account_reset_password")).content.decode()
    assert "Se connecter</a>" not in client.get(reverse("account_login")).content.decode()


def test_vocabulaire_unique_des_pages_de_compte(client, compte):
    client.force_login(compte)
    noms = ["account_email", "mfa_index", "mfa_list_webauthn", "account_reauthenticate"]
    pages = [client.get(reverse(nom)).content.decode() for nom in noms]
    pages.append(client.get("/compte/reauthenticate/code/", follow=True).content.decode())
    assert "Envoyer le code à" in pages[-1]
    for page in pages:
        texte = re.sub(r"<[^>]+>", " ", page)
        for mot in ("clé de sécurité", "clés de sécurité", "clé secrète", "récupération", "Recipient"):
            assert mot.lower() not in texte.lower(), mot
        assert "Courriel" not in texte and "e-mail" not in texte


def test_vocabulaire_compile_a_jour():
    """Le .mo versionné dit la même chose que le .po."""
    dossier = settings.BASE_DIR / "copronome/locale/fr/LC_MESSAGES"
    source = (dossier / "django.po").read_text()
    with (dossier / "django.mo").open("rb") as fichier:
        catalogue = gettext.GNUTranslations(fichier)._catalog
    attendus = {m.replace('\\"', '"') for m in re.findall(r'^msgstr(?:\[\d\])? "(.+)"$', source, re.M)}
    assert attendus and attendus == {v for k, v in catalogue.items() if k}


def test_problemes_regles_sous_les_problemes_ouverts(client, compte):
    client.force_login(compte)
    Incident.objects.filter(pk=Incident.objects.first().pk).update(statut=Statut.RESOLU)
    regles = [
        i.statut in (Statut.RESOLU, Statut.CLOS)
        for i in client.get(reverse("incidents:liste")).context["incidents"]
    ]
    assert True in regles and False in regles
    assert regles == sorted(regles)


def test_annuler_le_dernier_changement_apres_le_formulaire(client, compte):
    """Placé avant, il se lisait « annuler ma saisie » et défaisait une vente."""
    client.force_login(compte)
    lot = Lot.objects.get(numero="A01")
    page = client.get(reverse("proprietaires:changer", args=[lot.pk])).content.decode()
    assert page.index("Abandonner") < page.index("Annuler le dernier changement")
