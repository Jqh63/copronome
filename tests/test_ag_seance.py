"""Assemblées générales, lot 2 : feuille de présence, pouvoirs, votes et
majorités. Les seuils sont testés à l'unité près : une voix change un vote."""

import datetime

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse

from acces.models import Role
from ag import seance, views
from ag.majorites import Decompte, adoptee, majorite_du_second_vote
from ag.models import AssembleeGenerale, Majorite, Resolution, Votant, Vote, ajouter
from ag.seance import Issue
from audit.models import Action, JournalAudit
from copro.models import Batiment, CleRepartition, Detention, Lot, Personne, Tantieme
from copro.purge import purger
from tests.test_acces import _compte

M, Mode, Sens = Majorite, Votant.Mode, Vote.Sens
JOUR_AG = datetime.date(2027, 5, 10)


# Majorités (loi, art. 24 à 26-1)


def _d(pour=0, contre=0, abstention=0, membres_pour=0, participants=0, total=1000, membres=10):
    return Decompte(pour, contre, abstention, membres_pour, participants, total, membres)


@pytest.mark.parametrize(
    "majorite, decompte, attendu",
    [
        (M.ARTICLE_24, _d(pour=2, contre=1, abstention=900), True),  # l'abstention n'est pas exprimée
        (M.ARTICLE_24, _d(pour=5, contre=5), False),  # égalité
        (M.ARTICLE_24, _d(abstention=900), False),
        (M.ARTICLE_25, _d(pour=500), False),  # la moitié exacte ne suffit pas
        (M.ARTICLE_25, _d(pour=501), True),
        (M.ARTICLE_25, _d(pour=501, total=1001), True),
        (M.ARTICLE_26, _d(pour=667, membres_pour=6), True),
        (M.ARTICLE_26, _d(pour=666, membres_pour=6), False),  # sous les deux tiers
        (M.ARTICLE_26, _d(pour=600, membres_pour=6, total=900), True),  # deux tiers exacts
        (M.ARTICLE_26, _d(pour=900, membres_pour=5), False),  # moitié des membres
        (M.UNANIMITE, _d(pour=1000, membres_pour=10), True),
        (M.UNANIMITE, _d(pour=999, membres_pour=9), False),
    ],
)
def test_seuils_de_majorite(majorite, decompte, attendu):
    assert adoptee(majorite, decompte) is attendu


@pytest.mark.parametrize(
    "majorite, decompte, attendu",
    [
        (M.ARTICLE_25, _d(pour=333), None),  # sous le tiers
        (M.ARTICLE_25, _d(pour=300, total=900), M.ARTICLE_24),  # tiers exact
        (M.ARTICLE_25, _d(pour=501), None),  # déjà adoptée
        (M.ARTICLE_26, _d(pour=334, membres_pour=4, participants=8), M.ARTICLE_25),  # moitié exacte
        (M.ARTICLE_26, _d(pour=334, membres_pour=3, participants=8), None),
        (M.ARTICLE_26, _d(pour=333, membres_pour=8, participants=8), None),
        (M.ARTICLE_24, _d(pour=400, contre=500), None),
        (M.UNANIMITE, _d(pour=900, membres_pour=9, participants=10), None),
    ],
)
def test_ouverture_du_second_vote(majorite, decompte, attendu):
    assert majorite_du_second_vote(majorite, decompte) == attendu


def test_point_sans_vote_n_a_pas_de_majorite():
    with pytest.raises(ValueError):
        adoptee(M.SANS_VOTE, _d())


# Feuille de présence


@pytest.fixture
def cle(db):
    return CleRepartition.objects.create(nom="Générale", base=1000)


def _copro(cle, *voix, date=datetime.date(2020, 1, 1)):
    """Un lot par valeur de `voix`, chacun à son propriétaire (P1, P2…)."""
    batiment, _ = Batiment.objects.get_or_create(nom="A")
    personnes = []
    for n, valeur in enumerate(voix, start=1):
        lot = Lot.objects.create(numero=f"{n:02d}", type=Lot.Type.LOGEMENT, batiment=batiment)
        Tantieme.objects.create(lot=lot, cle=cle, valeur=valeur)
        personne = Personne.objects.create(nom=f"P{n:02d}")
        Detention.objects.create(personne=personne, lot=lot, debut=date)
        personnes.append(personne)
    return personnes


@pytest.fixture
def ag(db):
    return AssembleeGenerale.objects.create(titre="AG", date=JOUR_AG)


def _feuille(ag, cle, *voix):
    _copro(cle, *voix)
    seance.ouvrir_feuille(ag, cle, None)
    return {v.nom: v for v in ag.votants.all()}


def _noter(votant, mode, **champs):
    votant.refresh_from_db()
    votant.mode = mode
    for champ, valeur in champs.items():
        setattr(votant, champ, valeur)
    seance.noter_participation(votant, None)


def test_la_feuille_cumule_les_lots_d_un_meme_proprietaire(ag, cle):
    p1, p2, _ = _copro(cle, 300, 300, 400)
    Detention.objects.filter(personne=p2).update(personne=p1)
    seance.ouvrir_feuille(ag, cle, None)
    # P01 a 600 voix sur 1 000, plus de la moitié : ramené aux 400 des autres.
    assert {v.nom: (v.voix, v.lots) for v in ag.votants.all()} == {"P01": (400, "01, 02"), "P03": (400, "03")}


def test_la_purge_garde_la_feuille_de_presence_et_la_page_le_dit(ag, cle, president):
    parti, _ = _copro(cle, 400, 600)
    Personne.objects.filter(pk=parti.pk).update(adresse_postale="1 rue Fictive")
    seance.ouvrir_feuille(ag, cle, None)
    Detention.objects.filter(personne=parti).update(fin=JOUR_AG)
    purger(JOUR_AG.replace(year=JOUR_AG.year + 6), appliquer=True)
    parti.refresh_from_db()
    assert parti.nom == "Personne effacée"  # contrôle positif : la purge a bien eu lieu
    assert ag.votants.filter(nom="P01", adresse="1 rue Fictive").exists()
    page = president.get(reverse("ag:feuille", args=[ag.pk])).content.decode()
    assert "gardés sans limite de durée" in page


def test_moitie_exacte_des_voix_n_est_pas_reduite(ag, cle):
    votants = _feuille(ag, cle, 500, 300, 200)
    assert votants["P01"].voix == 500


def test_indivision_et_usufruit_forment_une_seule_ligne(ag, cle):
    p1, p2 = _copro(cle, 400, 600)
    autre = Personne.objects.create(nom="Z")
    Detention.objects.create(
        personne=autre, lot=Lot.objects.get(numero="01"), nature="indivision", debut=datetime.date(2020, 1, 1)
    )
    seance.ouvrir_feuille(ag, cle, None)
    ligne = ag.votants.get(cotitulaires=True)
    assert (ligne.nom, ligne.voix) == ("P01 et Z", 400)
    assert ag.votants.count() == 2


def test_la_feuille_suit_les_proprietaires_a_la_date_de_l_assemblee(ag, cle):
    p1, _ = _copro(cle, 400, 600)
    lot = Lot.objects.get(numero="01")
    Detention.objects.filter(lot=lot).update(fin=JOUR_AG - datetime.timedelta(days=1))
    Detention.objects.create(personne=Personne.objects.create(nom="Acheteur"), lot=lot, debut=JOUR_AG)
    seance.ouvrir_feuille(ag, cle, None)
    assert set(ag.votants.values_list("nom", flat=True)) == {"Acheteur", "P02"}


def test_feuille_refusee_sans_date_sans_proprietaire_ou_cle_incomplete(ag, cle):
    _copro(cle, 400)
    with pytest.raises(ValidationError, match="incomplète"):
        seance.ouvrir_feuille(ag, cle, None)
    lot = Lot.objects.create(numero="99", type=Lot.Type.CAVE, batiment=Batiment.objects.get())
    Tantieme.objects.create(lot=lot, cle=cle, valeur=600)
    with pytest.raises(ValidationError, match="99"):
        seance.ouvrir_feuille(ag, cle, None)
    ag.date = None
    ag.save()
    with pytest.raises(ValidationError, match="date"):
        seance.ouvrir_feuille(ag, cle, None)
    assert not ag.votants.exists()


def test_refaire_la_feuille_marche_avec_des_pouvoirs_mais_pas_apres_un_vote(ag, cle):
    v = _feuille(ag, cle, 400, 600)
    _noter(v["P02"], Mode.PRESENT)
    _noter(v["P01"], Mode.REPRESENTE, mandataire=v["P02"])
    seance.ouvrir_feuille(ag, cle, None)
    assert set(ag.votants.values_list("mode", flat=True)) == {Mode.ABSENT}
    resolution = _resolution(ag)
    _voter(ag, resolution, P01=Sens.POUR)
    with pytest.raises(ValidationError, match="votes"):
        seance.ouvrir_feuille(ag, cle, None)


# Pouvoirs (loi, art. 22)


def test_quatrieme_pouvoir_refuse_au_dela_de_dix_pour_cent(ag, cle):
    v = _feuille(ag, cle, *[20] * 4, 21, 899)
    _noter(v["P05"], Mode.PRESENT)
    for nom in ("P01", "P02", "P03"):
        _noter(v[nom], Mode.REPRESENTE, mandataire=v["P05"])
    # 21 + 4 x 20 = 101 voix sur 1 000 (P06, majoritaire, est ramené à 101 :
    # total 202) : au-delà de 10 %.
    with pytest.raises(ValidationError, match="trois pouvoirs"):
        _noter(v["P04"], Mode.REPRESENTE, mandataire=v["P05"])


def test_quatrieme_pouvoir_accepte_jusqu_a_dix_pour_cent_exactement(ag, cle):
    v = _feuille(ag, cle, *[20] * 5, 450, 450)
    _noter(v["P05"], Mode.PRESENT)
    for nom in ("P01", "P02", "P03", "P04"):
        _noter(v[nom], Mode.REPRESENTE, mandataire=v["P05"])
    assert v["P05"].mandants.count() == 4


def test_plafond_applique_aussi_a_une_personne_exterieure(ag, cle):
    v = _feuille(ag, cle, *[200] * 5)
    for nom, ecriture in (("P01", "Mme Démo"), ("P02", "mme  démo"), ("P03", "Mme Démo ")):
        _noter(v[nom], Mode.REPRESENTE, mandataire_externe=ecriture)
    with pytest.raises(ValidationError, match="trois pouvoirs"):
        _noter(v["P04"], Mode.REPRESENTE, mandataire_externe="MME DÉMO")


def test_pouvoir_exige_un_mandataire_present_et_un_seul(ag, cle):
    v = _feuille(ag, cle, 400, 600)
    for champs in (
        {},
        {"mandataire": v["P02"]},  # absent
        {"mandataire": v["P01"]},  # soi-même
        {"mandataire": v["P02"], "mandataire_externe": "Mme Démo"},
    ):
        with pytest.raises(ValidationError):
            _noter(v["P01"], Mode.REPRESENTE, **champs)


def test_un_mandataire_ne_part_pas_avec_ses_pouvoirs(ag, cle):
    v = _feuille(ag, cle, 400, 600)
    _noter(v["P02"], Mode.PRESENT)
    _noter(v["P01"], Mode.REPRESENTE, mandataire=v["P02"])
    with pytest.raises(ValidationError, match="P01"):
        _noter(v["P02"], Mode.ABSENT)


def test_formulaire_recu_trois_jours_francs_avant(ag, cle):
    v = _feuille(ag, cle, 400, 600)
    # AG le 10 : les 7, 8 et 9 sont francs, dernier jour de réception le 6.
    with pytest.raises(ValidationError, match="06/05/2027"):
        _noter(v["P01"], Mode.CORRESPONDANCE, formulaire_recu_le=datetime.date(2027, 5, 7))
    _noter(v["P01"], Mode.CORRESPONDANCE, formulaire_recu_le=datetime.date(2027, 5, 6))
    # Venu finalement : le formulaire ne compte plus (décret, art. 14-1).
    _noter(v["P01"], Mode.PRESENT)
    v["P01"].refresh_from_db()
    assert v["P01"].formulaire_recu_le is None


def test_le_journal_ne_recoit_pas_le_nom_du_coproprietaire(ag, cle):
    v = _feuille(ag, cle, 400, 600)
    _noter(v["P01"], Mode.PRESENT)
    entree = JournalAudit.objects.get(action=Action.AG_PRESENCE)
    assert "P01" not in entree.objet_libelle + str(entree.detail)


# Votes


def _resolution(ag, titre="R", majorite=M.ARTICLE_25, **champs):
    return ajouter(Resolution(assemblee=ag, titre=titre, texte="Texte", majorite=majorite, **champs))


def _voter(ag, resolution, amendee=False, **sens):
    """Note présents ceux qui votent s'ils ne participent pas encore."""
    pks = {}
    for votant in ag.votants.filter(nom__in=sens):
        if not votant.participe:
            _noter(votant, Mode.PRESENT)
        pks[votant.pk] = sens[votant.nom]
    return seance.enregistrer_vote(resolution, pks, None, amendee=amendee)


def test_passerelle_25_1_puis_adoption_a_la_majorite_simple(ag, cle):
    _feuille(ag, cle, 350, 300, 350)
    resolution = _resolution(ag)
    premier = _voter(ag, resolution, P01=Sens.POUR, P02=Sens.CONTRE)
    assert not premier.adoptee and premier.second_vote == M.ARTICLE_24
    assert seance.issue(resolution) == Issue.SECOND_VOTE
    second = _voter(ag, resolution, P01=Sens.POUR, P02=Sens.CONTRE)
    assert second.adoptee and second.tour == 2
    assert seance.issue(resolution) == Issue.ADOPTEE
    with pytest.raises(ValidationError):
        _voter(ag, resolution, P01=Sens.POUR, P02=Sens.POUR)


def test_second_vote_de_l_article_26_sans_nouvelle_passerelle(ag, cle):
    _feuille(ag, cle, 400, 300, 300)
    resolution = _resolution(ag, majorite=M.ARTICLE_26)
    assert _voter(ag, resolution, P01=Sens.POUR, P02=Sens.CONTRE).second_vote == M.ARTICLE_25
    # 400 voix, plus du tiers : la passerelle 25-1 ne s'ouvre pas (décret, 19-1).
    second = _voter(ag, resolution, P01=Sens.POUR, P02=Sens.CONTRE)
    assert not second.adoptee and second.second_vote is None
    assert seance.issue(resolution) == Issue.REJETEE


def test_repli_votable_seulement_apres_un_rejet_definitif(ag, cle):
    _feuille(ag, cle, 400, 200, 400)
    syndic = _resolution(ag, "Syndic")
    repli = _resolution(ag, "Repli", si_rejet_de=syndic)
    assert seance.issue(repli) == Issue.EN_ATTENTE
    _voter(ag, syndic, P01=Sens.POUR, P02=Sens.CONTRE)
    assert seance.issue(repli) == Issue.EN_ATTENTE  # second vote pas encore fait
    _voter(ag, syndic, P01=Sens.CONTRE, P02=Sens.CONTRE)
    assert seance.issue(repli) == Issue.A_VOTER
    _voter(ag, repli, P01=Sens.POUR, P02=Sens.POUR)
    with pytest.raises(ValidationError, match="repli"):
        seance.effacer_vote(syndic, None)


def test_repli_sans_objet_si_la_resolution_visee_est_adoptee(ag, cle):
    _feuille(ag, cle, 600, 400)
    syndic = _resolution(ag, "Syndic")
    repli = _resolution(ag, "Repli", si_rejet_de=syndic)
    # P01 (600) est ramené à 400 voix : il faut les deux pour dépasser la moitié de 800.
    _voter(ag, syndic, P01=Sens.POUR, P02=Sens.POUR)
    assert seance.issue(repli) == Issue.SANS_OBJET
    with pytest.raises(ValidationError):
        _voter(ag, repli, P01=Sens.POUR, P02=Sens.POUR)


def test_suite_votable_seulement_apres_l_adoption(ag, cle):
    _feuille(ag, cle, 400, 200, 400)
    syndic = _resolution(ag, "Syndic")
    suite = _resolution(ag, "Suite", majorite=M.ARTICLE_24, si_adoption_de=syndic)
    assert seance.issue(suite) == Issue.EN_ATTENTE
    _voter(ag, syndic, P01=Sens.POUR, P02=Sens.CONTRE)
    assert seance.issue(suite) == Issue.EN_ATTENTE  # second vote pas encore fait
    with pytest.raises(ValidationError):
        _voter(ag, suite, P01=Sens.POUR, P02=Sens.POUR)
    _voter(ag, syndic, P01=Sens.POUR, P02=Sens.CONTRE)
    assert seance.issue(suite) == Issue.A_VOTER
    _voter(ag, suite, P01=Sens.POUR, P02=Sens.POUR)
    with pytest.raises(ValidationError, match="dépend"):
        seance.effacer_vote(syndic, None)


@pytest.mark.parametrize("retiree", [False, True])
def test_suite_sans_objet_si_la_resolution_visee_n_est_pas_adoptee(ag, cle, retiree):
    _feuille(ag, cle, 400, 200, 400)
    syndic = _resolution(ag, "Syndic")
    suite = _resolution(ag, "Suite", si_adoption_de=syndic)
    en_cascade = _resolution(ag, "Suite de la suite", si_adoption_de=suite)
    if retiree:
        seance.noter_retrait(syndic, "Le candidat s'est retiré", None)
        suite, en_cascade = (Resolution.objects.get(pk=r.pk) for r in (suite, en_cascade))
    else:
        _voter(ag, syndic, P01=Sens.CONTRE, P02=Sens.CONTRE)
    assert seance.issue(suite) == seance.issue(en_cascade) == Issue.SANS_OBJET


def test_pour_par_correspondance_non_compte_sur_un_texte_amende(ag, cle):
    v = _feuille(ag, cle, 400, 300, 300)
    _noter(v["P01"], Mode.CORRESPONDANCE, formulaire_recu_le=datetime.date(2027, 5, 1))
    sens = {"P01": Sens.POUR, "P02": Sens.CONTRE, "P03": Sens.ABSTENTION}
    amende = _resolution(ag, majorite=M.ARTICLE_24)
    resultat = _voter(ag, amende, amendee=True, **sens)
    assert not resultat.adoptee
    assert (resultat.decompte.voix_pour, resultat.decompte.participants) == (0, 2)
    assert _voter(ag, _resolution(ag, majorite=M.ARTICLE_24), **sens).adoptee


def test_un_vote_exige_tous_les_participants_et_eux_seuls(ag, cle):
    v = _feuille(ag, cle, 400, 600)
    resolution = _resolution(ag)
    with pytest.raises(ValidationError, match="présent"):
        seance.enregistrer_vote(resolution, {}, None)
    _noter(v["P01"], Mode.PRESENT)
    _noter(v["P02"], Mode.PRESENT)
    with pytest.raises(ValidationError, match="feuille"):
        seance.enregistrer_vote(resolution, {v["P01"].pk: Sens.POUR}, None)
    assert not Vote.objects.exists()


def test_effacer_retire_le_dernier_tour_seulement(ag, cle):
    _feuille(ag, cle, 400, 200, 400)
    resolution = _resolution(ag)
    _voter(ag, resolution, P01=Sens.POUR, P02=Sens.CONTRE)
    _voter(ag, resolution, P01=Sens.POUR, P02=Sens.CONTRE)
    seance.effacer_vote(resolution, None)
    assert seance.issue(resolution) == Issue.SECOND_VOTE
    seance.effacer_vote(resolution, None)
    assert seance.issue(resolution) == Issue.A_VOTER
    assert JournalAudit.objects.filter(action=Action.AG_VOTE_EFFACE).count() == 2


# Parcours


@pytest.fixture
def president(client, db):
    client.force_login(_compte("president@example.org", Role.PRESIDENT))
    return client


def test_parcours_complet_sur_la_demo(president):
    call_command("charger_demo", "--activite")
    ag = AssembleeGenerale.objects.get()
    cle = CleRepartition.objects.get(nom="Charges générales")
    page = president.post(reverse("ag:feuille", args=[ag.pk]), {"cle": cle.pk}, follow=True).content.decode()
    assert "0 sur" in page and "voix sur 10000" in page
    votants = list(ag.votants.all())
    for votant in votants[:15]:
        reponse = president.post(reverse("ag:participation", args=[votant.pk]), {"mode": "present"})
        assert reponse.status_code == 302
    comptes = ag.ordre_du_jour()[0]
    url = reverse("ag:voter", args=[comptes.pk])
    assert president.post(url, {"tour": "1"}).status_code == 400  # aucun vote renseigné
    page = president.post(
        url, {"tour": "1", "reste": "pour", f"votant_{votants[0].pk}": "contre"}, follow=True
    ).content.decode()
    assert "adoptée" in page
    assert comptes.votes.filter(sens=Sens.CONTRE).count() == 1
    # La résolution votée ne change plus et ne se supprime plus.
    page = president.get(reverse("ag:modifier_resolution", args=[comptes.pk]), follow=True).content.decode()
    assert "ne change plus" in page
    president.post(reverse("ag:supprimer_resolution", args=[comptes.pk]))
    assert Resolution.objects.filter(pk=comptes.pk).exists()


def _pendant_l_attente_du_verrou(monkeypatch, action):
    """Joue `action` au moment où la vue demande le verrou : une autre écriture
    finit juste avant qu'elle l'obtienne."""
    reste = [action]

    def verrouiller(assemblee):
        if reste:
            reste.pop()()
        return verrou(assemblee)

    verrou = views.verrouiller
    monkeypatch.setattr(views, "verrouiller", verrouiller)


def test_noter_des_reserves_garde_le_vote_enregistre_pendant_l_attente(ag, cle, president, monkeypatch):
    v = _feuille(ag, cle, 400, 600)
    resolution = _resolution(ag)
    for nom in ("P01", "P02"):
        _noter(v[nom], Mode.PRESENT)
    sens = {v["P01"].pk: Sens.POUR, v["P02"].pk: Sens.CONTRE}
    _pendant_l_attente_du_verrou(
        monkeypatch,
        lambda: seance.enregistrer_vote(resolution, sens, None, amendee=True, texte_vote="Texte modifié"),
    )
    president.post(reverse("ag:noter_reserves", args=[resolution.pk]), {"reserves": "P02 : réserve"})
    resolution.refresh_from_db()
    assert (resolution.amendee, resolution.texte_vote) == (True, "Texte modifié")
    assert resolution.reserves == "P02 : réserve"


def test_noter_une_presence_ne_ressuscite_pas_une_ligne_de_l_ancienne_feuille(
    ag, cle, president, monkeypatch
):
    ancien = _feuille(ag, cle, 400, 600)["P01"]
    _pendant_l_attente_du_verrou(monkeypatch, lambda: seance.ouvrir_feuille(ag, cle, None))
    reponse = president.post(reverse("ag:participation", args=[ancien.pk]), {"mode": Mode.PRESENT})
    assert reponse.status_code == 404
    assert ag.votants.count() == 2


def test_page_de_vote_perimee_n_enregistre_pas_le_second_vote(ag, cle, president):
    v = _feuille(ag, cle, 400, 200, 400)
    resolution = _resolution(ag)
    for nom in ("P01", "P02"):
        _noter(v[nom], Mode.PRESENT)
    url = reverse("ag:voter", args=[resolution.pk])
    donnees = {"tour": "1", f"votant_{v['P01'].pk}": "pour", f"votant_{v['P02'].pk}": "contre"}
    president.post(url, donnees)
    president.post(url, donnees)  # double envoi
    assert set(resolution.votes.values_list("tour", flat=True)) == {1}


def test_participation_refusee_affiche_la_raison(ag, cle, president):
    v = _feuille(ag, cle, 400, 600)
    reponse = president.post(
        reverse("ag:participation", args=[v["P01"].pk]),
        {"mode": "correspondance", "formulaire_recu_le": "2027-05-09"},
    )
    assert reponse.status_code == 400
    assert "Trop tard" in reponse.content.decode()


@pytest.mark.parametrize("role", [Role.ADMIN, Role.CONTROLEUR, Role.COPROPRIETAIRE])
def test_lecteur_ne_saisit_rien_en_seance(client, ag, cle, role):
    v = _feuille(ag, cle, 400, 600)
    resolution = _resolution(ag)
    client.force_login(_compte(f"{role}@example.org", role))
    for nom, pk in (
        ("feuille", ag.pk),
        ("participation", v["P01"].pk),
        ("voter", resolution.pk),
        ("effacer_vote", resolution.pk),
    ):
        assert client.post(reverse(f"ag:{nom}", args=[pk]), {"mode": "present"}).status_code == 403, nom
