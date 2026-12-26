"""Assemblées générales, lot 3 : procès-verbal, clôture et réouverture."""

import datetime
import html

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from acces.models import Role
from ag import proces_verbal, seance
from ag.models import AssembleeClose, AssembleeGenerale, Resolution, ajouter, deplacer
from ag.seance import Issue
from audit.models import Action, JournalAudit
from tests.test_acces import _compte
from tests.test_ag_seance import JOUR_AG, M, Mode, Sens, _feuille, _noter, _resolution, _voter, ag, cle

__all__ = ["ag", "cle"]  # fixtures partagées


@pytest.fixture
def president(client, db):
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    return client


@pytest.fixture
def le_jour(monkeypatch):
    """Place « aujourd'hui » : le soir de l'assemblée par défaut."""

    def fixer(date=JOUR_AG):
        monkeypatch.setattr(timezone, "localdate", lambda *a, **k: date)

    fixer()
    return fixer


@pytest.fixture
def tenue(ag, cle, le_jour):
    """Assemblée votée : P01 par correspondance, P02 et P03 présents, P04 absent."""
    v = _feuille(ag, cle, 300, 300, 200, 200)
    _noter(v["P01"], Mode.CORRESPONDANCE, formulaire_recu_le=datetime.date(2027, 5, 1))
    resolution = _resolution(ag, "Budget", majorite=M.ARTICLE_24)
    _voter(ag, resolution, P01=Sens.POUR, P02=Sens.CONTRE, P03=Sens.ABSTENTION)
    AssembleeGenerale.objects.filter(pk=ag.pk).update(president_seance="P02", secretaire="Syndic Démo")
    ag.refresh_from_db()
    return ag


def _pv(client, ag):
    page = html.unescape(client.get(reverse("ag:proces_verbal", args=[ag.pk])).content.decode())
    return " ".join(page.split())


# Contenu


def test_pv_porte_noms_et_voix_des_opposants_et_abstentionnistes(tenue, president):
    page = _pv(president, tenue)
    assert "Ont voté contre : P02 (300 voix)." in page
    assert "Se sont abstenus : P03 (200 voix)." in page
    assert "La résolution est rejetée." in page  # égalité 300 / 300
    assert "Absent</strong>, 1 copropriétaire, 200 voix : P04" in page
    assert "dans un délai de deux mois à compter de la notification" in page  # décret, art. 18
    assert "PROJET" in page


def test_pv_d_un_texte_modifie_nomme_les_assimiles_a_des_defaillants(tenue, president):
    contrat = _resolution(tenue, "Contrat", majorite=M.ARTICLE_24)
    pks = {v.pk: Sens.POUR for v in tenue.votants.all() if v.participe}
    seance.enregistrer_vote(contrat, pks, None, amendee=True, texte_vote="Texte final.")
    page = _pv(president, tenue)
    assert "Texte voté, modifié en séance :</strong> Texte final." in page
    assert "un texte modifié en séance : P01 (300 voix)." in page


def test_pv_detaille_les_deux_votes_et_les_formulaires_muets(tenue, president):
    travaux = _resolution(tenue, "Travaux")
    premier = _voter(tenue, travaux, P01=Sens.POUR, P02=Sens.CONTRE, P03=Sens.POUR)
    assert premier.second_vote == M.ARTICLE_24  # 500 voix sur 1 000 : la moitié ne suffit pas
    _voter(tenue, travaux, P01=Sens.VIDE, P02=Sens.CONTRE, P03=Sens.POUR)
    premier, second = proces_verbal.tours_detailles(travaux)
    assert (premier["sans_reponse"], [v.nom for v in second["sans_reponse"]]) == ([], ["P01"])
    page = _pv(president, tenue)
    assert "Second vote, Majorité simple (art. 24) :</strong> pour 200 voix, contre 300 voix" in page
    assert "sans réponse à cette question, non compté : P01 (300 voix)." in page


def test_pv_dit_reserves_incidents_et_pouvoirs_attribues(tenue, president):
    v = {x.nom: x for x in tenue.votants.all()}
    _noter(v["P04"], Mode.REPRESENTE, mandataire=v["P02"], pouvoir_attribue_par="le président du CS")
    budget = tenue.resolutions.get()
    president.post(reverse("ag:noter_reserves", args=[budget.pk]), {"reserves": "P02 : pièce manquante"})
    president.post(
        reverse("ag:modifier_proces_verbal", args=[tenue.pk]),
        {"president_seance": "P02", "secretaire": "S", "incidents_techniques": "Coupure de P03"},
    )
    page = _pv(president, tenue)
    for attendu in (
        "P02 : pièce manquante",
        "Coupure de P03",
        "celui de P04 a été attribué à P02 par le président du CS",
    ):
        assert attendu in page, attendu


# Résolution retirée


def test_retirer_une_resolution_ouvre_son_repli(tenue, president):
    syndic = _resolution(tenue, "Syndic")
    repli = _resolution(tenue, "Repli", si_rejet_de=syndic)
    url = reverse("ag:noter_retrait", args=[syndic.pk])
    president.post(url, {"retrait_motif": "Le candidat s'est retiré"})
    syndic.refresh_from_db()
    assert seance.issue(syndic) == Issue.RETIREE
    assert seance.issue(Resolution.objects.get(pk=repli.pk)) == Issue.A_VOTER
    assert "Pas mise au vote : Le candidat s'est retiré" in _pv(president, tenue)
    # Remise au vote impossible une fois le repli voté.
    _voter(tenue, Resolution.objects.get(pk=repli.pk), P01=Sens.POUR, P02=Sens.POUR, P03=Sens.POUR)
    president.post(url, {"retrait_motif": ""})
    syndic.refresh_from_db()
    assert syndic.retrait_motif


def test_pv_dit_pourquoi_une_suite_n_est_pas_votee(tenue, president):
    syndic = _resolution(tenue, "Syndic")
    _resolution(tenue, "Suite", si_adoption_de=syndic)
    _voter(tenue, syndic, P01=Sens.CONTRE, P02=Sens.CONTRE, P03=Sens.CONTRE)
    page = _pv(president, tenue)
    assert "n'a pas été adoptée, celle-ci n'a pas été mise au vote" in page


def test_une_resolution_votee_ne_se_retire_pas(tenue):
    with pytest.raises(ValidationError, match="votée"):
        seance.noter_retrait(tenue.resolutions.get(), "motif", None)


def test_texte_modifie_et_case_vont_ensemble(tenue, president):
    contrat = _resolution(tenue, "Contrat", majorite=M.ARTICLE_24)
    url = reverse("ag:voter", args=[contrat.pk])
    pk = tenue.votants.get(nom="P01").pk
    base = {"tour": "1", "reste": "pour", f"votant_{pk}": "pour"}
    assert president.post(url, {**base, "amendee": "on"}).status_code == 400
    assert president.post(url, {**base, "texte_vote": "X"}).status_code == 400
    assert president.post(url, {**base, "amendee": "on", "texte_vote": "X"}).status_code == 302
    contrat.refresh_from_db()
    assert (contrat.amendee, contrat.texte_vote) == (True, "X")


# Clôture


@pytest.mark.parametrize(
    "champs, motif",
    [
        ({"president_seance": ""}, "président de séance"),
        ({"secretaire": ""}, "secrétaire"),
        ({"date": JOUR_AG + datetime.timedelta(days=1)}, "pas encore eu lieu"),
    ],
)
def test_cloture_refusee_si_le_pv_est_incomplet(tenue, champs, motif):
    AssembleeGenerale.objects.filter(pk=tenue.pk).update(**champs)
    with pytest.raises(ValidationError, match=motif):
        proces_verbal.cloturer(tenue, None)


def test_cloture_refusee_tant_qu_une_resolution_est_sans_resultat(tenue):
    _resolution(tenue, "Oubliée")
    with pytest.raises(ValidationError, match="résolution n° 2 n'a pas de résultat"):
        proces_verbal.cloturer(tenue, None)


def test_assemblee_close_refuse_toute_ecriture(tenue, cle, president):
    budget = tenue.resolutions.get()
    votant = tenue.votants.get(nom="P04")
    assert president.post(reverse("ag:cloturer", args=[tenue.pk])).status_code == 302
    tenue.refresh_from_db()
    assert tenue.close_le

    def etat():
        return [
            list(m.objects.order_by("pk").values())
            for m in (AssembleeGenerale, Resolution, type(votant), budget.votes.model)
        ]

    avant = etat()
    # Toutes les routes d'écriture de l'app, sauf la création et la réouverture.
    from ag.urls import urlpatterns

    lecture = {"liste", "detail", "demande", "convocation", "formulaire_vote", "proces_verbal", "pouvoir"}
    # Les envois se notent après la clôture (tests/test_ag_envois.py).
    envois = {"envois_convocation", "envois_proces_verbal", "modifier_envoi", "effacer_envoi"}
    donnees = {
        "titre": "X", "texte": "X", "majorite": "24", "sens": "monter", "cle": cle.pk, "mode": "present",
        "reserves": "X", "retrait_motif": "X", "secretaire": "X", "organisateur": "X", "tour": "1",
        "reste": "pour",
    }  # fmt: skip
    essayees = 0
    for route in urlpatterns:
        if route.name in lecture | envois | {"creer", "rouvrir"}:
            continue
        chemin = str(route.pattern)
        pk = budget.pk if chemin.startswith("resolution/") else tenue.pk
        pk = votant.pk if chemin.startswith("presence/") else pk
        reponse = president.post(reverse(f"ag:{route.name}", args=[pk]), donnees, follow=True)
        assert "plus rien ne change" in reponse.content.decode(), route.name
        assert etat() == avant, route.name
        essayees += 1
    assert essayees >= 13
    for ecriture in (
        lambda: ajouter(Resolution(assemblee=tenue, titre="X", texte="X", majorite="24")),
        lambda: deplacer(budget, 1),
        lambda: seance.effacer_vote(budget, None),
        lambda: _noter(votant, Mode.PRESENT),
    ):
        with pytest.raises(AssembleeClose):
            ecriture()
    page = president.get(reverse("ag:detail", args=[tenue.pk])).content.decode()
    assert "Ajouter une résolution" not in page and "Effacer le dernier vote" not in page
    assert "PROJET" not in _pv(president, tenue)


def test_rouvrir_jusqu_au_huitieme_jour_avec_un_motif(tenue, president, le_jour):
    proces_verbal.cloturer(tenue, None)
    url = reverse("ag:rouvrir", args=[tenue.pk])
    president.post(url, {"motif": ""})
    tenue.refresh_from_db()
    assert tenue.close_le
    le_jour(JOUR_AG + datetime.timedelta(days=9))
    president.post(url, {"motif": "Erreur de voix"})
    tenue.refresh_from_db()
    assert tenue.close_le
    le_jour(JOUR_AG + datetime.timedelta(days=8))
    president.post(url, {"motif": "Erreur de voix"})
    tenue.refresh_from_db()
    assert tenue.close_le is None
    assert JournalAudit.objects.get(action=Action.AG_ROUVERTE).detail == {"motif": "Erreur de voix"}
    assert JournalAudit.objects.filter(action=Action.AG_CLOTUREE).count() == 1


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
def test_matrice_role_proces_verbal(client, tenue, role, lecture, ecriture):
    client.force_login(_compte(f"{role}@example.org", role))
    assert client.get(reverse("ag:proces_verbal", args=[tenue.pk])).status_code == lecture
    budget = tenue.resolutions.get()
    for nom, pk in (
        ("modifier_proces_verbal", tenue.pk),
        ("noter_reserves", budget.pk),
        ("noter_retrait", budget.pk),
        ("cloturer", tenue.pk),
        ("rouvrir", tenue.pk),
    ):
        assert client.post(reverse(f"ag:{nom}", args=[pk]), {"motif": "x"}).status_code == ecriture, nom


def test_une_trame_a_completer_ne_se_vote_pas(tenue, president):
    """Sinon « désigne … en qualité de syndic » finirait au procès-verbal clos."""
    trame = _resolution(tenue, "Syndic", majorite=M.ARTICLE_24)
    Resolution.objects.filter(pk=trame.pk).update(texte="L'assemblée désigne … syndic.")
    trame.refresh_from_db()
    pks = {v.pk: Sens.POUR for v in tenue.votants.all() if v.participe}
    with pytest.raises(ValidationError, match="« … »"):
        seance.enregistrer_vote(trame, pks, None)
    page = president.get(reverse("ag:voter", args=[trame.pk]), follow=True)
    assert page.redirect_chain[-1][0] == reverse("ag:modifier_resolution", args=[trame.pk])
    assert "« … »" in page.content.decode()
    Resolution.objects.filter(pk=trame.pk).update(texte="L'assemblée désigne Syndic Démo syndic.")
    trame.refresh_from_db()
    assert seance.enregistrer_vote(trame, pks, None).adoptee
