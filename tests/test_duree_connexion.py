"""Durée de connexion : 30 jours par appareil, case déjà cochée ; décochée, la
session finit avec le navigateur (ordinateur partagé)."""

import re

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
from allauth.mfa.totp.internal.auth import TOTP
from django.conf import settings
from django.urls import reverse

from acces.models import Role
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db

MOT_DE_PASSE = "Mdp-demo-123456"
TRENTE_JOURS = 30 * 24 * 3600


@pytest.fixture
def compte():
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


def _connecter(client, compte, **champs):
    """Mot de passe puis second facteur : la durée choisie doit survivre aux deux étapes."""
    code = RecoveryCodes(compte.authenticator_set.get(type="recovery_codes")).get_unused_codes()[0]
    client.post(reverse("account_login"), {"login": compte.email, "password": MOT_DE_PASSE} | champs)
    client.post(reverse("mfa_authenticate"), {"code": code})
    assert client.session["_auth_user_id"] == str(compte.pk)
    return client.cookies[settings.SESSION_COOKIE_NAME]


def test_case_deja_cochee_et_duree_annoncee(client):
    page = client.get(reverse("account_login")).content.decode()
    case = re.search(r'<input[^>]*name="remember"[^>]*>', page).group()
    assert "checked" in case
    assert "Rester connecté 30 jours sur cet appareil" in page


def test_connexion_valable_30_jours(client, compte):
    assert _connecter(client, compte, remember="on")["max-age"] == TRENTE_JOURS
    assert client.session.get_expiry_age() == TRENTE_JOURS


def test_case_decochee_la_session_finit_avec_le_navigateur(client, compte):
    assert _connecter(client, compte)["max-age"] == ""
    assert client.session.get_expire_at_browser_close()


def test_case_decochee_le_reste_apres_une_erreur(client, compte):
    page = client.post(reverse("account_login"), {"login": compte.email, "password": "faux"}).content.decode()
    assert "checked" not in re.search(r'<input[^>]*name="remember"[^>]*>', page).group()
