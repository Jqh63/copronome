"""Carnet d'entretien : contenu du décret n° 2001-477, inscription, droits."""

import datetime

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from acces.models import Role
from audit.models import Action, JournalAudit
from copro.models import Batiment, Copropriete
from echeances.carnet import chapitres
from echeances.controles_types import PAR_CODE
from echeances.models import Echeance, realiser
from tests.test_acces import _compte

pytestmark = pytest.mark.django_db

Type = Echeance.Type
JOUR = datetime.date(2027, 5, 31)


def _echeance(titre, type=Type.TRAVAUX, au_carnet=True, **champs):
    return Echeance.objects.create(
        titre=titre, type=type, prochaine_le=champs.pop("le", JOUR), au_carnet=au_carnet, **champs
    )


@pytest.fixture
def cs(client):
    compte = _compte("cs@example.org", Role.MEMBRE_CS)
    client.force_login(compte)
    return compte


def _page(client):
    return client.get(reverse("carnet")).content.decode()


def test_contenu_du_decret(client, cs):
    """Art. 3 et 4 : adresse, syndic, assurances, contrats, travaux faits et prévus."""
    Copropriete.objects.create(
        nom="Démo", commune="Ville", code_insee="00000", adresse="1 rue Fictive", syndic="Syndic Démo"
    )
    realiser(_echeance("Ravalement"), datetime.date(2015, 6, 1), None, entreprise="Façades Démo")
    _echeance("Réfection du toit", reference="Plan pluriannuel, AG 2026")
    _echeance("Multirisque", Type.ASSURANCE, reference="Police 0000", periodicite_mois=12)
    _echeance("Ascenseur", Type.CONTRAT, reference="Contrat 0001")
    page = _page(client)
    for attendu in (
        "1 rue Fictive",
        "Syndic Démo",
        "Façades Démo",
        "2015",
        "Réfection du toit",
        "mai 2027",
        "Police 0000",
        "Contrat 0001",
        "échéance le 31/05/2027",
    ):
        assert attendu in page, attendu


def test_rien_ne_parait_sans_inscription(client, cs):
    _echeance("Négocier la fin du contrat", Type.CONTRAT, au_carnet=False)
    page = _page(client)
    assert "Négocier" not in page and "Rien n&#x27;est encore inscrit" in page.replace("'", "&#x27;")


def test_ni_note_ni_auteur(client, cs):
    auteur = _compte("auteur@example.org", Role.PRESIDENT)
    e = _echeance("Extincteurs", Type.CONTROLE, periodicite_mois=12, notes="Note interne A")
    realiser(e, datetime.date(2026, 6, 1), auteur, note="Note interne B", entreprise="Sécurité Démo")
    page = _page(client)
    assert "fait le 01/06/2026 par Sécurité Démo" in page and "prochain le 01/06/2027" in page
    assert "Note interne" not in page and "auteur@example.org" not in page


def test_contrat_ou_assurance_clos_disparait(cs):
    for type in (Type.CONTRAT, Type.ASSURANCE):
        realiser(_echeance(f"Fini {type}", type), datetime.date(2026, 6, 1), None)
    assert all(not c.contrats and not c.assurances for c in chapitres(cs))


def test_travaux_periodiques_faits_et_prevus(cs):
    e = _echeance("Peinture", periodicite_mois=120)
    realiser(e, datetime.date(2016, 1, 1), None)
    realiser(e, datetime.date(2026, 1, 1), None)
    [chapitre] = chapitres(cs)
    assert [r.realisee_le.year for _, r in chapitre.travaux_faits] == [2026, 2016]
    assert chapitre.travaux_prevus == [e]


def test_un_chapitre_par_batiment_et_perimetre():
    """Décret, art. 2 ; un membre limité à un bâtiment ne lit pas les autres."""
    b, a = Batiment.objects.create(nom="B", ordre=2), Batiment.objects.create(nom="A", ordre=1)
    for lieu in (b, a, None):
        _echeance(f"Travaux {lieu}", batiment=lieu)
    tout = _compte("tout@example.org", Role.MEMBRE_CS)
    limite = _compte("a@example.org", Role.MEMBRE_CS, batiment=a)
    assert [c.batiment for c in chapitres(tout)] == [None, a, b]
    assert [c.batiment for c in chapitres(limite)] == [None, a]


# Inscrire, retirer
def _inscrire(client, echeance, valeur="1"):
    return client.post(reverse("echeances:carnet", args=[echeance.pk]), {"inscrire": valeur})


def test_inscrire_puis_retirer_au_journal(client, cs):
    e = _echeance("Toiture", au_carnet=False)
    for valeur in ("1", "1", "0"):  # le double envoi ne défait ni ne journalise rien
        assert _inscrire(client, e, valeur).status_code == 302
    e.refresh_from_db()
    assert not e.au_carnet
    traces = JournalAudit.objects.filter(action=Action.CARNET_MODIFIE).order_by("pk")
    assert [t.detail for t in traces] == [{"inscrite": True}, {"inscrite": False}]


@pytest.mark.parametrize("type", [Type.MANDAT, Type.AG, Type.AUTRE])
def test_type_hors_carnet_refuse(client, cs, type):
    e = _echeance("Mandat", type, au_carnet=False)
    _inscrire(client, e)
    e.refresh_from_db()
    assert not e.au_carnet
    donnees = {
        "titre": "x",
        "type": type,
        "prochaine_le": "2027-01-01",
        "rappel_jours": 30,
        "au_carnet": "on",
    }
    # Case cochée d'avance : l'échéance se crée, hors du carnet et sans trace.
    assert client.post(reverse("echeances:creer"), donnees).status_code == 302
    assert not Echeance.objects.get(titre="x").au_carnet
    assert not JournalAudit.objects.filter(action=Action.CARNET_MODIFIE).exists()
    with pytest.raises(ValidationError):
        Echeance(titre="y", type=type, prochaine_le=JOUR, au_carnet=True).full_clean()
    assert "Inscrire au carnet" not in client.get(reverse("echeances:detail", args=[e.pk])).content.decode()


def test_inscription_des_la_creation_au_journal(client, cs):
    donnees = {
        "titre": "Toit",
        "type": Type.TRAVAUX,
        "prochaine_le": "2027-01-01",
        "rappel_jours": 30,
        "au_carnet": "on",
    }
    assert client.post(reverse("echeances:creer"), donnees).status_code == 302
    assert Echeance.objects.get().au_carnet
    assert JournalAudit.objects.filter(action=Action.CARNET_MODIFIE).count() == 1


def test_case_cochee_d_avance_mais_decochable(client, cs):
    def cochee(suite=""):
        return client.get(reverse("echeances:creer") + suite).context["form"]["au_carnet"].value()

    assert cochee() is True
    for code, modele in PAR_CODE.items():
        attendu = modele.initial()["type"] in (Type.ASSURANCE, Type.CONTRAT, Type.TRAVAUX)
        assert cochee(f"?modele={code}") is attendu, code
    donnees = {"titre": "Bail", "type": Type.CONTRAT, "prochaine_le": "2027-01-01", "rappel_jours": 30}
    assert client.post(reverse("echeances:creer"), donnees).status_code == 302
    assert not Echeance.objects.get().au_carnet


def test_inscription_refusee_sans_droit(client):
    a, b = Batiment.objects.create(nom="A"), Batiment.objects.create(nom="B")
    e = _echeance("Chez B", au_carnet=False, batiment=b)
    for compte in (
        _compte("admin@example.org", Role.ADMIN),
        _compte("ctrl@example.org", Role.CONTROLEUR),
        _compte("cs-a@example.org", Role.MEMBRE_CS, batiment=a),
    ):
        client.force_login(compte)
        assert _inscrire(client, e).status_code == 403
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    assert client.get(reverse("echeances:carnet", args=[e.pk])).status_code == 405
    e.refresh_from_db()
    assert not e.au_carnet


def test_entreprise_saisie_a_la_realisation(client, cs):
    e = _echeance("Ascenseur", Type.CONTROLE)
    jour = timezone.localdate()
    client.post(
        reverse("echeances:realiser", args=[e.pk]),
        {"realisee_le": jour.isoformat(), "entreprise": "Lift Démo"},
    )
    assert e.realisations.get().entreprise == "Lift Démo"
    assert "Lift Démo" in _page(client)


def test_nom_du_syndic_absent_du_journal(client):
    """Le syndic peut être une personne : la purge doit pouvoir effacer son nom."""
    client.force_login(_compte("p@example.org", Role.PRESIDENT))
    fiche = {"nom": "Démo", "commune": "Ville", "code_insee": "00000", "syndic": "Camille Fictive"}
    assert client.post(reverse("identite"), fiche).status_code == 302
    trace = JournalAudit.objects.get(action=Action.COPROPRIETE_MODIFIEE)
    assert "syndic" in trace.detail["champs"] and "Fictive" not in f"{trace.detail}{trace.objet_libelle}"
