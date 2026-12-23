"""Assemblées générales, lot 3 : convocation, formulaire de vote par
correspondance (modèle de l'arrêté du 2 juillet 2020) et sa saisie."""

import datetime
import html

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from acces.models import Role
from ag import convocation, seance
from ag.models import AssembleeGenerale
from ag.seance import Issue
from ag.templatetags.jours import jour
from copro.models import Copropriete
from tests.test_acces import _compte
from tests.test_ag_seance import JOUR_AG, M, Mode, Sens, _feuille, _noter, _resolution, _voter, ag, cle

__all__ = ["ag", "cle"]  # fixtures partagées

ENVOI = {
    "organisateur": "Syndic Démo SARL",
    "organisateur_adresse": "1 rue de l'Exemple",
    "organisateur_email": "syndic@example.org",
    "consultation_pieces": "Au bureau, lundi 3 mai de 9 h à 12 h",
}


@pytest.fixture
def president(client, db):
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    return client


@pytest.fixture
def complete(db):
    Copropriete.objects.create(
        nom="Résidence Démo", commune="Exempleville", code_insee="00000", adresse="2 rue de l'Exemple"
    )
    return AssembleeGenerale.objects.create(
        titre="AG", date=JOUR_AG, heure=datetime.time(18), lieu="Salle municipale", **ENVOI
    )


def _page(client, nom, ag):
    return html.unescape(client.get(reverse(f"ag:{nom}", args=[ag.pk])).content.decode())


@pytest.mark.parametrize(
    "date, nom, attendu",
    [
        (datetime.date(2027, 6, 1), "", "1er juin 2027"),
        (datetime.date(2027, 6, 1), "nom", "mardi 1er juin 2027"),
        (datetime.date(2027, 6, 11), "", "11 juin 2027"),
        (None, "", ""),
    ],
)
def test_jour_en_francais(date, nom, attendu):
    assert jour(date, nom) == attendu


def test_limite_d_envoi_vingt_et_un_jours_sans_compter_le_jour_de_presentation():
    # Présenté le 18 avril : le délai court du 19 avril au 9 mai, réunion le 10.
    assert convocation.date_limite_envoi(JOUR_AG) == datetime.date(2027, 4, 18)


def test_convocation_complete(complete, president):
    syndic = _resolution(complete, "Syndic", pieces="Projet de contrat")
    _resolution(complete, "Repli", si_rejet_de=syndic)
    page = _page(president, "convocation", complete)
    assert "Pas encore prête" not in page and "trop tard" not in page
    for attendu in (
        "lundi 10 mai 2027",
        "18:00",
        "Salle municipale",
        "Au bureau, lundi 3 mai de 9 h à 12 h",
        "<li>Projet de contrat</li>",
        "seulement si la question n° 1 n'est pas adoptée",
        "par voie postale",  # décret, art. 64-2
        "au plus tard le jeudi 6 mai 2027",  # formulaire, art. 9 bis
        "dimanche 18 avril 2027",  # limite d'envoi
    ):
        assert attendu in page, attendu


def test_convocation_dit_ce_qui_manque(ag, president):
    _resolution(ag, "Syndic …")
    page = _page(president, "convocation", ag)
    for manque in ("l'heure", "le lieu", "qui convoque", "justificatifs", "les « … » de la résolution n° 1"):
        assert manque in page, manque
    assert "Pas encore prêt." in _page(president, "formulaire_vote", ag)


@pytest.mark.parametrize("jour_envoi, tardif", [(18, False), (19, True)])
def test_envoi_tardif_signale(complete, president, jour_envoi, tardif):
    reponse = president.post(
        reverse("ag:modifier_convocation", args=[complete.pk]),
        {**ENVOI, "convocation_envoyee_le": f"2027-04-{jour_envoi}"},
    )
    assert reponse.status_code == 302
    assert ("trop tard pour respecter" in _page(president, "convocation", complete)) is tardif


def test_formulaire_garde_toutes_les_mentions_du_modele(complete, president):
    _resolution(complete, "Contrat", majorite=M.ARTICLE_24)
    page = _page(president, "formulaire_vote", complete)
    for mention in (
        "Objet :",
        "Date et lieu :",
        "Ce formulaire doit être adressé à :",
        "Avant la date limite de réception le : 6 mai 2027",
        "syndic@example.org",
        "Je soussigné (e) :",
        "domicilié (e) au :",
        "après avoir pris connaissance de l'ordre du jour et des documents annexés à la convocation",
        "souhaite émettre sur chacune des questions soumises à la délibération",
        "Fait à",
        "Adresse du ou des immeubles : Résidence Démo, 2 rue de l'Exemple, Exempleville",
        "Nom du copropriétaire/associé/mandataire commun :",
        "Date de l'assemblée : 10 mai 2027",
        "Identification de l'objet",
        "Pour*",
        "Contre*",
        "Abstention*",
        "*Cocher la case correspondante",
        "** Si plusieurs pages de vote, parapher les pages intermédiaires et signer la dernière page",
        "Rappel des dispositions légales et réglementaires",
        "Alinéa 2 de l'article 9 :",
        "Article 9 bis :",
        "Alinéas 1er à 4 de l'article 14 :",
        "Article 14-1 :",
        "Alinéa 3 de l'article 17 :",
    ):
        assert mention in page, mention


def test_formulaire_une_ligne_de_second_vote_aux_articles_25_et_26_seulement(complete, president):
    for majorite in (M.ARTICLE_24, M.ARTICLE_25, M.ARTICLE_26, M.UNANIMITE, M.SANS_VOTE):
        _resolution(complete, f"Objet {majorite}", majorite=majorite)
    page = _page(president, "formulaire_vote", complete)
    assert [n for n in range(1, 6) if f"Question n° {n}, second vote" in page] == [2, 3]
    assert "Question n° 4" in page and "Question n° 5" not in page  # information : pas de vote


# Saisie du formulaire reçu


def _avec_formulaire(ag, cle):
    v = _feuille(ag, cle, 350, 300, 350)
    _noter(v["P01"], Mode.CORRESPONDANCE, formulaire_recu_le=datetime.date(2027, 5, 1))
    _noter(v["P02"], Mode.PRESENT)
    return v


def test_formulaire_sans_ligne_de_second_vote_n_est_pas_compte(ag, cle):
    _avec_formulaire(ag, cle)
    resolution = _resolution(ag)
    assert _voter(ag, resolution, P01=Sens.POUR, P02=Sens.CONTRE).second_vote == M.ARTICLE_24
    second = _voter(ag, resolution, P01=Sens.VIDE, P02=Sens.CONTRE)
    assert (second.decompte.participants, second.decompte.voix_abstention) == (1, 0)
    assert seance.issue(resolution) == Issue.REJETEE


def test_rien_de_coche_refuse_pour_un_present(ag, cle):
    _avec_formulaire(ag, cle)
    with pytest.raises(ValidationError, match="correspondance"):
        _voter(ag, _resolution(ag), P01=Sens.POUR, P02=Sens.VIDE)


def test_le_choix_groupe_ne_vote_pas_a_la_place_d_un_formulaire(ag, cle, president):
    v = _avec_formulaire(ag, cle)
    resolution = _resolution(ag)
    url = reverse("ag:voter", args=[resolution.pk])
    reponse = president.post(url, {"tour": "1", "reste": "pour"})
    assert reponse.status_code == 400 and not resolution.votes.exists()
    president.post(url, {"tour": "1", "reste": "pour", f"votant_{v['P01'].pk}": "vide"})
    assert dict(resolution.votes.values_list("votant__nom", "sens")) == {"P01": "vide", "P02": "pour"}


# Droits


@pytest.mark.parametrize(
    "role, lecture, ecriture",
    [
        (Role.ADMIN, 200, 403),
        (Role.MEMBRE_CS, 200, 302),
        (Role.SYNDIC_NON_PRO, 200, 302),
        (Role.CONTROLEUR, 200, 403),
        (Role.SYNDIC, 403, 403),
        (Role.COPROPRIETAIRE, 403, 403),
    ],
)
def test_matrice_role_convocation(client, complete, role, lecture, ecriture):
    client.force_login(_compte(f"{role}@example.org", role))
    for nom in ("convocation", "formulaire_vote"):
        assert client.get(reverse(f"ag:{nom}", args=[complete.pk])).status_code == lecture, nom
    url = reverse("ag:modifier_convocation", args=[complete.pk])
    assert client.post(url, ENVOI).status_code == ecriture
