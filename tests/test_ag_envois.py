"""Assemblées générales : suivi des envois (convocation, procès-verbal) et pouvoir vierge."""

import datetime
import html

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from acces.models import Role
from ag import envois, proces_verbal, seance
from ag.models import AssembleeGenerale, Envoi, Votant
from audit.models import Action, JournalAudit
from copro import proprietaires
from copro.models import Detention, Personne
from copro.purge import purger
from documents.models import Document
from tests.test_acces import _compte
from tests.test_ag_seance import (
    JOUR_AG,
    M,
    Mode,
    Sens,
    _copro,
    _feuille,
    _noter,
    _resolution,
    _voter,
    ag,
    cle,
)

__all__ = ["ag", "cle"]  # fixtures partagées

CONVOCATION, PV = Envoi.Nature.CONVOCATION, Envoi.Nature.PROCES_VERBAL
Moyen = Envoi.Moyen
D = datetime.date


@pytest.fixture
def president(client, db):
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    return client


@pytest.fixture
def le_jour(monkeypatch):
    def fixer(date):
        monkeypatch.setattr(timezone, "localdate", lambda *a, **k: date)

    fixer(D(2027, 4, 20))
    return fixer


@pytest.fixture
def close(ag, cle, le_jour):
    """P01 pour, P02 contre, P03 abstention, P04 absent, P05 pour. Budget
    adopté, contrat rejeté (P05 seul pour)."""
    le_jour(JOUR_AG)
    _feuille(ag, cle, 300, 200, 100, 200, 200)
    budget = _resolution(ag, "Budget", majorite=M.ARTICLE_24)
    _voter(ag, budget, P01=Sens.POUR, P02=Sens.CONTRE, P03=Sens.ABSTENTION, P05=Sens.POUR)
    contrat = _resolution(ag, "Contrat", majorite=M.ARTICLE_24)
    _voter(ag, contrat, P01=Sens.CONTRE, P02=Sens.CONTRE, P03=Sens.ABSTENTION, P05=Sens.POUR)
    AssembleeGenerale.objects.filter(pk=ag.pk).update(president_seance="P01", secretaire="Syndic Démo")
    proces_verbal.cloturer(ag, None)
    ag.refresh_from_db()
    return ag


def _valeurs(**champs):
    return {"moyen": Moyen.POSTAL, "envoye_le": D(2027, 4, 15), "notifie_le": None, "preuve": None, **champs}


def _page(client, nom, pk):
    reponse = client.get(reverse(f"ag:{nom}", args=[pk]))
    return " ".join(html.unescape(reponse.content.decode()).split())


def _document(**champs):
    return Document.objects.create(
        **{
            "titre": "Avis de réception",
            "categorie": "courrier",
            "type_mime": "application/pdf",
            "taille": 1,
            "empreinte": "0" * 64,
            "fichier": "documents/x.pdf",
            **champs,
        }
    )


# Délais


@pytest.mark.parametrize(
    "notifie, fin",
    [
        (D(2027, 5, 17), D(2027, 7, 19)),  # lendemain 18 mai, 18 juillet = dimanche
        (D(2027, 5, 18), D(2027, 7, 19)),  # 19 juillet, un lundi
        (D(2027, 12, 30), D(2028, 2, 29)),  # pas de 31 février
    ],
)
def test_fin_de_contestation(notifie, fin):
    assert envois.fin_de_contestation(notifie) == fin


def test_limite_pour_notifier_le_pv_un_mois():
    assert envois.limite_notification_pv(D(2027, 1, 31)) == D(2027, 2, 28)
    assert envois.limite_notification_pv(JOUR_AG) == D(2027, 6, 10)


# Convocation


def test_parcours_convocation_groupee_puis_presentation(ag, cle, le_jour, president):
    p1, p2, p3 = _copro(cle, 300, 300, 400)
    url = reverse("ag:envois_convocation", args=[ag.pk])
    assert "dimanche 18 avril 2027" in _page(president, "envois_convocation", ag.pk)
    reponse = president.post(
        url, {"moyen": "postal", "envoye_le": "2027-04-15", "personnes": [p1.pk, p2.pk]}, follow=True
    )
    page = reponse.content.decode()
    assert "2 envois notés." in page and "Date de présentation à compléter" in page
    assert [d.personne for d in envois.destinataires(ag, CONVOCATION) if not d.envoi] == [p3]

    envoi = Envoi.objects.get(personne=p1)
    donnees = {"moyen": "postal", "envoye_le": "2027-04-15", "reference": "1A 000 000"}
    modifier = reverse("ag:modifier_envoi", args=[envoi.pk])
    page = president.post(modifier, {**donnees, "notifie_le": "2027-04-18"}, follow=True).content.decode()
    assert "n° 1A 000 000" in page and "trop tard" not in page
    page = president.post(modifier, {**donnees, "notifie_le": "2027-04-19"}, follow=True).content.decode()
    assert "trop tard pour respecter les 21 jours" in page


def test_acheteur_d_un_lot_apparait_a_convoquer(ag, cle, le_jour):
    p1, _ = _copro(cle, 400, 600)
    envois.noter(ag, CONVOCATION, [p1], _valeurs(), None)
    acheteur = Personne.objects.create(nom="Acheteur")
    lot = p1.detentions.get().lot
    p1.detentions.update(fin=D(2027, 4, 18))
    Detention.objects.create(personne=acheteur, lot=lot, debut=D(2027, 4, 19))
    etats = {d.personne.nom: d for d in envois.destinataires(ag, CONVOCATION)}
    assert etats["P01"].envoi and not etats["Acheteur"].envoi and etats["Acheteur"].requis


def test_remise_en_main_propre_presentee_le_jour_meme(ag, cle, le_jour):
    p1, _ = _copro(cle, 400, 600)
    envois.noter(ag, CONVOCATION, [p1], _valeurs(moyen=Moyen.MAIN_PROPRE), None)
    assert Envoi.objects.get().notifie_le == D(2027, 4, 15)


@pytest.mark.parametrize(
    "champs, message",
    [
        ({"envoye_le": D(2027, 4, 21)}, "à venir"),
        ({"notifie_le": D(2027, 4, 21)}, "à venir"),
        ({"notifie_le": D(2027, 4, 14)}, "précéder"),
    ],
)
def test_dates_impossibles_refusees_sans_rien_noter(ag, cle, le_jour, champs, message):
    personnes = _copro(cle, 400, 600)
    with pytest.raises(ValidationError, match=message):
        envois.noter(ag, CONVOCATION, personnes, _valeurs(**champs), None)
    assert not Envoi.objects.exists()


def test_envoi_apres_l_assemblee_refuse(ag, cle, le_jour):
    p1, _ = _copro(cle, 400, 600)
    le_jour(D(2027, 5, 20))
    with pytest.raises(ValidationError, match="déjà eu lieu"):
        envois.noter(ag, CONVOCATION, [p1], _valeurs(envoye_le=D(2027, 5, 11)), None)


def test_double_saisie_et_personne_hors_liste_refusees(ag, cle, le_jour):
    p1, _ = _copro(cle, 400, 600)
    envois.noter(ag, CONVOCATION, [p1], _valeurs(), None)
    with pytest.raises(ValidationError, match="déjà noté"):
        envois.noter(ag, CONVOCATION, [p1], _valeurs(), None)
    with pytest.raises(ValidationError, match="a changé"):
        envois.noter(ag, CONVOCATION, [Personne.objects.create(nom="Autre")], _valeurs(), None)


def test_sans_date_d_assemblee_rien_ne_se_note(ag, cle, le_jour, president):
    p1, _ = _copro(cle, 400, 600)
    envois.noter(ag, CONVOCATION, [p1], _valeurs(), None)
    AssembleeGenerale.objects.update(date=None)
    assert "Fixez d'abord la date" in _page(president, "envois_convocation", ag.pk)
    page = president.post(
        reverse("ag:modifier_envoi", args=[Envoi.objects.get().pk]),
        {"moyen": "postal", "envoye_le": "2027-04-15"},
    )
    assert page.status_code == 400


def test_changer_la_date_apres_l_envoi_previent(ag, cle, le_jour, president):
    p1, _ = _copro(cle, 400, 600)
    envois.noter(ag, CONVOCATION, [p1], _valeurs(), None)
    reponse = president.post(
        reverse("ag:modifier", args=[ag.pk]), {"titre": "AG", "date": "2027-05-11"}, follow=True
    )
    assert "porte l'ancienne date" in html.unescape(reponse.content.decode())


# Procès-verbal


def test_pv_du_aux_opposants_et_aux_absents(close):
    etats = {d.personne.nom: (d.requis, d.raisons) for d in envois.destinataires(close, PV)}
    assert etats == {
        "P01": (False, []),  # pour l'adoptée, contre la rejetée
        "P02": (True, ["a voté contre la résolution n° 1, adoptée"]),
        "P03": (False, []),  # l'abstention n'est ni une opposition ni une absence
        "P04": (True, ["absent"]),
        "P05": (True, ["a voté pour la résolution n° 2, rejetée"]),
    }


def test_pv_du_au_votant_par_correspondance_assimile_a_un_defaillant(ag, cle, le_jour):
    v = _feuille(ag, cle, 300, 300, 400)
    for nom in ("P01", "P02"):
        _noter(v[nom], Mode.CORRESPONDANCE, formulaire_recu_le=D(2027, 5, 1))
    resolution = _resolution(ag, "Contrat", majorite=M.ARTICLE_24)
    _voter(ag, resolution, amendee=True, P01=Sens.POUR, P02=Sens.VIDE, P03=Sens.POUR)
    etats = {d.personne.nom: d.raisons for d in envois.destinataires(ag, PV)}
    assert etats["P01"] == ["compté absent pour la résolution n° 1, modifiée en séance"]
    assert etats["P02"] == ["n'a rien coché pour la résolution n° 1"]
    assert etats["P03"] == []


def test_pv_du_a_l_arrive_en_retard(ag, cle, le_jour):
    v = _feuille(ag, cle, 600, 400)
    _voter(ag, _resolution(ag, "Budget", majorite=M.ARTICLE_24), P01=Sens.POUR)
    _noter(v["P02"], Mode.PRESENT)
    etats = {d.personne.nom: d.raisons for d in envois.destinataires(ag, PV)}
    assert etats == {"P01": [], "P02": ["n'a pas voté la résolution n° 1"]}


def test_pv_de_l_indivision_du_a_chaque_titulaire(ag, cle, le_jour):
    p1, _ = _copro(cle, 400, 600)
    Detention.objects.create(
        personne=Personne.objects.create(nom="Z"),
        lot=p1.detentions.get().lot,
        nature="indivision",
        debut=D(2020, 1, 1),
    )
    seance.ouvrir_feuille(ag, cle, None)
    assert [d.personne.nom for d in envois.destinataires(ag, PV) if d.requis] == ["P01", "P02", "Z"]


def test_pv_note_seulement_une_fois_l_assemblee_close(ag, cle, le_jour, president):
    v = _feuille(ag, cle, 400, 600)
    le_jour(JOUR_AG)
    with pytest.raises(ValidationError, match="Clôturez"):
        envois.noter(ag, PV, v["P01"].personnes.all(), _valeurs(envoye_le=JOUR_AG), None)
    assert "Clôturez d'abord" in _page(president, "envois_proces_verbal", ag.pk)


def test_pv_pas_en_main_propre(close, le_jour, president):
    p2 = Personne.objects.get(nom="P02")
    with pytest.raises(ValidationError, match="main propre"):
        envois.noter(close, PV, [p2], _valeurs(moyen=Moyen.MAIN_PROPRE, envoye_le=JOUR_AG), None)
    reponse = president.post(
        reverse("ag:envois_proces_verbal", args=[close.pk]),
        {"moyen": "main_propre", "envoye_le": "2027-05-10", "personnes": [p2.pk]},
    )
    assert reponse.status_code == 400 and not Envoi.objects.exists()


def test_pv_affiche_raison_fin_de_contestation_et_retard(close, le_jour, president):
    le_jour(D(2027, 6, 20))
    p2, p4 = Personne.objects.get(nom="P02"), Personne.objects.get(nom="P04")
    page = _page(president, "envois_proces_verbal", close.pk)
    assert "jeudi 10 juin 2027" in page
    assert "P02 (lots 02) : a voté contre la résolution n° 1, adoptée" in page
    envois.noter(close, PV, [p2], _valeurs(envoye_le=D(2027, 5, 12), notifie_le=D(2027, 5, 18)), None)
    page = _page(president, "envois_proces_verbal", close.pk)
    assert "peut contester jusqu'au 19 juillet 2027" in page and "plus d'un mois" not in page
    envois.noter(close, PV, [p4], _valeurs(envoye_le=D(2027, 6, 10), notifie_le=D(2027, 6, 11)), None)
    assert "plus d'un mois après l'assemblée" in _page(president, "envois_proces_verbal", close.pk)


def test_pv_envoye_ne_se_rouvre_plus(close, le_jour):
    assert proces_verbal.peut_rouvrir(close)
    p2 = Personne.objects.get(nom="P02")
    envois.noter(close, PV, [p2], _valeurs(envoye_le=JOUR_AG), None)
    with pytest.raises(ValidationError):
        proces_verbal.rouvrir(close, "Erreur", None)
    envois.effacer(Envoi.objects.get(), None)
    proces_verbal.rouvrir(close, "Erreur", None)


def test_feuille_d_avant_le_suivi_signalee(close, president):
    votant = Votant.objects.get(nom="P04")
    votant.personnes.clear()
    page = _page(president, "envois_proces_verbal", close.pk)
    assert "sans lien avec une fiche : P04." in page


# Preuves


@pytest.fixture
def note(ag, cle, le_jour):
    p1, _ = _copro(cle, 400, 600)
    envois.noter(ag, CONVOCATION, [p1], _valeurs(), None)
    return Envoi.objects.get()


def test_preuve_jointe_puis_ouverte_depuis_la_liste(note, president):
    preuve = _document()
    president.post(
        reverse("ag:modifier_envoi", args=[note.pk]),
        {"moyen": "postal", "envoye_le": "2027-04-15", "preuve": preuve.pk},
    )
    page = _page(president, "envois_convocation", note.assemblee_id)
    assert reverse("documents:telecharger", args=[preuve.pk]) in page


def test_preuve_cachee_au_compte_ni_nommee_ni_effacee(note, client):
    note.preuve = _document(titre="Titre réservé", visibilite="cs")
    note.save()
    client.force_login(_compte("syndic@example.org", Role.SYNDIC_NON_PRO))
    for nom, pk in (("envois_convocation", note.assemblee_id), ("modifier_envoi", note.pk)):
        assert "Titre réservé" not in _page(client, nom, pk)
    client.post(
        reverse("ag:modifier_envoi", args=[note.pk]),
        {"moyen": "postal", "envoye_le": "2027-04-15", "reference": "2", "preuve": ""},
    )
    note.refresh_from_db()
    assert note.reference == "2" and note.preuve_id


def test_preuve_refermee_entre_l_affichage_et_l_enregistrement(note):
    """Le droit se revérifie sous verrou, pas seulement dans le formulaire."""
    syndic = _compte("syndic@example.org", Role.SYNDIC_NON_PRO)
    preuve = _document(visibilite="comptes")
    valeurs = _valeurs(preuve=preuve, reference="")
    Document.objects.filter(pk=preuve.pk).update(visibilite="cs")
    with pytest.raises(ValidationError, match="plus disponible"):
        envois.modifier(note, valeurs, syndic)
    note.refresh_from_db()
    assert note.preuve_id is None


def test_preuve_retiree_entre_temps_refusee(note):
    preuve = _document()
    Document.objects.filter(pk=preuve.pk).update(retire_le=timezone.now())
    with pytest.raises(ValidationError, match="plus disponible"):
        envois.modifier(note, _valeurs(preuve=preuve), _compte("p@example.org", Role.PRESIDENT))


def test_envoi_efface_pendant_sa_modification(note):
    perime = Envoi.objects.get(pk=note.pk)
    envois.effacer(note, None)
    with pytest.raises(ValidationError, match="effacé"):
        envois.modifier(perime, _valeurs(), None)
    assert not Envoi.objects.exists()


# Droits, journal, purge


@pytest.mark.parametrize("role", [Role.CONTROLEUR, Role.SYNDIC, Role.COPROPRIETAIRE])
def test_noms_reserves_a_qui_lit_les_personnes(note, client, role):
    client.force_login(_compte("x@example.org", role))
    for nom in ("envois_convocation", "envois_proces_verbal"):
        assert client.get(reverse(f"ag:{nom}", args=[note.assemblee_id])).status_code == 403
    assert client.get(reverse("ag:modifier_envoi", args=[note.pk])).status_code == 403
    assert client.post(reverse("ag:effacer_envoi", args=[note.pk])).status_code == 403


def test_lecteur_ne_note_rien(note, client):
    client.force_login(_compte("admin@example.org", Role.ADMIN))
    url = reverse("ag:envois_convocation", args=[note.assemblee_id])
    assert "Noter ces envois" not in client.get(url).content.decode()
    assert client.post(url, {"moyen": "postal"}).status_code == 403


def test_journal_sans_aucun_nom(note):
    envois.modifier(note, _valeurs(notifie_le=D(2027, 4, 16)), None)
    envois.effacer(note, None)
    entrees = JournalAudit.objects.filter(
        action__in=[Action.AG_ENVOIS_NOTES, Action.AG_ENVOI_MODIFIE, Action.AG_ENVOI_EFFACE]
    )
    assert entrees.count() == 3
    for entree in entrees:
        assert "P01" not in f"{entree.objet_libelle} {entree.detail}"
        assert str(note.personne_id) in str(entree.detail)


def test_la_purge_efface_le_nom_du_suivi(note, president, le_jour):
    note.personne.detentions.update(fin=JOUR_AG)
    purger(JOUR_AG.replace(year=2033), appliquer=True)
    page = _page(president, "envois_convocation", note.assemblee_id)
    assert "Personne effacée n°" in page and "P01" not in page


def test_fiche_qui_a_recu_un_courrier_ne_se_supprime_pas(note):
    note.personne.detentions.all().delete()
    assert not proprietaires.supprimable(note.personne)


# Pouvoir vierge


def test_pouvoir_vierge(ag, president):
    page = _page(president, "pouvoir", ag.pk)
    for attendu in ("lundi 10 mai 2027", "trois pouvoirs au plus", "10 % des voix", "Le syndic ne peut ni"):
        assert attendu in page, attendu
