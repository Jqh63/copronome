"""Agenda : droits et périmètre, lien iCal (jeton haché, révocation, compte
désactivé ou sans second facteur), format iCalendar."""

import datetime

import pytest
from allauth.mfa.models import Authenticator
from django.contrib.auth.hashers import PBKDF2PasswordHasher
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from acces.models import Role, empreinte
from agenda.ical import _plier, calendrier
from agenda.models import Evenement, JetonAgenda
from copro.models import Batiment
from echeances.models import Echeance
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo():
    call_command("charger_demo")


def _evenement(titre="Réunion du CS", batiment=None, dans_jours=3):
    return Evenement.objects.create(
        titre=titre, debut=timezone.now() + datetime.timedelta(days=dans_jours), batiment=batiment
    )


def _flux(client, jeton):
    return client.get(reverse("agenda:ical", args=[jeton]))


ATTENDU = {
    Role.ADMIN: (200, 403),
    Role.PRESIDENT: (200, 302),
    Role.AGENT: (200, 302),
    Role.MEMBRE_CS: (200, 302),
    Role.CONTROLEUR: (403, 403),
    Role.SYNDIC_NON_PRO: (200, 302),
    Role.SYNDIC: (403, 403),
    Role.COPROPRIETAIRE: (403, 403),
}


@pytest.mark.parametrize("role", list(Role))
def test_matrice_role_agenda(client, demo, role):
    assert set(ATTENDU) == set(Role), "chaque rôle doit avoir son attendu"
    client.force_login(_compte(f"{role}@example.org", role))
    lecture, ecriture = ATTENDU[role]
    assert client.get(reverse("agenda:liste")).status_code == lecture
    debut = (timezone.localtime() + datetime.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    assert client.post(reverse("agenda:creer"), {"titre": "AG", "debut": debut}).status_code == ecriture


def test_perimetre_batiment(client, demo):
    a, b = Batiment.objects.get(nom="Bâtiment A"), Batiment.objects.get(nom="Bâtiment B")
    ev_a, ev_b, commun = _evenement("A", a), _evenement("B", b), _evenement("Commun")
    client.force_login(_compte("cs-a@example.org", Role.MEMBRE_CS, batiment=a))
    assert set(client.get(reverse("agenda:liste")).context["evenements"]) == {ev_a, commun}
    assert client.get(reverse("agenda:modifier", args=[ev_b.pk])).status_code == 403


def test_lien_ical_hache_affiche_une_fois_et_flux_filtre(client, demo):
    a, b = Batiment.objects.get(nom="Bâtiment A"), Batiment.objects.get(nom="Bâtiment B")
    _evenement("Visite ascenseur A", a)
    _evenement("Visite ascenseur B", b)
    Echeance.objects.create(
        titre="Contrat d'entretien", type=Echeance.Type.CONTRAT, prochaine_le=timezone.localdate(), batiment=a
    )
    membre = _compte("cs-a@example.org", Role.MEMBRE_CS, batiment=a)
    client.force_login(membre)
    page = client.post(reverse("agenda:lien_ical"))
    jeton = page.context["lien"].rstrip("/").rsplit("/", 1)[1]
    assert JetonAgenda.objects.get().empreinte_jeton == empreinte(jeton)
    assert jeton not in JetonAgenda.objects.get().empreinte_jeton
    client.logout()
    reponse = _flux(client, jeton)
    assert reponse.status_code == 200
    assert reponse["Content-Type"] == "text/calendar; charset=utf-8"
    assert reponse["Cache-Control"] == "private, no-store"
    corps = reponse.content.decode()
    assert "Visite ascenseur A" in corps and "Visite ascenseur B" not in corps
    assert "SUMMARY:Échéance : Contrat d'entretien" in corps
    assert corps.startswith("BEGIN:VCALENDAR\r\n") and corps.endswith("END:VCALENDAR\r\n")


def test_nouveau_lien_revoque_l_ancien_et_suppression(client, demo):
    membre = _compte("cs@example.org", Role.MEMBRE_CS)
    ancien = JetonAgenda.generer(membre)
    nouveau = JetonAgenda.generer(membre)
    assert _flux(client, ancien).status_code == 404
    assert _flux(client, nouveau).status_code == 200
    client.force_login(membre)
    client.post(reverse("agenda:lien_ical"), {"revoquer": "1"})
    client.logout()
    assert _flux(client, nouveau).status_code == 404


def test_jeton_inconnu(client):
    assert _flux(client, "inconnu").status_code == 404


def test_compte_desactive_ou_sans_second_facteur(client, demo):
    membre = _compte("cs@example.org", Role.MEMBRE_CS)
    jeton = JetonAgenda.generer(membre)
    Authenticator.objects.filter(user=membre).delete()
    assert _flux(client, jeton).status_code == 404
    Authenticator.objects.create(user=membre, type=Authenticator.Type.TOTP, data={"secret": "x"})
    # Le second facteur supprimé a révoqué le lien : le réenrôlement ne le
    # ressuscite pas, il faut en générer un nouveau.
    assert _flux(client, jeton).status_code == 404
    jeton = JetonAgenda.generer(membre)
    assert _flux(client, jeton).status_code == 200
    membre.is_active = False
    membre.save()
    assert _flux(client, jeton).status_code == 404


def test_flux_d_un_role_sans_droit_est_vide(client, demo):
    _evenement("Réunion")
    jeton = JetonAgenda.generer(_compte("syndic@example.org", Role.SYNDIC))
    corps = _flux(client, jeton).content.decode()
    assert "BEGIN:VEVENT" not in corps


def test_fin_avant_debut_refusee(client, demo):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    reponse = client.post(
        reverse("agenda:creer"), {"titre": "x", "debut": "2027-01-02T10:00", "fin": "2027-01-02T09:00"}
    )
    assert reponse.status_code == 400 and not Evenement.objects.exists()


def test_format_icalendar_echappement_et_pliage():
    corps = calendrier(
        "Copronome",
        [
            {
                "uid": "x@copronome",
                "titre": "AG; budget, travaux\\n",
                "debut": datetime.datetime(2027, 3, 1, 18, 30, tzinfo=datetime.UTC),
                "description": "ligne 1\nligne 2",
                "annule": True,
            },
            {"uid": "y@copronome", "titre": "Échéance", "debut": datetime.date(2027, 3, 31)},
        ],
    )
    assert "SUMMARY:AG\\; budget\\, travaux\\\\n\r\n" in corps
    assert "DESCRIPTION:ligne 1\\nligne 2\r\n" in corps
    assert "DTSTART:20270301T183000Z\r\n" in corps and "STATUS:CANCELLED\r\n" in corps
    assert "DTSTART;VALUE=DATE:20270331\r\nDTEND;VALUE=DATE:20270401\r\n" in corps
    longue = "SUMMARY:" + "é" * 100
    pliee = _plier(longue)
    assert all(len(ligne.encode()) <= 75 for ligne in pliee.split("\r\n"))
    assert pliee.replace("\r\n ", "") == longue


# Un retour chariot seul ou un autre caractère de contrôle dans un texte saisi
# ne doit pas casser la ligne iCalendar : RFC 5545 § 3.3.11 interdit les
# caractères CONTROL dans TEXT (scan de sécurité, 2026-12-02).
def test_icalendar_neutralise_les_caracteres_de_controle():
    titre = "Réunion\rEND:VEVENT\rBEGIN:VEVENT\x0bSTATUS:CANCELLED\u2028X\x85Y\x7f"
    corps = calendrier(
        "Copronome", [{"uid": "x@copronome", "titre": titre, "debut": datetime.date(2027, 3, 31)}]
    )
    ligne = next(ligne for ligne in corps.split("\r\n") if ligne.startswith("SUMMARY:"))
    assert ligne == "SUMMARY:Réunion\\nEND:VEVENT\\nBEGIN:VEVENTSTATUS:CANCELLED\\nX\\nY"
    assert not any(c in corps.replace("\r\n", "") for c in "\r\n\x0b\x7f\x85\u2028")


# Le lien iCal tombe quand le compte est repris : un lien créé pendant une
# session volée ne survit pas au changement de mot de passe, à sa
# réinitialisation ni au retrait du second facteur (scan de sécurité, 2026-12-02).
def test_lien_ical_revoque_au_changement_de_mot_de_passe(client):
    compte = _compte("cs@example.org", Role.MEMBRE_CS)
    client.force_login(compte)
    JetonAgenda.generer(compte)
    reponse = client.post(
        reverse("account_change_password"),
        {
            "oldpassword": "x",
            "password1": "Un-mot-de-passe-solide-42",
            "password2": "Un-mot-de-passe-solide-42",
        },
    )
    assert reponse.status_code == 302
    assert not JetonAgenda.objects.filter(utilisateur=compte).exists()


@pytest.mark.parametrize("signal", ["password_reset", "authenticator_removed"])
def test_lien_ical_revoque_a_la_reprise_du_compte(signal):
    from allauth.account import signals as compte_signaux
    from allauth.mfa import signals as mfa_signaux

    compte = _compte("cs@example.org", Role.MEMBRE_CS)
    JetonAgenda.generer(compte)
    if signal == "password_reset":
        compte_signaux.password_reset.send(sender=type(compte), request=None, user=compte)
    else:
        authenticator = Authenticator.objects.get(user=compte)
        mfa_signaux.authenticator_removed.send(
            sender=Authenticator, request=None, user=compte, authenticator=authenticator
        )
    assert not JetonAgenda.objects.filter(utilisateur=compte).exists()


# Reprise du compte hors allauth (audit sécurité, lot 2, C8) : mot de passe
# changé dans l'admin Django ou par `manage.py changepassword`, second
# facteur supprimé dans l'admin. Aucun n'émet de signal allauth.
def test_lien_ical_revoque_par_tout_changement_de_mot_de_passe():
    compte = _compte("cs@example.org", Role.MEMBRE_CS)
    JetonAgenda.generer(compte)
    compte.set_password("Un-autre-mot-de-passe-42")
    compte.save()
    assert not JetonAgenda.objects.filter(utilisateur=compte).exists()


def test_lien_ical_revoque_a_la_suppression_du_second_facteur():
    compte = _compte("cs@example.org", Role.MEMBRE_CS)
    JetonAgenda.generer(compte)
    Authenticator.objects.filter(user=compte).delete()
    assert not JetonAgenda.objects.filter(utilisateur=compte).exists()


def test_lien_ical_garde_quand_le_mot_de_passe_ne_change_pas(client):
    compte = _compte("cs@example.org", Role.MEMBRE_CS)
    JetonAgenda.generer(compte)
    compte.first_name = "Camille"
    compte.save()
    client.force_login(compte)  # met à jour last_login
    assert JetonAgenda.objects.filter(utilisateur=compte).exists()


class _HachageAncien(PBKDF2PasswordHasher):
    iterations = 1000


class _HachageNouveau(PBKDF2PasswordHasher):
    iterations = 2000


# Panel sur le lot 2, point (4) : Django réécrit le hash au login quand son
# algorithme évolue (itérations PBKDF2 relevées à chaque version majeure).
# Le mot de passe n'a pas changé : le lien iCal doit survivre, sinon tous les
# agendas abonnés cessent de se mettre à jour, sans prévenir, après la montée.
def test_lien_ical_garde_quand_seul_le_hash_est_reecrit():
    with override_settings(PASSWORD_HASHERS=[f"{__name__}._HachageAncien"]):
        compte = _compte("cs@example.org", Role.MEMBRE_CS)
        compte.set_password("Mot-de-passe-42")
        compte.save()
        JetonAgenda.generer(compte)
    with override_settings(PASSWORD_HASHERS=[f"{__name__}._HachageNouveau"]):
        avant = compte.password
        assert compte.check_password("Mot-de-passe-42")  # réécrit le hash
        compte.refresh_from_db()
        assert compte.password != avant
    assert JetonAgenda.objects.filter(utilisateur=compte).exists()


def test_flux_ical_survit_a_une_echeance_en_fin_de_calendrier():
    """Une échéance déjà stockée au 31/12/9999 ne fait plus tomber le flux."""
    texte = calendrier("Copro", [{"uid": "x", "titre": "Fin", "debut": datetime.date.max}])
    assert "DTSTART;VALUE=DATE:99991231" in texte


# Dates hors bornes (audit sécurité, lot 2, panel) : comme pour les échéances,
# un événement à l'an 1 faisait tomber le flux iCal de tous ses abonnés
# (OverflowError à la conversion en UTC).
@pytest.mark.parametrize(
    "debut,fin",
    [
        ("0001-01-01T00:00", ""),
        ("1899-12-31T23:59", ""),
        ("3000-01-01T00:00", ""),
        ("9999-12-31T23:59", ""),
        ("2027-01-02T10:00", "3000-01-01T00:00"),
        ("2027-01-02T10:00", "9999-12-31T23:59"),
    ],
)
def test_date_d_evenement_hors_bornes_refusee(client, demo, debut, fin):
    client.force_login(_compte("cs@example.org", Role.MEMBRE_CS))
    reponse = client.post(reverse("agenda:creer"), {"titre": "X", "debut": debut, "fin": fin})
    assert reponse.status_code == 400
    assert not Evenement.objects.exists()


def test_flux_ical_survit_aux_bornes_acceptees(client, demo):
    compte = _compte("cs@example.org", Role.MEMBRE_CS)
    client.force_login(compte)
    for debut, fin in [("1900-01-01T00:00", "1900-01-01T01:00"), ("2999-12-31T00:00", "2999-12-31T23:59")]:
        reponse = client.post(reverse("agenda:creer"), {"titre": "Borne", "debut": debut, "fin": fin})
        assert reponse.status_code == 302
    assert Evenement.objects.count() == 2
    # Le flux ne sert que le récent et l'à-venir : la borne haute y figure.
    corps = _flux(client, JetonAgenda.generer(compte)).content.decode()
    assert "DTSTART:29991230T230000Z" in corps and "DTEND:29991231T225900Z" in corps


def test_creation_et_revocation_du_lien_ical_journalisees(client, demo):
    from audit.models import Action, JournalAudit

    membre = _compte("cs@example.org", Role.MEMBRE_CS)
    client.force_login(membre)
    page = client.post(reverse("agenda:lien_ical"))
    jeton = page.context["lien"].rstrip("/").rsplit("/", 1)[1]
    creation = JournalAudit.objects.get(action=Action.LIEN_ICAL_CREE)
    assert creation.acteur == membre
    assert jeton not in str(creation.detail) and jeton not in creation.objet_libelle
    client.post(reverse("agenda:lien_ical"), {"revoquer": "1"})
    assert JournalAudit.objects.get(action=Action.LIEN_ICAL_REVOQUE).acteur == membre
    # Révoquer sans lien n'écrit rien : le journal ne garde que ce qui s'est passé.
    client.post(reverse("agenda:lien_ical"), {"revoquer": "1"})
    assert JournalAudit.objects.filter(action=Action.LIEN_ICAL_REVOQUE).count() == 1
