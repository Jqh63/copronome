"""Écrans d'un copropriétaire : signalements, invitation depuis sa fiche, purge."""

import datetime
import re
from unittest import mock

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from acces.models import Affectation, Invitation, Role
from audit.models import JournalAudit
from copro.models import Batiment, Detention, PartieCommune, Personne
from copro.purge import purger
from incidents import views_signalements
from incidents.models import Evenement, Incident, Statut, journaliser
from tests.test_acces import _compte
from tests.test_droits_coproprietaire import coproprietaire
from tests.test_photo_probleme import JPEG_GPS

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


LISTE = reverse("signalements:liste")
CREER = reverse("signalements:creer")
MDP = "un-mot-de-passe-solide-2026"


@pytest.fixture
def copro(client):
    compte = coproprietaire()
    client.force_login(compte)
    return compte


def _signaler(client, titre="Fuite au plafond", **champs):
    return client.post(CREER, {"titre": titre, "priorite": "normale"} | champs)


# Accueil et signalements
def test_accueil_ne_montre_que_ses_rubriques(client, copro):
    page = client.get(reverse("accueil")).content.decode()
    for visible in ("Signaler un problème", "Mes signalements", "Documents", "Carnet d&#x27;entretien"):
        assert visible in page, visible
    for cache in ("Problèmes en cours", "À venir", "Propriétaires", "Membres", "Agenda"):
        assert cache not in page, cache
    assert "Déposer un document" not in client.get(reverse("documents:liste")).content.decode()


def test_signaler_previent_le_conseil(client, copro, django_capture_on_commit_callbacks):
    _compte("cs@example.org", Role.MEMBRE_CS)
    with django_capture_on_commit_callbacks(execute=True):
        reponse = _signaler(client, photo=SimpleUploadedFile("p.jpg", JPEG_GPS, "image/jpeg"))
    incident = Incident.objects.get()
    assert reponse["Location"] == reverse("signalements:detail", args=[incident.pk])
    assert incident.signale_par == copro
    assert [m.to for m in mail.outbox] == [["cs@example.org"]]
    assert "copro@example.org" not in mail.outbox[0].body
    fiche = client.get(reponse["Location"]).content.decode()
    photo = reverse("signalements:photo", args=[incident.pk])
    assert photo in fiche and client.get(photo).status_code == 200
    assert "Fuite au plafond" in client.get(LISTE).content.decode()


def test_titre_vide_refuse(client, copro):
    assert _signaler(client, titre="").status_code == 400
    assert not Incident.objects.exists()


def test_formulaire_sans_les_lots_ni_l_entreprise(client, copro):
    champs = client.get(CREER).context["form"].fields
    assert "lot" not in champs and "prestataire" not in champs
    lot = Detention.objects.get().lot
    _signaler(client, lot=lot.pk, prestataire="Forcé")
    incident = Incident.objects.get()
    assert incident.lot is None and incident.prestataire == ""


def test_le_suivi_interne_ne_sort_pas(client, copro):
    _signaler(client)
    incident = Incident.objects.get()
    cs = _compte("cs@example.org", Role.MEMBRE_CS)
    journaliser(incident, Evenement.Type.COMMENTAIRE, cs, texte="Voisin de mauvaise foi")
    journaliser(incident, Evenement.Type.TRANSMISSION, cs, texte="Mail interne")
    journaliser(incident, Evenement.Type.STATUT, cs, texte="Texte interne", nouveau_statut=Statut.RESOLU)
    page = client.get(reverse("signalements:detail", args=[incident.pk])).content.decode()
    assert "Transmis" in page and "Résolu" in page
    for interne in ("mauvaise foi", "Mail interne", "Texte interne", "cs@example.org", "Commentaire"):
        assert interne not in page, interne


def test_celui_d_un_autre_est_introuvable(client, copro):
    voisin = coproprietaire("voisin@example.org", "2")
    autre = Incident.objects.create(titre="Chez le voisin", description="x", signale_par=voisin)
    for nom in ("signalements:detail", "signalements:photo"):
        assert client.get(reverse(nom, args=[autre.pk])).status_code == 404
    assert "Chez le voisin" not in client.get(LISTE).content.decode()
    for nom in ("incidents:detail", "incidents:photo", "incidents:ajouter_evenement"):
        assert client.post(reverse(nom, args=[autre.pk]), {}).status_code == 403


def test_limite_par_jour(client, copro, monkeypatch):
    monkeypatch.setattr(views_signalements, "MAX_PAR_JOUR", 2)
    ancien = Incident.objects.create(titre="Avant-hier", description="x", signale_par=copro)
    Incident.objects.filter(pk=ancien.pk).update(cree_le=timezone.now() - datetime.timedelta(days=2))
    assert [_signaler(client).status_code for _ in range(3)] == [302, 302, 400]
    assert Incident.objects.count() == 3


@pytest.fixture
def limite(client):
    """Copropriétaire dont l'accès est limité au bâtiment A ; il existe un bâtiment B."""
    a, b = Batiment.objects.create(nom="A"), Batiment.objects.create(nom="B")
    compte = coproprietaire("limite@example.org", "8", batiment=a)
    client.force_login(compte)
    return compte, a, b


def test_limite_a_un_batiment_ne_signale_pas_ailleurs(client, limite):
    _, a, b = limite
    hall_a = PartieCommune.objects.create(nom="Hall A", batiment=a)
    hall_b = PartieCommune.objects.create(nom="Hall B", batiment=b)
    page = client.get(reverse("signalements:creer")).content.decode()
    assert "Hall A" in page
    assert "Hall B" not in page
    assert _signaler(client, batiment=b.pk).status_code == 400
    assert _signaler(client, batiment=a.pk, partie_commune=hall_b.pk).status_code == 400
    assert not Incident.objects.exists()
    assert _signaler(client, batiment=a.pk, partie_commune=hall_a.pk).status_code == 302
    assert Incident.objects.get().batiment == a


def test_batiment_relu_sous_verrou(client, limite, monkeypatch):
    """Accès réduit au bâtiment A pendant l'envoi : la liste affichée ne suffit pas."""
    _, _, b = limite
    monkeypatch.setattr(views_signalements, "batiments_visibles", lambda *a: None, raising=False)
    assert _signaler(client, batiment=b.pk).status_code == 403
    assert not Incident.objects.exists()


def test_droit_relu_sous_verrou(client, copro):
    """Dernier lot vendu entre l'ouverture de la page et l'enregistrement."""
    vrai = views_signalements.verifier

    def vend_puis_verifie(*args):
        Detention.objects.update(fin=datetime.date(2021, 1, 1))
        vrai(*args)

    with mock.patch.object(views_signalements, "verifier", vend_puis_verifie):
        assert _signaler(client).status_code == 403
    assert not Incident.objects.exists()


# Inviter depuis la fiche
@pytest.fixture
def fiche():
    """Propriétaire d'un lot, encore sans compte."""
    compte = coproprietaire("jetable@example.org", "5")
    personne = compte.affectations.get().personne
    compte.delete()
    personne.email = "proprio@example.org"
    personne.save()
    return personne


def _inviter(client, personne, email="proprio@example.org", role=Role.COPROPRIETAIRE):
    donnees = {"email": email, "role": role, "batiment": "", "personne": personne.pk if personne else ""}
    return client.post(reverse("membres:inviter"), donnees)


def _lien():
    return re.search(r"https?://[^/]+(/invitation/\S+)", mail.outbox[-1].body).group(1)


def test_parcours_de_la_fiche_au_carnet(client, fiche):
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    page = client.get(reverse("proprietaires:personne", args=[fiche.pk])).content.decode()
    lien = f"{reverse('membres:inviter')}?personne={fiche.pk}"
    assert lien in page
    initial = client.get(lien).context["form"].initial
    assert initial == {"role": Role.COPROPRIETAIRE, "personne": fiche, "email": "proprio@example.org"}
    assert _inviter(client, fiche).status_code == 302
    client.logout()
    assert client.post(_lien(), {"mot_de_passe": MDP, "confirmation": MDP}).status_code == 302
    assert client.get(reverse("carnet")).status_code == 200
    client.logout()
    connexion = client.post("/compte/login/", {"login": "proprio@example.org", "password": MDP})
    assert connexion.status_code == 302 and client.get(reverse("carnet")).status_code == 200


def test_journal_sans_adresse_du_coproprietaire(client, fiche):
    """Le journal ne s'efface pas : numéro de fiche seulement, échec de connexion compris."""
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    _inviter(client, fiche)
    client.logout()
    client.post(_lien(), {"mot_de_passe": MDP, "confirmation": MDP})
    client.logout()
    client.post("/compte/login/", {"login": "PROPRIO@example.org", "password": "faux"})
    client.force_login(get_user_model().objects.get(email="p@example.org"))
    client.post(reverse("membres:retirer", args=[Affectation.objects.get(personne=fiche).pk]))
    traces = [f"{t.acteur_nom} {t.objet_libelle} {t.detail}".lower() for t in JournalAudit.objects.all()]
    assert not [t for t in traces if "proprio@" in t]
    actions = set(JournalAudit.objects.values_list("action", flat=True))
    assert {"connexion_echec", "invitation_creee", "invitation_acceptee", "acces_retire"} <= actions


def test_inviter_un_coproprietaire_exige_une_fiche_avec_un_lot(client, fiche):
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    assert _inviter(client, None).status_code == 400
    assert _inviter(client, Personne.objects.create(nom="Sans lot")).status_code == 400
    assert _inviter(client, fiche, role=Role.MEMBRE_CS).status_code == 400
    assert not Invitation.objects.exists() and mail.outbox == []


@pytest.mark.parametrize("numero", ["abc", "-1", "999999", "9" * 60, "²"])
def test_fiche_inconnue_dans_l_adresse_ignoree(client, numero):
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    assert client.get(reverse("membres:inviter"), {"personne": numero}).status_code == 200


def test_renvoi_refuse_apres_la_vente(client, fiche):
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    _inviter(client, fiche)
    Detention.objects.update(fin=datetime.date(2021, 1, 1))
    client.post(reverse("membres:renvoyer", args=[Invitation.objects.get().pk]))
    assert len(mail.outbox) == 1


def test_vendeur_signale_dans_la_liste_puis_reinvite_avec_sa_nouvelle_fiche(client, fiche):
    ancien = coproprietaire("proprio@example.org", "8", fin=datetime.date(2021, 1, 1))
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    assert "accès fermé" in client.get(reverse("membres:liste")).content.decode()
    assert _inviter(client, fiche).status_code == 302
    client.force_login(ancien)
    assert client.get(reverse("carnet")).status_code == 403
    client.post(_lien())
    assert client.get(reverse("carnet")).status_code == 200
    assert ancien.affectations.get().personne == fiche


def test_acces_vivant_non_double(client, fiche):
    coproprietaire("proprio@example.org", "8")
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    assert _inviter(client, fiche).status_code == 400


# Purge
def test_purge_efface_le_compte_avec_la_fiche(client):
    compte = coproprietaire(fin=datetime.date(2021, 1, 1))
    personne = compte.affectations.get().personne
    EmailAddress.objects.create(user=compte, email="copro@example.org", verified=True, primary=True)
    Invitation.creer("copro@example.org", Role.COPROPRIETAIRE, personne=personne)
    incident = Incident.objects.create(titre="Fuite", description="x", signale_par=compte)
    journaliser(incident, Evenement.Type.CREATION, compte)
    purger(datetime.date(2030, 1, 1), appliquer=True)
    personne.refresh_from_db()
    incident.refresh_from_db()
    compte.refresh_from_db()
    # Le journal du problème, protégé en base, garde son auteur : un compte vide.
    assert personne.efface_le and incident.evenements.get().auteur == compte
    assert (compte.email, compte.username) == ("", f"compte-efface-{compte.pk}")
    assert not compte.is_active and not compte.has_usable_password()
    assert not compte.affectations.exists() and not EmailAddress.objects.filter(user=compte).exists()
    assert not Invitation.objects.exists()


def test_purge_garde_un_compte_qui_a_un_autre_acces():
    compte = coproprietaire(fin=datetime.date(2021, 1, 1))
    Affectation.objects.create(utilisateur=compte, role=Role.MEMBRE_CS)
    a_effacer, bloquees = purger(datetime.date(2030, 1, 1), appliquer=True)
    assert a_effacer == [] and len(bloquees) == 1
    assert get_user_model().objects.filter(pk=compte.pk).exists()
