"""Écran « Membres » : inviter, renvoyer, annuler, retirer, et qui le peut."""

import re
from datetime import timedelta
from smtplib import SMTPException
from unittest import mock

import pytest
from allauth.mfa.models import Authenticator
from django.contrib.auth import get_user_model
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from acces import membres
from acces.models import Affectation, Invitation, Role
from audit.models import Action, JournalAudit
from copro.models import Batiment

pytestmark = pytest.mark.django_db

LISTE = "/membres/"
INVITER = "/membres/inviter/"


def _compte(email, role=None, batiment=None):
    utilisateur = get_user_model().objects.create_user(username=email, email=email, password="x")
    if role:
        Affectation.objects.create(utilisateur=utilisateur, role=role, batiment=batiment)
    Authenticator.objects.create(user=utilisateur, type=Authenticator.Type.TOTP, data={"secret": "x"})
    return utilisateur


@pytest.fixture
def president(client):
    utilisateur = _compte("president@example.org", Role.PRESIDENT)
    client.force_login(utilisateur)
    return utilisateur


def _inviter(client, email="membre@example.org", role=Role.MEMBRE_CS, batiment=""):
    return client.post(INVITER, {"email": email, "role": role, "batiment": batiment})


def _chemin(message):
    return re.search(r"https?://[^/]+(/invitation/\S+)", message.body).group(1)


def _actions():
    return list(JournalAudit.objects.order_by("pk").values_list("action", flat=True))


# Droits
@pytest.mark.parametrize("role", list(Role))
def test_qui_voit_l_ecran_et_qui_invite(client, role):
    attendu = {
        Role.ADMIN: (200, 200),
        Role.PRESIDENT: (200, 200),
        Role.SYNDIC_NON_PRO: (200, 403),
    }.get(role, (403, 403))
    client.force_login(_compte(f"{role}@example.org", role))
    assert (client.get(LISTE).status_code, client.get(INVITER).status_code) == attendu


def test_syndic_non_pro_ne_donne_ni_ne_retire_aucun_acces(client):
    membre = _compte("m@example.org", Role.MEMBRE_CS).affectations.get()
    invitation, _ = Invitation.creer("i@example.org", Role.MEMBRE_CS)
    client.force_login(_compte("syndic@example.org", Role.SYNDIC_NON_PRO))
    assert _inviter(client, "syndic@example.org").status_code == 403
    assert client.post(reverse("membres:retirer", args=[membre.pk])).status_code == 403
    assert client.post(reverse("membres:renvoyer", args=[invitation.pk])).status_code == 403
    assert client.post(reverse("membres:annuler", args=[invitation.pk])).status_code == 403
    assert mail.outbox == [] and Affectation.objects.filter(pk=membre.pk).exists()
    page = client.get(LISTE).content.decode()
    assert "m@example.org" in page and "Retirer" not in page and "Inviter" not in page


def test_president_d_un_batiment_ne_gere_pas_les_acces(client):
    batiment = Batiment.objects.create(nom="A")
    client.force_login(_compte("pa@example.org", Role.PRESIDENT, batiment))
    assert client.get(LISTE).status_code == 403
    assert _inviter(client, role=Role.PRESIDENT).status_code == 403
    assert not Invitation.objects.exists()


@pytest.mark.parametrize("cumul", [Role.SYNDIC_NON_PRO, Role.MEMBRE_CS])
def test_president_d_un_batiment_avec_un_autre_role_n_invite_pas(client, cumul):
    utilisateur = _compte("cumul@example.org", cumul)
    Affectation.objects.create(
        utilisateur=utilisateur, role=Role.PRESIDENT, batiment=Batiment.objects.create(nom="A")
    )
    client.force_login(utilisateur)
    assert _inviter(client).status_code == 403


@pytest.mark.parametrize("role", [Role.ADMIN, Role.SYNDIC, Role.COPROPRIETAIRE, "inconnu"])
def test_role_hors_table_ne_s_invite_pas(client, president, role):
    assert _inviter(client, role=role).status_code == 400
    assert not Invitation.objects.exists() and mail.outbox == []


def test_acces_admin_technique_intouchable(client, president):
    admin = _compte("admin@example.org", Role.ADMIN).affectations.get()
    assert client.post(reverse("membres:retirer", args=[admin.pk])).status_code == 404
    invitation, _ = Invitation.creer("a2@example.org", Role.ADMIN)
    assert client.post(reverse("membres:annuler", args=[invitation.pk])).status_code == 404
    assert Affectation.objects.filter(pk=admin.pk).exists()


# Inviter
def test_parcours_complet_de_l_invitation(client, president, settings):
    settings.URL_PUBLIQUE = "https://copro.example.org"
    assert _inviter(client, " Membre@example.org ").status_code == 302
    assert mail.outbox[0].to == ["membre@example.org"]
    assert "https://copro.example.org/invitation/" in mail.outbox[0].body
    assert Invitation.objects.get().creee_par == president
    assert "membre@example.org" in client.get(LISTE).content.decode()
    client.logout()
    mdp = "un-mot-de-passe-solide-2026"
    assert client.post(_chemin(mail.outbox[0]), {"mot_de_passe": mdp, "confirmation": mdp}).status_code == 302
    membre = get_user_model().objects.get(email="membre@example.org")
    assert [a.role for a in membre.affectations.all()] == [Role.MEMBRE_CS]


def test_invitation_limitee_a_un_batiment(client, president):
    batiment = Batiment.objects.create(nom="B")
    _inviter(client, batiment=batiment.pk)
    assert Invitation.objects.get().batiment == batiment


def test_acces_deja_ouvert_refuse(client, president):
    _compte("deja@example.org", Role.MEMBRE_CS)
    reponse = _inviter(client, "DEJA@example.org")
    assert reponse.status_code == 400 and "déjà cet accès" in reponse.content.decode()
    assert mail.outbox == []


def test_adresse_invalide_refusee(client, president):
    assert _inviter(client, "pas une adresse").status_code == 400
    assert _inviter(client, "x@example.org\nBcc: y@example.org").status_code == 400
    assert mail.outbox == []


def test_relais_en_panne_n_enregistre_rien_et_garde_l_ancien_lien(client, president):
    _inviter(client)
    ancien = _chemin(mail.outbox[0])
    invitation = Invitation.objects.get()
    with mock.patch("acces.membres.send_mail", side_effect=SMTPException("panne")):
        reponse = client.post(reverse("membres:renvoyer", args=[invitation.pk]), follow=True)
        assert _inviter(client, "autre@example.org").status_code == 200
    assert "aucune invitation" in reponse.content.decode()
    assert Invitation.objects.count() == 1
    client.logout()
    assert client.get(ancien).status_code == 200


# Renvoyer, annuler
def test_renvoyer_coupe_l_ancien_lien(client, president):
    _inviter(client)
    client.post(reverse("membres:renvoyer", args=[Invitation.objects.get().pk]))
    client.logout()
    assert client.get(_chemin(mail.outbox[0])).status_code == 404
    assert client.get(_chemin(mail.outbox[1])).status_code == 200


def test_annuler_coupe_le_lien_et_se_journalise(client, president):
    _inviter(client)
    client.post(reverse("membres:annuler", args=[Invitation.objects.get().pk]))
    assert Action.INVITATION_ANNULEE in _actions()
    client.logout()
    assert client.get(_chemin(mail.outbox[0])).status_code == 404


def test_invitation_utilisee_ou_expiree_introuvable(client, president):
    utilisee, _ = Invitation.creer("u@example.org", Role.MEMBRE_CS)
    Invitation.objects.filter(pk=utilisee.pk).update(utilisee_le=timezone.now())
    expiree, _ = Invitation.creer("e@example.org", Role.MEMBRE_CS)
    Invitation.objects.filter(pk=expiree.pk).update(expire_le=timezone.now() - timedelta(seconds=1))
    for invitation in (utilisee, expiree):
        assert client.post(reverse("membres:renvoyer", args=[invitation.pk])).status_code == 404
    assert mail.outbox == []


@pytest.mark.parametrize("vue", ["renvoyer", "annuler"])
def test_un_lien_ne_suffit_pas_a_agir(client, president, vue):
    invitation, _ = Invitation.creer("i@example.org", Role.MEMBRE_CS)
    assert client.get(reverse(f"membres:{vue}", args=[invitation.pk])).status_code == 405


# Retirer
def test_retirer_coupe_l_acces_d_une_session_ouverte(client, client_membre, president):
    affectation = Affectation.objects.get(role=Role.MEMBRE_CS)
    assert client_membre.get("/incidents/").status_code == 200
    url = reverse("membres:retirer", args=[affectation.pk])
    assert client.get(url).status_code == 200
    assert client_membre.get("/incidents/").status_code == 200, "la page de confirmation ne retire rien"
    assert client.post(url).status_code == 302
    assert client_membre.get("/incidents/").status_code == 403
    assert Action.ACCES_RETIRE in _actions()


@pytest.fixture
def client_membre():
    from django.test import Client

    navigateur = Client()
    navigateur.force_login(_compte("membre@example.org", Role.MEMBRE_CS))
    return navigateur


def test_retirer_coupe_aussi_un_lien_en_attente(client, president):
    """Lien envoyé avant que l'accès soit donné autrement : il le rendrait."""
    membre = _compte("m@example.org", Role.MEMBRE_CS)
    _, jeton = Invitation.creer("m@example.org", Role.MEMBRE_CS)
    client.post(reverse("membres:retirer", args=[membre.affectations.get().pk]))
    assert Invitation.valide(jeton) is None


def test_reinviter_apres_retrait(client, president):
    membre = _compte("m@example.org", Role.MEMBRE_CS)
    client.post(reverse("membres:retirer", args=[membre.affectations.get().pk]))
    assert _inviter(client, "m@example.org").status_code == 302
    client.force_login(membre)
    client.post(_chemin(mail.outbox[0]))
    assert membre.affectations.count() == 1


def test_dernier_president_ne_se_retire_pas(client, president):
    batiment = Batiment.objects.create(nom="A")
    _compte("pa@example.org", Role.PRESIDENT, batiment)
    inactif = _compte("ancien@example.org", Role.PRESIDENT)
    get_user_model().objects.filter(pk=inactif.pk).update(is_active=False)
    affectation = president.affectations.get()
    page = client.post(reverse("membres:retirer", args=[affectation.pk]), follow=True).content.decode()
    assert "seul président" in page
    assert president.affectations.exists()


def test_president_passe_la_main_puis_se_retire(client, president):
    _compte("successeur@example.org", Role.PRESIDENT)
    reponse = client.post(reverse("membres:retirer", args=[president.affectations.get().pk]))
    assert reponse["Location"] == "/"
    assert client.get(LISTE).status_code == 403


@pytest.mark.parametrize("compte_existant", [False, True])
def test_annulation_pendant_l_acceptation_gagne(client, compte_existant):
    """L'annulation passe entre la lecture du lien et le verrou : le lien relu
    sous verrou ne donne plus rien."""
    invitation, jeton = Invitation.creer("invite@example.org", Role.PRESIDENT)
    if compte_existant:
        client.force_login(_compte("invite@example.org"))
    lire = Invitation.valide

    def lire_puis_annuler(jeton):
        lue = lire(jeton)
        membres.annuler(lue, None)
        return lue

    mdp = "Un mot de passe solide 2026"
    with mock.patch.object(Invitation, "valide", lire_puis_annuler):
        reponse = client.post(
            reverse("accepter_invitation", args=[jeton]), {"mot_de_passe": mdp, "confirmation": mdp}
        )
    assert reponse.status_code == 404
    assert not Affectation.objects.exists()
    assert get_user_model().objects.count() == int(compte_existant)
