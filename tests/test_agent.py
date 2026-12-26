"""Commande `agent` : mêmes pages qu'un président, contrôle sans effet, geste annulable."""

import io
import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from acces.droits import DROITS
from acces.models import Affectation, Invitation, Role
from agenda.models import Evenement as RendezVous
from agent.annulation import purger
from agent.etats import APPS, photographier
from agent.models import Geste
from audit.models import Action, JournalAudit, LigneAnnulee
from copro.models import Batiment, Lot, Personne
from documents.models import Document
from eau.models import Compteur, Releve
from echeances.models import Echeance, Realisation
from incidents.models import Evenement, Incident
from tests.test_acces import _compte
from tests.test_documents import PDF

# Transactions réelles : les effets d'après validation (mails, fichiers) comptent ici.
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    return tmp_path


@pytest.fixture
def agent(monkeypatch):
    def lancer(methode, chemin, *options, donnees=None, fichier=None, contenu=b""):
        demande = {"methode": methode, "chemin": chemin, "donnees": donnees or {}}
        if fichier:
            demande["fichier"] = fichier
        entree = json.dumps(demande).encode() + b"\n" + contenu
        monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(entree)))
        sortie = io.BytesIO()
        call_command("agent", *options, stdout=SimpleNamespace(buffer=sortie, write=None))
        entete, _, corps = sortie.getvalue().partition(b"\n")
        return json.loads(entete), corps

    return lancer


def _annuler(numero, *options):
    sortie = io.StringIO()
    call_command("agent", "--annuler", str(numero), *options, stdout=sortie)
    return sortie.getvalue()


def _fichiers(dossier):
    return [f for f in dossier.rglob("*") if f.is_file()]


RDV = {"titre": "Visite du toit", "type": "autre", "debut": "2027-02-01T10:00"}
ECHEANCE = {"titre": "Extincteurs", "type": "controle", "prochaine_le": "2027-01-28", "rappel_jours": "30"}
INCIDENT = {"titre": "Fuite au sous-sol", "description": "Eau au sol", "priorite": "normale"}


def _echeance(**champs):
    return Echeance.objects.create(
        **{"titre": "Ascenseur", "type": "controle", "prochaine_le": date(2027, 1, 1), "periodicite_mois": 12}
        | champs
    )


def _deposer(agent, *options):
    return agent(
        "POST",
        "/documents/deposer/",
        *options,
        donnees={"titre": "PV", "categorie": "pv_ag", "visibilite": "cs", "date_document": "2026-06-01"},
        fichier={"champ": "fichier", "nom": "pv.pdf"},
        contenu=PDF,
    )


# --- Compte et droits


def test_droits_du_president():
    assert DROITS[Role.AGENT] == DROITS[Role.PRESIDENT]


def test_compte_sans_connexion_possible(agent):
    agent("GET", "/lots/")
    compte = get_user_model().objects.get(username="agent")
    assert not compte.email and not compte.has_usable_password()
    assert not compte.is_staff and not compte.is_superuser


def test_lit_les_pages_du_menu(agent):
    Lot.objects.create(numero="12", batiment=Batiment.objects.create(nom="A"), type="appartement")
    for chemin in ("/lots/", "/proprietaires/", "/incidents/", "/documents/", "/echeances/", "/carnet/",
                   "/agenda/", "/eau/", "/journal/", "/copropriete/", "/membres/"):  # fmt: skip
        entete, corps = agent("GET", chemin)
        assert (entete["statut"], entete["geste"]) == (200, None), chemin
        assert b"<h1>" in corps, chemin


def test_acces_retire_ne_revient_pas(agent, client):
    agent("GET", "/lots/")
    acces = Affectation.objects.get(role=Role.AGENT)
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    assert "Retirer cet accès" in client.get("/membres/").content.decode()
    assert "administrateur du serveur" in client.get(f"/membres/acces/{acces.pk}/retirer/").content.decode()
    client.post(f"/membres/acces/{acces.pk}/retirer/")
    with pytest.raises(CommandError, match="retiré"):
        agent("GET", "/lots/")
    call_command("agent", "--rouvrir", stdout=io.StringIO())
    assert agent("GET", "/lots/")[0]["statut"] == 200


def test_un_compte_avec_mot_de_passe_n_est_pas_l_agent(agent):
    get_user_model().objects.create_user("agent", password="un-mot-de-passe-long")
    with pytest.raises(CommandError, match="vérifier"):
        agent("GET", "/lots/")


def test_l_agent_ne_s_invite_pas(client):
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    assert client.post("/membres/inviter/", {"email": "x@example.org", "role": "agent"}).status_code == 400
    assert not Invitation.objects.exists()


@pytest.mark.parametrize(
    "chemin",
    ["/admin/", "/compte/login/", "/compte/2fa/", "/sante/", "/agenda/lien-ical/", "//x", "lots/", "/rien/"],
)
def test_pages_refusees(agent, chemin):
    for methode in ("GET", "POST"):
        with pytest.raises(CommandError, match="Refusé"):
            agent(methode, chemin, "--appliquer")


# --- Contrôle, puis enregistrement


def test_sans_appliquer_rien_ne_change(agent, media):
    agent("GET", "/lots/")
    avant = photographier()
    entete, _ = agent("POST", "/agenda/nouveau/", donnees=RDV)
    assert entete["statut"] == 302 and not entete["enregistre"]
    assert entete["changements"] and "créé" in entete["changements"][0]
    entete, _ = _deposer(agent)
    assert entete["statut"] == 302
    assert photographier() == avant
    assert not Geste.objects.exists() and not _fichiers(media)


def test_saisie_enregistree_au_nom_de_l_agent(agent):
    entete, _ = agent("POST", "/agenda/nouveau/", "--appliquer", donnees=RDV)
    assert entete["enregistre"]
    assert RendezVous.objects.get().titre == "Visite du toit"
    entree = JournalAudit.objects.get(action=Action.AGENT_GESTE)
    assert entree.acteur_nom == "agent" and entree.objet_id == str(entete["geste"])
    assert "Visite" not in json.dumps(entree.detail) + entree.objet_libelle


def test_formulaire_refuse_n_enregistre_rien(agent):
    entete, corps = agent("POST", "/agenda/nouveau/", "--appliquer", donnees={"titre": ""})
    assert not entete["enregistre"] and b"<form" in corps
    assert not Geste.objects.exists()


@pytest.mark.parametrize(
    "ligne",
    [b"pas du json", b"[]", b'{"methode": "GET"}', b'{"methode": "GET", "chemin": "/lots/", "x": 1}',
     b'{"methode": "GET", "chemin": "/lots/", "donnees": {"a": 1}}',
     b'{"methode": "GET", "chemin": "/lots/", "fichier": {"nom": "x"}}',
     b'{"methode": "DELETE", "chemin": "/lots/"}', b"x" * 70000],
)  # fmt: skip
def test_demande_malformee(monkeypatch, ligne):
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(ligne + b"\n")))
    with pytest.raises(CommandError):
        call_command("agent", "--appliquer")


def test_aucun_mail_sans_accord(agent):
    _compte("membre@example.org", Role.MEMBRE_CS)
    entete, _ = agent("POST", "/incidents/nouveau/", donnees=INCIDENT)
    assert entete["mails"] == 1 and not mail.outbox
    with pytest.raises(CommandError, match="1 mail"):
        agent("POST", "/incidents/nouveau/", "--appliquer", donnees=INCIDENT)
    assert not Incident.objects.exists() and not mail.outbox
    agent("POST", "/incidents/nouveau/", "--appliquer", "--avec-mails", donnees=INCIDENT)
    assert Incident.objects.count() == 1 and len(mail.outbox) == 1


# --- Annulation


def test_annule_une_creation(agent):
    agent("GET", "/lots/")
    avant = photographier()
    entete, _ = agent("POST", "/agenda/nouveau/", "--appliquer", donnees=RDV)
    assert "annulable" in _annuler(entete["geste"])
    assert RendezVous.objects.exists()
    _annuler(entete["geste"], "--appliquer")
    assert photographier() == avant
    assert JournalAudit.objects.filter(action=Action.AGENT_ANNULATION).count() == 1
    with pytest.raises(CommandError, match="déjà annulé"):
        _annuler(entete["geste"], "--appliquer")


def test_annule_une_suppression(agent):
    personne = Personne.objects.create(nom="Dupont", prenom="Fictif", email="d@example.org")
    agent("GET", "/lots/")
    avant = photographier()
    entete, _ = agent("POST", f"/proprietaires/personne/{personne.pk}/supprimer/", "--appliquer")
    assert not Personne.objects.exists()
    _annuler(entete["geste"], "--appliquer")
    assert photographier() == avant


def test_annule_depot_et_retrait_de_document(agent, media):
    depot, _ = _deposer(agent, "--appliquer")
    document = Document.objects.get()
    avant = photographier()
    retrait, _ = agent(
        "POST",
        f"/documents/{document.pk}/retirer/",
        "--appliquer",
        donnees={"raison": "erreur", "motif": "mauvais fichier"},
    )
    assert retrait["enregistre"], retrait
    assert len(_fichiers(media)) == 1  # gardé le temps de pouvoir annuler
    with pytest.raises(CommandError, match="changé depuis"):
        _annuler(depot["geste"], "--appliquer")
    _annuler(retrait["geste"], "--appliquer")
    assert photographier() == avant
    assert Document.objects.get().fichier.read() == PDF
    _annuler(depot["geste"], "--appliquer")
    assert not Document.objects.exists() and not _fichiers(media)


def test_annule_un_probleme_cree(agent):
    entete, _ = agent("POST", "/incidents/nouveau/", "--appliquer", donnees=INCIDENT)
    incident = Incident.objects.get()
    assert "gardée(s) en base" in _annuler(entete["geste"], "--appliquer")
    assert not Incident.objects.exists() and not Evenement.objects.exists()
    assert Incident._base_manager.filter(pk=incident.pk).exists()  # le journal n'est pas réécrit
    assert agent("GET", f"/incidents/{incident.pk}/")[0]["statut"] == 404


def test_annule_une_echeance_realisee_puis_sa_creation(agent):
    creation, _ = agent("POST", "/echeances/nouvelle/", "--appliquer", donnees=ECHEANCE)
    echeance = Echeance.objects.get()
    fait, _ = agent(
        "POST", f"/echeances/{echeance.pk}/realisation/", "--appliquer", donnees={"realisee_le": "2026-12-01"}
    )
    assert fait["enregistre"], fait
    _annuler(fait["geste"], "--appliquer")
    echeance.refresh_from_db()
    assert echeance.prochaine_le == date(2027, 1, 28) and echeance.active
    assert not Realisation.objects.exists() and not echeance.realisations.exists()
    _annuler(creation["geste"], "--appliquer")
    assert not Echeance.objects.exists()


def test_annule_un_releve_d_eau(agent):
    lot = Lot.objects.create(numero="1", batiment=Batiment.objects.create(nom="A"), type="appartement")
    compteur = Compteur.objects.create(numero="E-1", lot=lot)
    entete, _ = agent(
        "POST",
        f"/eau/compteur/{compteur.pk}/releve/",
        "--appliquer",
        donnees={"releve_le": "2026-12-01", "index": "12.5", "source": "cs"},
    )
    assert entete["enregistre"], entete
    _annuler(entete["geste"], "--appliquer")
    assert not Releve.objects.exists() and not compteur.releves_valides().exists()


def test_refuse_si_quelqu_un_a_modifie_depuis(agent):
    entete, _ = agent("POST", "/agenda/nouveau/", "--appliquer", donnees=RDV)
    RendezVous.objects.update(titre="Reporté")
    with pytest.raises(CommandError, match="changé depuis"):
        _annuler(entete["geste"], "--appliquer")
    assert RendezVous.objects.get().titre == "Reporté"


def test_refuse_si_quelqu_un_s_en_est_servi(agent):
    entete, _ = agent("POST", "/incidents/nouveau/", "--appliquer", donnees=INCIDENT)
    incident = Incident.objects.get()
    membre = _compte("membre@example.org", Role.MEMBRE_CS)
    Evenement.objects.create(incident=incident, type="commentaire", texte="Vu", auteur=membre)
    with pytest.raises(CommandError, match="a servi depuis"):
        _annuler(entete["geste"], "--appliquer")
    assert Incident.objects.exists() and not LigneAnnulee.objects.exists()


def test_annule_une_invitation_le_lien_meurt(agent):
    entete, _ = agent(
        "POST",
        "/membres/inviter/",
        "--appliquer",
        "--avec-mails",
        donnees={"email": "nouveau@example.org", "role": "membre_cs"},
    )
    assert entete["enregistre"] and len(mail.outbox) == 1
    assert "ne se rattrapent pas" in _annuler(entete["geste"], "--appliquer")
    assert not Invitation.objects.exists()


def test_purge_apres_trente_jours(agent, media):
    _deposer(agent, "--appliquer")
    document = Document.objects.get()
    agent(
        "POST",
        f"/documents/{document.pk}/retirer/",
        "--appliquer",
        donnees={"raison": "erreur", "motif": "mauvais fichier"},
    )
    assert purger() == 0 and len(_fichiers(media)) == 1
    Geste.objects.update(cree_le=timezone.now() - timedelta(days=31))
    assert purger() == 2
    assert not Geste.objects.exists() and not _fichiers(media)
    assert JournalAudit.objects.filter(action=Action.AGENT_GESTE).count() == 2
    with pytest.raises(CommandError, match="inconnu"):
        _annuler(1)


def test_liste_les_gestes(agent):
    agent("POST", "/agenda/nouveau/", "--appliquer", donnees=RDV)
    sortie = io.StringIO()
    call_command("agent", "--gestes", stdout=sortie)
    assert "agenda:creer" in sortie.getvalue()


def test_chaque_module_est_photographie():
    """Un module ajouté sans être photographié ne serait pas annulable."""
    racine = apps.get_app_config("agent").path.rsplit("/", 1)[0]
    maison = {a.label for a in apps.get_app_configs() if a.path.rsplit("/", 1)[0] == racine}
    assert maison - {"audit", "agent"} == set(APPS)
