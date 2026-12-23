"""Changements sensibles du compte : le titulaire est prévenu par mail, et
changer l'adresse redemande le mot de passe (session ouverte ou volée).
Compte sans second facteur : avec, allauth refuse déjà toute autre adresse."""

from unittest import mock

import pytest
from allauth.account.models import EmailAddress
from django.core import mail

from acces.models import Role
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db
ANCIEN = "ancien-mot-de-passe-long"
NOUVEAU = "nouveau-mot-de-passe-long"


@pytest.fixture
def titulaire():
    utilisateur = _compte("p@example.org", Role.COPROPRIETAIRE, mfa=False)
    utilisateur.set_password(ANCIEN)
    utilisateur.save()
    EmailAddress.objects.get_or_create(
        user=utilisateur, email="p@example.org", defaults={"verified": True, "primary": True}
    )
    return utilisateur


def _changer_mot_de_passe(client):
    return client.post(
        "/compte/password/change/", {"oldpassword": ANCIEN, "password1": NOUVEAU, "password2": NOUVEAU}
    )


def test_mot_de_passe_change_previent_le_titulaire(client, titulaire):
    client.force_login(titulaire)
    assert _changer_mot_de_passe(client).status_code == 302
    titulaire.refresh_from_db()
    assert titulaire.check_password(NOUVEAU)
    (message,) = mail.outbox
    assert message.to == ["p@example.org"]
    assert "mot de passe" in message.body and "You are receiving" not in message.body


def test_relais_en_panne_n_empeche_pas_le_changement(client, titulaire):
    client.force_login(titulaire)
    with mock.patch("acces.adapter.AdaptateurCompte.send_mail", side_effect=OSError("relais injoignable")):
        assert _changer_mot_de_passe(client).status_code == 302
    titulaire.refresh_from_db()
    assert titulaire.check_password(NOUVEAU)


def test_ajouter_une_adresse_redemande_le_mot_de_passe(client, titulaire):
    client.force_login(titulaire)
    envoi = {"action_add": "", "email": "intrus@example.org"}
    reponse = client.post("/compte/email/", envoi)
    assert reponse.status_code == 302 and reponse.url.startswith("/compte/reauthenticate/")
    assert not EmailAddress.objects.filter(email="intrus@example.org").exists()
    # Contrôle positif : après confirmation, le titulaire peut le faire.
    client.post("/compte/reauthenticate/", {"password": ANCIEN})
    client.post("/compte/email/", envoi)
    assert EmailAddress.objects.filter(email="intrus@example.org").exists()
